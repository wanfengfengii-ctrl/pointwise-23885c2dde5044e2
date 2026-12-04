import json
import sqlite3
from dataclasses import dataclass

from intake.marks import OriginalMark
from intake.observations import ObservedCandidates, normalize_observations
from intake.photos import PhotoOriginal, validate_photo
from layout.catalog import load_sheet
from placement.assignments import analyze_assignments
from placement.candidates import CandidateSet
from placement.ledger import record_first_placements
from placement.results import PlacementView, build_placement_view


@dataclass(frozen=True)
class PhotoReceipt:
    receipt_id: int
    sheet_id: int
    photo: PhotoOriginal
    observations: tuple[ObservedCandidates, ...]

    @property
    def candidates(self) -> CandidateSet:
        return CandidateSet(tuple((row.mark.number, row.slots) for row in self.observations))


@dataclass(frozen=True)
class ReceiptOrigin:
    receipt_id: int
    filename: str


def init_intake_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS photos (
            receipt_id INTEGER PRIMARY KEY,
            sheet_id INTEGER NOT NULL REFERENCES sheets(sheet_id),
            filename TEXT NOT NULL,
            content BLOB NOT NULL CHECK (length(content) > 0)
        );
        CREATE INDEX IF NOT EXISTS photos_by_sheet ON photos(sheet_id, receipt_id);
        CREATE TABLE IF NOT EXISTS original_marks (
            receipt_id INTEGER NOT NULL REFERENCES photos(receipt_id),
            position INTEGER NOT NULL,
            mark TEXT NOT NULL,
            slots_json TEXT NOT NULL,
            PRIMARY KEY (receipt_id, mark),
            UNIQUE (receipt_id, position)
        );
    ''')


def submit_photo(
    db: sqlite3.Connection, sheet_id: int, filename: str, content: bytes, observations: object
) -> tuple[PhotoReceipt, PlacementView]:
    with db:
        db.execute('BEGIN IMMEDIATE')
        sheet = load_sheet(db, sheet_id)
        photo = validate_photo(filename, content)
        observed = normalize_observations(sheet, observations)
        candidates = CandidateSet(tuple((row.mark.number, row.slots) for row in observed))
        analysis = analyze_assignments(candidates)
        if not analysis.feasible:
            raise ValueError('没有覆盖本照片所有笔迹的互斥归属')
        cursor = db.execute(
            'INSERT INTO photos(sheet_id, filename, content) VALUES (?, ?, ?)',
            (sheet_id, photo.filename, photo.content),
        )
        receipt_id = cursor.lastrowid
        db.executemany(
            'INSERT INTO original_marks(receipt_id, position, mark, slots_json) VALUES (?, ?, ?, ?)',
            [
                (receipt_id, position, row.mark.number, json.dumps(row.slots, ensure_ascii=False))
                for position, row in enumerate(observed)
            ],
        )
        first = record_first_placements(db, receipt_id, analysis.forced)
        receipt = PhotoReceipt(receipt_id, sheet_id, photo, observed)
        view = build_placement_view(receipt_id, analysis, first)
    return receipt, view


def load_receipt(db: sqlite3.Connection, receipt_id: int) -> PhotoReceipt:
    row = db.execute(
        'SELECT sheet_id, filename, content FROM photos WHERE receipt_id = ?',
        (receipt_id,),
    ).fetchone()
    if row is None:
        raise KeyError('找不到照片收件')
    sheet_id, filename, content = row
    marks = db.execute(
        'SELECT mark, slots_json FROM original_marks WHERE receipt_id = ? ORDER BY position',
        (receipt_id,),
    )
    observations = tuple(
        ObservedCandidates(OriginalMark(mark), tuple(json.loads(slots_json)))
        for mark, slots_json in marks
    )
    return PhotoReceipt(receipt_id, sheet_id, PhotoOriginal(filename, content), observations)


def list_sheet_receipts(db: sqlite3.Connection, sheet_id: int) -> tuple[ReceiptOrigin, ...]:
    rows = db.execute(
        'SELECT receipt_id, filename FROM photos WHERE sheet_id = ? ORDER BY receipt_id',
        (sheet_id,),
    )
    return tuple(ReceiptOrigin(*row) for row in rows)
