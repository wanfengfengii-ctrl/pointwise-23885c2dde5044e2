import sqlite3

from samplebook.snapshots import FrozenBook, load_frozen_book


def read_book(db: sqlite3.Connection, book_id: int) -> FrozenBook:
    return load_frozen_book(db, book_id)
