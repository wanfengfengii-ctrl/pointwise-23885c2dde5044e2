from dataclasses import dataclass

from intake.marks import OriginalMark, validate_marks
from layout.sheets import IssuedSheet


@dataclass(frozen=True)
class ObservedCandidates:
    mark: OriginalMark
    slots: tuple[str, ...]


def normalize_observations(sheet: IssuedSheet, raw: object) -> tuple[ObservedCandidates, ...]:
    if not isinstance(raw, (list, tuple)):
        raise ValueError('观察须逐笔提供')
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError('每笔观察须含原笔号和候选列表')
    marks = validate_marks(item[0] for item in raw)
    defined = {slot.name for slot in sheet.spec.slots}
    observations: list[ObservedCandidates] = []
    for mark, (_, slots) in zip(marks, raw):
        if not isinstance(slots, (list, tuple)) or not slots:
            raise ValueError(f'{mark.number} 至少需要一个候选试色位')
        if any(not isinstance(slot, str) or slot not in defined for slot in slots):
            raise ValueError(f'{mark.number} 引用了本单之外的试色位')
        observations.append(ObservedCandidates(mark, tuple(dict.fromkeys(slots))))
    return tuple(observations)
