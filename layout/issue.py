import sqlite3

from layout.catalog import save_sheet
from layout.sheets import IssuedSheet, build_sheet_spec


def issue_sheet(db: sqlite3.Connection, payload: object) -> IssuedSheet:
    spec = build_sheet_spec(payload)
    with db:
        db.execute('BEGIN IMMEDIATE')
        issued = save_sheet(db, spec)
    return issued
