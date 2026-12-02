"""Affine normalization of raw geometry without unit conversion or snapping."""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Sequence

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.raw_types import (
    RawArc, RawBoundaryLoop, RawCircle, RawFlattenedCurve, RawImageRef,
    RawPolyline, RawPrimitive, RawSegment, RawTextAnchor, Transform,
)


def _provenance(item: RawPrimitive, transform: Transform):
    return replace(item.provenance, transform_chain=item.provenance.transform_chain + (transform,))


def _checked(point: tuple[float, float]) -> tuple[float, float]:
    if not all(math.isfinite(value) for value in point):
        raise CadFailure("NORMALIZE_NONFINITE", "Normalization produced a non-finite coordinate")
    return point


def _bbox(transform: Transform, bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    corners = [_checked(transform.apply((bbox[0], bbox[1]))),
               _checked(transform.apply((bbox[0], bbox[3]))),
               _checked(transform.apply((bbox[2], bbox[1]))),
               _checked(transform.apply((bbox[2], bbox[3])))]
    xs, ys = zip(*corners)
    return (min(xs), min(ys), max(xs), max(ys))


def normalize_primitives(
    primitives: Sequence[RawPrimitive], *, transform: Transform
) -> tuple[RawPrimitive, ...]:
    """Apply *transform* while appending it to provenance.

    An identity transform is a deliberate no-op: the input tuple is returned
    unchanged and its provenance chain does not grow.
    """
    values = tuple(primitives)
    if transform.is_identity:
        return values
    scale = math.hypot(transform.m11, transform.m21)
    for item in values:
        if isinstance(item, RawPolyline) and any(item.bulges) and (transform.is_reflection or not transform.is_conformal):
            raise CadFailure("NORMALIZE_UNSUPPORTED_BULGE", "Bulges require a non-reflecting conformal transform")
        if isinstance(item, (RawCircle, RawArc)) and (transform.is_reflection or not transform.is_conformal):
            raise CadFailure("NORMALIZE_UNSUPPORTED_CIRCULAR",
                             "Circular geometry requires a non-reflecting conformal transform")
    result: list[RawPrimitive] = []
    for item in values:
        provenance = _provenance(item, transform)
        if isinstance(item, RawSegment):
            result.append(RawSegment(_checked(transform.apply(item.start)), _checked(transform.apply(item.end)), provenance))
        elif isinstance(item, RawPolyline):
            result.append(RawPolyline(tuple(_checked(transform.apply(p)) for p in item.points), item.closed, provenance, item.bulges))
        elif isinstance(item, RawArc):
            result.append(RawArc(_checked(transform.apply(item.center)), item.radius * abs(scale),
                                 item.start_angle_deg + transform.rotation_deg,
                                 item.end_angle_deg + transform.rotation_deg, provenance))
        elif isinstance(item, RawCircle):
            result.append(RawCircle(_checked(transform.apply(item.center)), item.radius * abs(scale), provenance))
        elif isinstance(item, RawFlattenedCurve):
            result.append(RawFlattenedCurve(tuple(_checked(transform.apply(p)) for p in item.points),
                                            None if item.flattening_tolerance is None else item.flattening_tolerance * abs(scale),
                                            provenance))
        elif isinstance(item, RawBoundaryLoop):
            result.append(RawBoundaryLoop(tuple(_checked(transform.apply(p)) for p in item.points), item.is_outer, provenance))
        elif isinstance(item, RawTextAnchor):
            result.append(RawTextAnchor(_bbox(transform, item.bbox), item.text, provenance))
        elif isinstance(item, RawImageRef):
            result.append(RawImageRef(_bbox(transform, item.bbox), item.image_ref, provenance))
    return tuple(result)
