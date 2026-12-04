"""编册台（工作台数据库）侧的洁净轮次、签册请求与洁净册落库。"""
import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from clean import CleanConflict, ContactUnavailable
from clean.client import fetch_contacts
from clean.taint import replay_taint, steps_from_records, tainted_chains
from intake.receipts import load_receipt
from placement.ledger import load_first_placements


@dataclass(frozen=True)
class CleanRound:
    receipt_id: int
    first_ids: tuple[int, ...]


@dataclass(frozen=True)
class CleanBookEntry:
    first_id: int
    mark: str
    slot: str


@dataclass(frozen=True)
class CleanBook:
    book_id: int
    receipt_id: int
    request_id: str
    first_ids: tuple[int, ...]
    cutoff: int
    entries: tuple[CleanBookEntry, ...]
    basis: tuple[dict[str, Any], ...]
    chains: dict[str, list[int]]


@dataclass(frozen=True)
class SignResult:
    status: int
    body: dict[str, Any]
    replayed: bool = False


def init_clean_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS clean_rounds (
            receipt_id INTEGER PRIMARY KEY REFERENCES photos(receipt_id),
            opened_at TEXT NOT NULL DEFAULT (datetime('now')),
            first_ids_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS clean_requests (
            request_id TEXT PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            params_json TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'issued', 'tainted')),
            http_status INTEGER NOT NULL DEFAULT 202,
            response_json TEXT,
            book_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS clean_requests_receipt ON clean_requests(receipt_id);
        CREATE TABLE IF NOT EXISTS clean_books (
            book_id INTEGER PRIMARY KEY,
            receipt_id INTEGER NOT NULL REFERENCES photos(receipt_id),
            request_id TEXT NOT NULL,
            first_ids_json TEXT NOT NULL,
            cutoff INTEGER NOT NULL CHECK (cutoff >= 0),
            basis_json TEXT NOT NULL,
            chains_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (receipt_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS clean_books_receipt ON clean_books(receipt_id);
    ''')


def _canonical_params(first_ids: tuple[int, ...] | list[int]) -> str:
    return json.dumps({'first_ids': list(first_ids)}, ensure_ascii=False, sort_keys=True)


def open_clean_round(db: sqlite3.Connection, receipt_id: int) -> CleanRound:
    """开启（或回到原有）该收件的洁净核对轮。

    轮内首执名单是开启当时已归位首执的快照，按 first_id 稳定排序；
    刮片 ``tool`` 不在库中，作为每轮一枚起初沾色的固定对象参与传播。
    """
    with db:
        db.execute('BEGIN IMMEDIATE')
        load_receipt(db, receipt_id)  # 未知收件抛 KeyError -> 404
        row = db.execute(
            'SELECT first_ids_json FROM clean_rounds WHERE receipt_id = ?',
            (receipt_id,),
        ).fetchone()
        if row is not None:
            return CleanRound(receipt_id, tuple(json.loads(row[0])))
        first_ids = tuple(first.first_id for first in load_first_placements(db, receipt_id))
        db.execute(
            'INSERT INTO clean_rounds(receipt_id, first_ids_json) VALUES (?, ?)',
            (receipt_id, json.dumps(list(first_ids))),
        )
        return CleanRound(receipt_id, first_ids)


def get_clean_round(db: sqlite3.Connection, receipt_id: int) -> CleanRound | None:
    row = db.execute(
        'SELECT first_ids_json FROM clean_rounds WHERE receipt_id = ?',
        (receipt_id,),
    ).fetchone()
    if row is None:
        return None
    return CleanRound(receipt_id, tuple(json.loads(row[0])))


def _load_book_row(db: sqlite3.Connection, book_id: int) -> CleanBook:
    row = db.execute(
        '''SELECT book_id, receipt_id, request_id, first_ids_json, cutoff,
                  basis_json, chains_json
           FROM clean_books WHERE book_id = ?''',
        (book_id,),
    ).fetchone()
    if row is None:
        raise KeyError('找不到洁净册')
    book_id_value, receipt_id, request_id, first_ids_json, cutoff, basis_json, chains_json = row
    first_ids = tuple(json.loads(first_ids_json))
    placements = {
        first.first_id: first
        for first in load_first_placements(db, receipt_id)
    }
    entries = tuple(
        CleanBookEntry(first_id, placements[first_id].mark, placements[first_id].slot)
        for first_id in first_ids
        if first_id in placements
    )
    return CleanBook(
        book_id_value, receipt_id, request_id, first_ids, cutoff, entries,
        tuple(json.loads(basis_json)), json.loads(chains_json),
    )


def load_clean_book(db: sqlite3.Connection, book_id: int) -> CleanBook:
    return _load_book_row(db, book_id)


def list_clean_books(db: sqlite3.Connection, receipt_id: int) -> tuple[CleanBook, ...]:
    rows = db.execute(
        'SELECT book_id FROM clean_books WHERE receipt_id = ? ORDER BY book_id',
        (receipt_id,),
    ).fetchall()
    return tuple(_load_book_row(db, row[0]) for row in rows)


def _get_request(db: sqlite3.Connection, request_id: str):
    return db.execute(
        '''SELECT request_id, receipt_id, params_json, status, http_status,
                  response_json, book_id
           FROM clean_requests WHERE request_id = ?''',
        (request_id,),
    ).fetchone()


def _ensure_pending_request(
    db: sqlite3.Connection, receipt_id: int, request_id: str, first_ids: tuple[int, ...]
) -> None:
    db.execute(
        '''INSERT OR IGNORE INTO clean_requests(request_id, receipt_id, params_json, status, http_status)
           VALUES (?, ?, ?, 'pending', 202)''',
        (request_id, receipt_id, _canonical_params(first_ids)),
    )


def _finalize(
    db: sqlite3.Connection,
    receipt_id: int,
    request_id: str,
    first_ids: tuple[int, ...],
    records: list[dict],
) -> SignResult:
    """在写事务内按接触台实办前缀裁决并落册或拒签。"""
    with db:
        db.execute('BEGIN IMMEDIATE')
        prior = _get_request(db, request_id)
        if prior is not None and prior[3] in ('issued', 'tainted') and prior[5]:
            # 并发或重投时已有终局结果：原业务结果复领。
            status = 200 if prior[3] == 'issued' else 409
            return SignResult(status, json.loads(prior[5]), replayed=True)

        steps = steps_from_records(records)
        cutoff = max((step.seq for step in steps), default=0)
        taint = replay_taint(steps)
        chains = tainted_chains(first_ids, taint)

        if chains:
            body: dict[str, Any] = {
                'status': 'tainted',
                'request_id': request_id,
                'chains': chains,
            }
            db.execute(
                '''UPDATE clean_requests
                   SET status = 'tainted', http_status = 409, response_json = ?
                   WHERE request_id = ?''',
                (json.dumps(body, ensure_ascii=False), request_id),
            )
            return SignResult(409, body)

        basis = tuple(
            {
                'contact_id': record.get('contact_id'),
                'seq': record.get('seq'),
                'request_id': record.get('request_id'),
                'donor': record.get('donor'),
                'recipient': record.get('recipient'),
            }
            for record in records
            if record.get('status', 'applied') == 'applied'
        )
        cursor = db.execute(
            '''INSERT INTO clean_books(receipt_id, request_id, first_ids_json, cutoff,
                                       basis_json, chains_json)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (
                receipt_id, request_id, json.dumps(list(first_ids)), cutoff,
                json.dumps(basis, ensure_ascii=False),
                json.dumps(chains, ensure_ascii=False),
            ),
        )
        book_id = cursor.lastrowid
        body = {
            'status': 'issued',
            'request_id': request_id,
            'book_id': book_id,
            'receipt_id': receipt_id,
            'first_ids': list(first_ids),
            'cutoff': cutoff,
        }
        db.execute(
            '''UPDATE clean_requests
               SET status = 'issued', http_status = 201, response_json = ?, book_id = ?
               WHERE request_id = ?''',
            (json.dumps(body, ensure_ascii=False), book_id, request_id),
        )
        return SignResult(201, body)


def submit_cleanbook(
    db: sqlite3.Connection,
    contact_url: str | None,
    receipt_id: int,
    request_id: str,
    first_ids: tuple[int, ...],
) -> SignResult:
    """签册办理主流程：幂等核对 -> 核清接触记录 -> 裁决出册/拒签/待核。"""
    load_receipt(db, receipt_id)  # 未知收件 KeyError -> 404
    round_ = get_clean_round(db, receipt_id)
    if round_ is None:
        raise CleanConflict('该收件尚未开启洁净核对轮，请先从原收件页开启一轮')
    roster = set(round_.first_ids)
    unknown = [first_id for first_id in first_ids if first_id not in roster]
    if unknown:
        raise CleanConflict(f'名单引用了本轮以外的首执：{unknown[0]}')

    prior = _get_request(db, request_id)
    if prior is not None:
        if prior[1] != receipt_id:
            raise CleanConflict('请求号已用于其他收件，同号不得串收件')
        if prior[2] != _canonical_params(first_ids):
            raise CleanConflict('同一 request_id 的签册名单参数不一致')
        if prior[3] in ('issued', 'tainted') and prior[5]:
            status = 200 if prior[3] == 'issued' else 409
            return SignResult(status, json.loads(prior[5]), replayed=True)

    with db:
        db.execute('BEGIN IMMEDIATE')
        _ensure_pending_request(db, receipt_id, request_id, first_ids)

    try:
        records = fetch_contacts(contact_url, receipt_id)
    except ContactUnavailable as error:
        # 断联失答未核清：原请求留为待核，同号同参重投继续查办。
        body = {
            'status': 'pending',
            'request_id': request_id,
            'reason': f'接触台记录待核：{error}',
        }
        return SignResult(202, body)

    return _finalize(db, receipt_id, request_id, first_ids, records)
