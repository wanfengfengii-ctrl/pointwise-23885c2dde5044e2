import json
import sqlite3
from dataclasses import dataclass

from samplebook.order import BookEntry


@dataclass(frozen=True)
class FrozenBook:
    book_id: int
    sheet_id: int
    layer_order: tuple[str, ...]
    entries: tuple[BookEntry, ...]


def init_book_schema(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS books (
            book_id INTEGER PRIMARY KEY,
            sheet_id INTEGER NOT NULL REFERENCES sheets(sheet_id),
            layers_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS book_entries (
            book_id INTEGER NOT NULL REFERENCES books(book_id),
            position INTEGER NOT NULL CHECK (position > 0),
            receipt_id INTEGER NOT NULL,
            mark TEXT NOT NULL,
            first_id INTEGER NOT NULL REFERENCES first_placements(first_id),
            filename TEXT NOT NULL,
            slot TEXT NOT NULL,
            grid_row INTEGER NOT NULL,
            grid_column INTEGER NOT NULL,
            layer TEXT NOT NULL,
            FOREIGN KEY (receipt_id, mark) REFERENCES original_marks(receipt_id, mark),
            PRIMARY KEY (book_id, position),
            UNIQUE (book_id, first_id)
        );
    ''')


def save_frozen_book(
    db: sqlite3.Connection, sheet_id: int, layer_order: tuple[str, ...], entries: tuple[BookEntry, ...]
) -> FrozenBook:
    cursor = db.execute(
        'INSERT INTO books(sheet_id, layers_json) VALUES (?, ?)',
        (sheet_id, json.dumps(layer_order, ensure_ascii=False)),
    )
    book_id = cursor.lastrowid
    db.executemany(
        '''INSERT INTO book_entries(book_id, position, receipt_id, mark, first_id, filename,
                                   slot, grid_row, grid_column, layer) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            (book_id, row.position, row.receipt_id, row.mark, row.first_id, row.filename,
             row.slot, row.row, row.column, row.layer)
            for row in entries
        ],
    )
    return FrozenBook(book_id, sheet_id, layer_order, entries)


def load_frozen_book(db: sqlite3.Connection, book_id: int) -> FrozenBook:
    head = db.execute(
        'SELECT sheet_id, layers_json FROM books WHERE book_id = ?', (book_id,)
    ).fetchone()
    if head is None:
        raise KeyError('找不到成样册')
    sheet_id, layers_json = head
    rows = db.execute(
        '''SELECT position, receipt_id, mark, first_id, filename, slot, grid_row, grid_column, layer
           FROM book_entries WHERE book_id = ? ORDER BY position''',
        (book_id,),
    )
    return FrozenBook(book_id, sheet_id, tuple(json.loads(layers_json)), tuple(BookEntry(*row) for row in rows))
