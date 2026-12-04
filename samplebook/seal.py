import sqlite3

from layout.catalog import load_sheet
from samplebook.eligibility import collect_eligible_samples
from samplebook.order import order_entries
from samplebook.snapshots import FrozenBook, save_frozen_book


def seal_book(db: sqlite3.Connection, sheet_id: int) -> FrozenBook:
    with db:
        db.execute('BEGIN IMMEDIATE')
        sheet = load_sheet(db, sheet_id)
        eligible = collect_eligible_samples(db, sheet_id)
        if not eligible:
            raise ValueError('本单还没有已归位、可收入成样册的试色')
        entries = order_entries(sheet, eligible)
        book = save_frozen_book(db, sheet_id, sheet.spec.layers.names, entries)
    return book
