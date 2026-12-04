"""独立接触台的转触台账（contacts.sqlite3）。

接触台与编册台各自落库：这里只负责转触实办记录、请求号幂等和暂候项。
``seq`` 按同一收件内实际办成顺序从 1 编号；``contact_id`` 是台账行号，
在同收件记录中可查回。请求号全局唯一，同号同参复领原结果，
同号改参或串收件抛 :class:`ContactRequestConflict`。
"""
import json
import sqlite3
from dataclasses import dataclass

from clean.taint import wire_object


class ContactRequestConflict(Exception):
    """同号改参或串收件（HTTP 409）。"""


@dataclass(frozen=True)
class AppliedContact:
    contact_id: int
    receipt_id: int
    seq: int
    request_id: str
    donor: str
    recipient: str

    def wire(self) -> dict:
        return {
            'status': 'applied',
            'contact_id': self.contact_id,
            'seq': self.seq,
            'request_id': self.request_id,
            'donor': wire_object(self.donor),
            'recipient': wire_object(self.recipient),
        }


def init_station_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS contacts (
            contact_id INTEGER PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            request_id TEXT NOT NULL,
            donor TEXT NOT NULL,
            recipient TEXT NOT NULL,
            UNIQUE (receipt_id, seq),
            UNIQUE (receipt_id, request_id)
        );
        CREATE TABLE IF NOT EXISTS contact_requests (
            request_id TEXT PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            donor TEXT NOT NULL,
            recipient TEXT NOT NULL,
            params_json TEXT NOT NULL,
            contact_id INTEGER NOT NULL,
            seq INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contact_pending (
            pending_id INTEGER PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            request_id TEXT NOT NULL,
            donor TEXT NOT NULL,
            recipient TEXT NOT NULL,
            reason TEXT NOT NULL,
            UNIQUE (receipt_id, request_id)
        );
    ''')


def _params(donor_label: str, recipient_label: str) -> str:
    return json.dumps(
        {'donor': donor_label, 'recipient': recipient_label},
        ensure_ascii=False, sort_keys=True,
    )


def apply_contact(
    db: sqlite3.Connection,
    receipt_id: int,
    request_id: str,
    donor_label: str,
    recipient_label: str,
) -> tuple[AppliedContact, bool]:
    """登记一笔实办转触。供/受方须已是 :func:`clean.taint.canonical_object`
    归一后的标签（``"tool"`` 或首执号十进制字符串）。返回 (记录, 是否同号复领)。"""
    if donor_label == recipient_label:
        raise ValueError('供方与受方须为不同对象')
    params = _params(donor_label, recipient_label)

    with db:
        db.execute('BEGIN IMMEDIATE')
        prior = db.execute(
            '''SELECT receipt_id, donor, recipient, params_json, contact_id, seq
               FROM contact_requests WHERE request_id = ?''',
            (request_id,),
        ).fetchone()
        if prior is not None:
            old_receipt, old_donor, old_recipient, old_params, contact_id, seq = prior
            if old_receipt != receipt_id:
                raise ContactRequestConflict('请求号已用于其他收件，同号不得串收件')
            if old_params != params:
                raise ContactRequestConflict('同一 request_id 的供方或受方参数不一致')
            contact = AppliedContact(
                contact_id, receipt_id, seq, request_id, old_donor, old_recipient,
            )
            return contact, True

        next_seq = db.execute(
            'SELECT COALESCE(MAX(seq), 0) + 1 FROM contacts WHERE receipt_id = ?',
            (receipt_id,),
        ).fetchone()[0]
        cursor = db.execute(
            '''INSERT INTO contacts(receipt_id, seq, request_id, donor, recipient)
               VALUES (?, ?, ?, ?, ?)''',
            (receipt_id, next_seq, request_id, donor_label, recipient_label),
        )
        contact_id = cursor.lastrowid
        db.execute(
            '''INSERT INTO contact_requests(
                   request_id, receipt_id, donor, recipient, params_json, contact_id, seq)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (request_id, receipt_id, donor_label, recipient_label, params, contact_id, next_seq),
        )
        return AppliedContact(contact_id, receipt_id, next_seq, request_id, donor_label, recipient_label), False


def list_contact_records(db: sqlite3.Connection, receipt_id: int) -> list[dict]:
    """返回该收件的转触数组：实办按 seq 递增，其后为暂候项。"""
    rows = db.execute(
        '''SELECT contact_id, seq, request_id, donor, recipient
           FROM contacts WHERE receipt_id = ? ORDER BY seq''',
        (receipt_id,),
    ).fetchall()
    records = [
        AppliedContact(contact_id, receipt_id, seq, request_id, donor, recipient).wire()
        for contact_id, seq, request_id, donor, recipient in rows
    ]
    pending_rows = db.execute(
        '''SELECT request_id, donor, recipient, reason
           FROM contact_pending WHERE receipt_id = ? ORDER BY pending_id''',
        (receipt_id,),
    ).fetchall()
    for request_id, donor, recipient, reason in pending_rows:
        records.append({
            'status': 'pending',
            'request_id': request_id,
            'donor': wire_object(donor),
            'recipient': wire_object(recipient),
            'reason': reason,
        })
    return records
