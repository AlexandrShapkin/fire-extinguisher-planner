"""Deterministic, geometry-only proposals for plan regions."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.raw_types import (
    RawArc, RawBoundaryLoop, RawCircle, RawFlattenedCurve, RawPrimitive,
    RawPolyline, RawSegment, ReviewState, SourceId, bounding_box,
)

_GEOMETRY = (RawSegment, RawPolyline, RawArc, RawCircle, RawFlattenedCurve, RawBoundaryLoop)

@dataclass(frozen=True, slots=True)
class PlanRegion:
    ref: str
    bbox: tuple[float, float, float, float]
    kind: str
    evidence: tuple[str, ...]
    floor_label: str | None
    review_state: ReviewState


def _gap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    return max(0.0, a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3])


def propose_plan_regions(*, primitives: Sequence[RawPrimitive], source: SourceId,
                          cluster_gap: float, sheet_kind: str = "layout",
                          floor_labels: Mapping[str, str] | None = None) -> tuple[PlanRegion, ...]:
    """Cluster geometric primitive boxes without inferring floors or rooms."""
    if sheet_kind not in {"modelspace", "layout", "pdf_page_region"}:
        raise CadFailure("PLAN_KIND_INVALID", "sheet_kind is not a supported plan kind")
    if isinstance(cluster_gap, bool) or not isinstance(cluster_gap, (int, float)) or not math.isfinite(float(cluster_gap)) or cluster_gap < 0:
        raise CadFailure("PLAN_CLUSTER_GAP_INVALID", "cluster_gap must be finite and non-negative")
    groups: dict[str, list[tuple[tuple[float, float, float, float], RawPrimitive]]] = {}
    for primitive in primitives:
        if isinstance(primitive, _GEOMETRY):
            groups.setdefault(primitive.provenance.sheet_ref, []).append((bounding_box(primitive), primitive))
    result: list[PlanRegion] = []
    for ref, items in groups.items():
        clusters: list[list[tuple[tuple[float, float, float, float], RawPrimitive]]] = []
        for item in items:
            matching = [cluster for cluster in clusters if any(_gap(item[0], existing[0]) <= cluster_gap for existing in cluster)]
            if not matching:
                clusters.append([item])
            else:
                target = matching[0]
                target.append(item)
                for other in matching[1:]:
                    target.extend(other)
                    clusters.remove(other)
        for cluster in clusters:
            boxes = [item[0] for item in cluster]
            bbox = (min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes))
            evidence = (f"sheet:{ref}", f"primitives:{len(cluster)}", f"cluster_gap:{cluster_gap}", f"source:{source.sha256[:8]}")
            result.append(PlanRegion(ref, bbox, sheet_kind, evidence, floor_labels.get(ref) if floor_labels else None, ReviewState.PROPOSED))
    return tuple(sorted(result, key=lambda item: (item.ref, item.bbox)))
