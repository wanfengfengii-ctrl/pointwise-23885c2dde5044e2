from dataclasses import dataclass
from itertools import product

from placement.candidates import CandidateSet


@dataclass(frozen=True)
class AssignmentAnalysis:
    feasible: bool
    reachable: tuple[tuple[str, tuple[str, ...]], ...]

    @property
    def forced(self) -> dict[str, str]:
        return {mark: options[0] for mark, options in self.reachable if len(options) == 1}


def analyze_assignments(candidates: CandidateSet) -> AssignmentAnalysis:
    pairs = candidates.by_mark
    choices = [options for _, options in pairs]
    reachable: list[set[str]] = [set() for _ in pairs]
    feasible = False
    # Each completed tuple contributes only when every stroke has its own slot.
    for assignment in product(*choices):
        if len(set(assignment)) != len(pairs):
            continue
        feasible = True
        for slots, slot in zip(reachable, assignment):
            slots.add(slot)
        # Further assignments cannot add any option once all original edges have a witness.
        if all(len(seen) == len(options) for seen, options in zip(reachable, choices)):
            break
    ordered = tuple(
        (mark, tuple(slot for slot in options if slot in seen))
        for (mark, options), seen in zip(pairs, reachable)
    )
    return AssignmentAnalysis(feasible, ordered)
