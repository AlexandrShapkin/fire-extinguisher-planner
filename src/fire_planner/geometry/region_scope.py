"""Explicit plan-region scoping that preserves excluded source geometry."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from .plan_selection import PlanRegion
from .raw_types import Omission, RawPrimitive, bounding_box


@dataclass(frozen=True, slots=True)
class ScopeResult:
    in_scope: tuple[RawPrimitive, ...]
    out_of_scope: tuple[RawPrimitive, ...]
    omissions: tuple[Omission, ...]
    diagnostics: tuple[Diagnostic, ...] = ()


def _intersects(a, b, include_boundary):
    if include_boundary:
        return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def scope_primitives(
    primitives: Sequence[RawPrimitive], *,
    regions: Sequence[PlanRegion],
    include_boundary: bool = True,
) -> ScopeResult:
    if not regions:
        raise CadFailure("SCOPE_NO_REGION", "at least one plan region is required")
    for region in regions:
        box = region.bbox
        if len(box) != 4 or not all(math.isfinite(float(v)) for v in box) or box[0] >= box[2] or box[1] >= box[3]:
            raise CadFailure("SCOPE_INVALID_REGION", "plan region bbox must be finite and min<max")
    inside, outside = [], []
    for primitive in primitives:
        if any(_intersects(bounding_box(primitive), region.bbox, include_boundary) for region in regions):
            inside.append(primitive)
        else:
            outside.append(primitive)
    omissions = (Omission("OUTSIDE PLAN REGION", len(outside),
                          "Primitive lies outside every selected plan region"),) if outside else ()
    return ScopeResult(tuple(inside), tuple(outside), omissions,
                       (Diagnostic("SCOPE_COMPLETE", Severity.INFO,
                                   f"Scoped primitives: {len(inside)} in, {len(outside)} out"),))
