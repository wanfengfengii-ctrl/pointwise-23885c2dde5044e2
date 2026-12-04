import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class FirstPlacement:
    first_id: int
    receipt_id: int
    mark: str
    slot: str


@dataclass(frozen=True)
class ConfirmationRecord:
    receipt_id: int
    token: str
    mark: str
    slot: str
    added: tuple[FirstPlacement, ...]


def init_placement_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS first_placements (
            first_id INTEGER PRIMARY KEY,
            receipt_id INTEGER NOT NULL,
            mark TEXT NOT NULL,
            slot TEXT NOT NULL,
            FOREIGN KEY (receipt_id, mark) REFERENCES original_marks(receipt_id, mark),
            UNIQUE (receipt_id, mark),
            UNIQUE (receipt_id, slot)
        );
        CREATE TABLE IF NOT EXISTS confirmations (
            receipt_id INTEGER NOT NULL,
            token TEXT NOT NULL,
            mark TEXT NOT NULL,
            slot TEXT NOT NULL,
            added_json TEXT NOT NULL,
            FOREIGN KEY (receipt_id, mark) REFERENCES original_marks(receipt_id, mark),
            PRIMARY KEY (receipt_id, token)
        );
    ''')


def load_first_placements(db: sqlite3.Connection, receipt_id: int) -> tuple[FirstPlacement, ...]:
    rows = db.execute(
        '''SELECT first_id, receipt_id, mark, slot FROM first_placements
           WHERE receipt_id = ? ORDER BY first_id''',
        (receipt_id,),
    )
    return tuple(FirstPlacement(*row) for row in rows)


def record_first_placements(
    db: sqlite3.Connection, receipt_id: int, placements: Mapping[str, str]
) -> tuple[FirstPlacement, ...]:
    first: list[FirstPlacement] = []
    for mark, slot in placements.items():
        cursor = db.execute(
            'INSERT INTO first_placements(receipt_id, mark, slot) VALUES (?, ?, ?)',
            (receipt_id, mark, slot),
        )
        first.append(FirstPlacement(cursor.lastrowid, receipt_id, mark, slot))
    return tuple(first)


def load_confirmation(
    db: sqlite3.Connection, receipt_id: int, token: str
) -> ConfirmationRecord | None:
    row = db.execute(
        'SELECT mark, slot, added_json FROM confirmations WHERE receipt_id = ? AND token = ?',
        (receipt_id, token),
    ).fetchone()
    if row is None:
        return None
    mark, slot, added_json = row
    added = tuple(FirstPlacement(**item) for item in json.loads(added_json))
    return ConfirmationRecord(receipt_id, token, mark, slot, added)


def record_confirmation(db: sqlite3.Connection, record: ConfirmationRecord) -> None:
    db.execute(
        'INSERT INTO confirmations(receipt_id, token, mark, slot, added_json) VALUES (?, ?, ?, ?, ?)',
        (
            record.receipt_id, record.token, record.mark, record.slot,
            json.dumps([asdict(first) for first in record.added], ensure_ascii=False),
        ),
    )
