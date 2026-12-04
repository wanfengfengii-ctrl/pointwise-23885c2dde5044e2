import sqlite3
from dataclasses import dataclass

from intake.receipts import list_sheet_receipts
from placement.ledger import FirstPlacement, load_first_placements


@dataclass(frozen=True)
class EligibleSample:
    first: FirstPlacement
    filename: str


def collect_eligible_samples(db: sqlite3.Connection, sheet_id: int) -> tuple[EligibleSample, ...]:
    eligible: list[EligibleSample] = []
    for origin in list_sheet_receipts(db, sheet_id):
        for first in load_first_placements(db, origin.receipt_id):
            eligible.append(EligibleSample(first, origin.filename))
    return tuple(eligible)
