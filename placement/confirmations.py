import sqlite3
from dataclasses import dataclass

from intake.receipts import PhotoReceipt, load_receipt
from placement.assignments import analyze_assignments
from placement.candidates import restrict_candidates
from placement.ledger import (
    ConfirmationRecord,
    load_confirmation,
    load_first_placements,
    record_confirmation,
    record_first_placements,
)
from placement.results import PlacementView, build_placement_view


@dataclass(frozen=True)
class ConfirmationOutcome:
    receipt: PhotoReceipt
    current: PlacementView
    record: ConfirmationRecord | None
    replayed: bool = False
    conflict: str | None = None


def confirm_mark(
    db: sqlite3.Connection, receipt_id: int, mark: str, slot: str, token: str
) -> ConfirmationOutcome:
    if any(not isinstance(value, str) or not value.strip() for value in (mark, slot, token)):
        raise ValueError('补辨须含原笔号、试色位和原确认标识')
    with db:
        db.execute('BEGIN IMMEDIATE')
        receipt = load_receipt(db, receipt_id)
        candidates = receipt.candidates
        placed = load_first_placements(db, receipt_id)
        fixed = {row.mark: row.slot for row in placed}
        analysis = analyze_assignments(restrict_candidates(candidates, fixed))
        current = build_placement_view(receipt_id, analysis, placed)

        prior = load_confirmation(db, receipt_id, token)
        if prior is not None:
            if (prior.mark, prior.slot) == (mark, slot):
                return ConfirmationOutcome(receipt, current, prior, replayed=True)
            return ConfirmationOutcome(receipt, current, None, conflict='原确认标识已用于另一项选择')

        if slot not in dict(analysis.reachable).get(mark, ()):
            return ConfirmationOutcome(receipt, current, None, conflict='该选择与当前归属冲突')

        revised = analyze_assignments(restrict_candidates(candidates, fixed, (mark, slot)))
        new_facts = {number: position for number, position in revised.forced.items() if number not in fixed}
        added = record_first_placements(db, receipt_id, new_facts)
        record = ConfirmationRecord(receipt_id, token, mark, slot, added)
        record_confirmation(db, record)
        current = build_placement_view(receipt_id, revised, placed + added)
        return ConfirmationOutcome(receipt, current, record)
