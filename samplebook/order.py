from collections.abc import Iterable
from dataclasses import dataclass

from layout.sheets import IssuedSheet
from samplebook.eligibility import EligibleSample


@dataclass(frozen=True)
class BookEntry:
    position: int
    receipt_id: int
    mark: str
    first_id: int
    filename: str
    slot: str
    row: int
    column: int
    layer: str


def order_entries(sheet: IssuedSheet, eligible: Iterable[EligibleSample]) -> tuple[BookEntry, ...]:
    ranks = {layer: rank for rank, layer in enumerate(sheet.spec.layers.names)}
    slots = {slot.name: slot for slot in sheet.spec.slots}

    def sort_key(sample: EligibleSample) -> tuple[int, int, int, int, str]:
        first = sample.first
        slot = slots[first.slot]
        return ranks[slot.layer], slot.row, slot.column, first.receipt_id, first.mark

    entries: list[BookEntry] = []
    for position, sample in enumerate(sorted(eligible, key=sort_key), start=1):
        first = sample.first
        slot = slots[first.slot]
        entries.append(BookEntry(
            position, first.receipt_id, first.mark, first.first_id, sample.filename,
            slot.name, slot.row, slot.column, slot.layer,
        ))
    return tuple(entries)
