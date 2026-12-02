"""Deterministic, non-authoritative semantic classification of raw primitives.

Text and images are annotations; boundary loops are fills.  Small block
contents are symbols, while long unhinted geometry is structural evidence.
Layer hints are evidence only and never establish a wall or any confirmed
meaning.  Every primitive is classified exactly once and unknown geometry is
preserved.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Mapping

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from .raw_types import (
    RawArc, RawBoundaryLoop, RawCircle, RawFlattenedCurve, RawImageRef,
    RawPolyline, RawPrimitive, RawSegment, RawTextAnchor, bounding_box,
    primitive_kind,
)


class PrimitiveClass(StrEnum):
    STRUCTURAL = "structural"
    FILL = "fill"
    ANNOTATION = "annotation"
    SYMBOL = "symbol"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SymbolThreshold:
    mode: Literal["absolute", "relative"]
    value: float

    def __post_init__(self) -> None:
        if self.mode not in {"absolute", "relative"}:
            raise CadFailure("SEMANTICS_INVALID", "threshold mode must be absolute or relative")
        if not math.isfinite(self.value) or self.value <= 0:
            raise CadFailure("SEMANTICS_INVALID", "threshold value must be finite and positive")
        if self.mode == "relative" and self.value > 0.5:
            raise CadFailure("SEMANTICS_INVALID", "relative threshold must not exceed 0.5")


@dataclass(frozen=True, slots=True)
class ClassifiedPrimitives:
    structural: tuple[RawPrimitive, ...]
    fills: tuple[RawPrimitive, ...]
    annotation: tuple[RawPrimitive, ...]
    symbols: tuple[RawPrimitive, ...]
    unknown: tuple[RawPrimitive, ...]
    diagnostics: tuple[Diagnostic, ...]

    def to_dict(self) -> dict[str, object]:
        return {"counts": {
            "structural": len(self.structural), "fill": len(self.fills),
            "annotation": len(self.annotation), "symbol": len(self.symbols),
            "unknown": len(self.unknown),
        }}


_GEOMETRY = (RawSegment, RawPolyline, RawArc, RawCircle, RawFlattenedCurve)


def _key(p: RawPrimitive) -> tuple[object, ...]:
    return (p.provenance.source_sha256, p.provenance.sheet_ref,
            primitive_kind(p), bounding_box(p), repr(p.to_dict()))


def _hint(layer: str | None, hints: Mapping[str, str] | None) -> PrimitiveClass | None:
    if layer is None or hints is None:
        return None
    for pattern, value in sorted(hints.items()):
        try:
            result = PrimitiveClass(value.lower())
        except (AttributeError, ValueError) as exc:
            raise CadFailure("SEMANTICS_INVALID", f"invalid layer hint mapping: {value!r}") from exc
        if layer == pattern or re.match(pattern, layer):
            return result
    return None


def classify_primitives(
    primitives: tuple[RawPrimitive, ...] | list[RawPrimitive],
    *,
    layer_hints: Mapping[str, str] | None = None,
    threshold: SymbolThreshold | None = None,
    reference_diagonal: float | None = None,
    symbol_max_size: float = 500.0,
) -> ClassifiedPrimitives:
    if not math.isfinite(symbol_max_size) or symbol_max_size < 0:
        raise CadFailure("SEMANTICS_INVALID", "symbol_max_size must be finite and non-negative")
    if layer_hints is not None:
        for value in layer_hints.values():
            try:
                PrimitiveClass(value.lower())
            except (AttributeError, ValueError) as exc:
                raise CadFailure("SEMANTICS_INVALID", f"invalid layer hint mapping: {value!r}") from exc
    if threshold is None:
        # Deprecated compatibility path: this remains an absolute source-unit cutoff.
        cutoff = symbol_max_size
    elif threshold.mode == "relative":
        if reference_diagonal is None or not math.isfinite(reference_diagonal) or reference_diagonal <= 0:
            raise CadFailure("SEMANTICS_REFERENCE_REQUIRED",
                             "relative threshold requires a finite positive reference_diagonal")
        cutoff = threshold.value * reference_diagonal
    else:
        cutoff = threshold.value
    values = tuple(primitives)
    buckets = {kind: [] for kind in PrimitiveClass}
    for primitive in values:
        if isinstance(primitive, (RawTextAnchor, RawImageRef)):
            kind = PrimitiveClass.ANNOTATION
        elif isinstance(primitive, RawBoundaryLoop):
            kind = PrimitiveClass.FILL
        elif primitive.provenance.block_path and math.dist(
                (bounding_box(primitive)[0], bounding_box(primitive)[1]),
                 (bounding_box(primitive)[2], bounding_box(primitive)[3])) < cutoff:
            kind = PrimitiveClass.SYMBOL
        else:
            hinted = _hint(primitive.provenance.layer, layer_hints)
            if hinted is not None:
                kind = hinted
            elif isinstance(primitive, _GEOMETRY):
                box = bounding_box(primitive)
                diagonal = math.dist((box[0], box[1]), (box[2], box[3]))
                kind = PrimitiveClass.STRUCTURAL if diagonal >= cutoff else PrimitiveClass.UNKNOWN
            else:
                kind = PrimitiveClass.UNKNOWN
        buckets[kind].append(primitive)
    ordered = {kind: tuple(sorted(items, key=_key)) for kind, items in buckets.items()}
    total = sum(len(items) for items in ordered.values())
    if total != len(values):
        raise CadFailure("SEMANTICS_LOST_PRIMITIVE", "classification did not preserve all primitives")
    diagnostics = [Diagnostic("SEMANTICS_COMPLETE", Severity.INFO,
                              f"Classified primitives: { {k.value: len(ordered[k]) for k in PrimitiveClass} }")]
    if ordered[PrimitiveClass.UNKNOWN]:
        diagnostics.append(Diagnostic("SEMANTICS_UNKNOWN", Severity.WARNING,
                                      f"Unknown primitives: {len(ordered[PrimitiveClass.UNKNOWN])}"))
    return ClassifiedPrimitives(
        ordered[PrimitiveClass.STRUCTURAL], ordered[PrimitiveClass.FILL],
        ordered[PrimitiveClass.ANNOTATION], ordered[PrimitiveClass.SYMBOL],
        ordered[PrimitiveClass.UNKNOWN], tuple(diagnostics))
