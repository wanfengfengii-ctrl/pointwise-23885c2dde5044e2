import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from placement.assignments import AssignmentAnalysis, analyze_assignments
from placement.candidates import CandidateSet, restrict_candidates
from placement.ledger import FirstPlacement, load_first_placements


@dataclass(frozen=True)
class MarkPlacement:
    mark: str
    options: tuple[str, ...]
    first: FirstPlacement | None


@dataclass(frozen=True)
class PlacementView:
    receipt_id: int
    marks: tuple[MarkPlacement, ...]


def build_placement_view(
    receipt_id: int, analysis: AssignmentAnalysis, placed: Iterable[FirstPlacement]
) -> PlacementView:
    if not analysis.feasible:
        raise ValueError('无法为无完整归属的照片建立收件视图')
    by_mark = {row.mark: row for row in placed}
    return PlacementView(receipt_id, tuple(
        MarkPlacement(mark, options, by_mark.get(mark))
        for mark, options in analysis.reachable
    ))


def read_placement(db: sqlite3.Connection, receipt_id: int, candidates: CandidateSet) -> PlacementView:
    placed = load_first_placements(db, receipt_id)
    fixed = {row.mark: row.slot for row in placed}
    analysis = analyze_assignments(restrict_candidates(candidates, fixed))
    return build_placement_view(receipt_id, analysis, placed)
