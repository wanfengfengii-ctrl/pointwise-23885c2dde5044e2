import json
import sqlite3

from layout.layers import LayerOrder
from layout.sheets import IssuedSheet, SheetSpec
from layout.slots import Slot


def init_layout_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS sheets (
            sheet_id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            rows INTEGER NOT NULL CHECK (rows > 0),
            columns INTEGER NOT NULL CHECK (columns > 0),
            layers_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sheet_slots (
            sheet_id INTEGER NOT NULL REFERENCES sheets(sheet_id),
            position INTEGER NOT NULL,
            name TEXT NOT NULL,
            grid_row INTEGER NOT NULL,
            grid_column INTEGER NOT NULL,
            layer TEXT NOT NULL,
            PRIMARY KEY (sheet_id, name),
            UNIQUE (sheet_id, grid_row, grid_column),
            UNIQUE (sheet_id, position)
        );
    ''')


def save_sheet(db: sqlite3.Connection, spec: SheetSpec) -> IssuedSheet:
    cursor = db.execute(
        'INSERT INTO sheets(title, rows, columns, layers_json) VALUES (?, ?, ?, ?)',
        (spec.title, spec.rows, spec.columns, json.dumps(spec.layers.names, ensure_ascii=False)),
    )
    sheet_id = cursor.lastrowid
    db.executemany(
        '''INSERT INTO sheet_slots(sheet_id, position, name, grid_row, grid_column, layer)
           VALUES (?, ?, ?, ?, ?, ?)''',
        [
            (sheet_id, position, slot.name, slot.row, slot.column, slot.layer)
            for position, slot in enumerate(spec.slots)
        ],
    )
    return IssuedSheet(sheet_id, spec)


def load_sheet(db: sqlite3.Connection, sheet_id: int) -> IssuedSheet:
    row = db.execute(
        'SELECT title, rows, columns, layers_json FROM sheets WHERE sheet_id = ?',
        (sheet_id,),
    ).fetchone()
    if row is None:
        raise KeyError('找不到试色单')
    title, height, width, layers_json = row
    slots = db.execute(
        '''SELECT name, grid_row, grid_column, layer FROM sheet_slots
           WHERE sheet_id = ? ORDER BY position''',
        (sheet_id,),
    )
    spec = SheetSpec(
        title, height, width, LayerOrder(tuple(json.loads(layers_json))),
        tuple(Slot(*slot) for slot in slots),
    )
    return IssuedSheet(sheet_id, spec)
