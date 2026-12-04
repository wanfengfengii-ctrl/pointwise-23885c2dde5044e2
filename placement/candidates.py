from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class CandidateSet:
    by_mark: tuple[tuple[str, tuple[str, ...]], ...]


def restrict_candidates(
    original: CandidateSet,
    placed: Mapping[str, str],
    selection: tuple[str, str] | None = None,
) -> CandidateSet:
    known = {mark for mark, _ in original.by_mark}
    if set(placed) - known or (selection is not None and selection[0] not in known):
        raise ValueError('归位约束须引用本照片的原笔号')
    restrictions = dict(placed)
    if selection is not None:
        mark, slot = selection
        if mark in restrictions and restrictions[mark] != slot:
            return CandidateSet(tuple(
                (number, () if number == mark else options)
                for number, options in original.by_mark
            ))
        restrictions[mark] = slot
    return CandidateSet(tuple(
        (mark, tuple(slot for slot in options if mark not in restrictions or slot == restrictions[mark]))
        for mark, options in original.by_mark
    ))
