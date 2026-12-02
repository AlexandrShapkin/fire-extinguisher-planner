"""Deterministic resolution of scale hints and evidence."""
import math
from collections.abc import Sequence
from numbers import Real

from fire_planner.cad.diagnostics import Diagnostic, Severity, CadFailure
from fire_planner.cad.scale_types import ScaleEvidence, ScaleResolution, ScaleState
from fire_planner.cad.units import metres_per_unit_hint


def _spread(values: list[float]) -> float:
    return (max(values) - min(values)) / max(values)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    lo, hi = ordered[middle - 1], ordered[middle]
    return lo + (hi - lo) / 2


def resolve_scale(
    insunits: int | None,
    evidence: Sequence[ScaleEvidence],
    *,
    relative_tolerance: float,
) -> ScaleResolution:
    """Resolve evidence into a hint model; only CONFIRMED permits metric operations."""
    if (
        isinstance(relative_tolerance, bool)
        or not isinstance(relative_tolerance, Real)
        or not math.isfinite(relative_tolerance)
        or not 0 <= relative_tolerance < 1
    ):
        raise CadFailure("SCALE_TOLERANCE_INVALID", "relative_tolerance must be finite in [0, 1)")
    if isinstance(evidence, (str, bytes)) or not isinstance(evidence, Sequence) or any(
        not isinstance(item, ScaleEvidence) for item in evidence
    ):
        raise CadFailure("SCALE_EVIDENCE_INVALID", "evidence must be a sequence of ScaleEvidence")
    hint = metres_per_unit_hint(insunits)
    ordered = tuple(sorted(evidence, key=lambda item: (
        item.source_ref, item.factor, item.origin, item.drawing_length,
        item.actual_length_m, item.verified,
    )))
    diagnostics: list[Diagnostic] = []
    unverified = [item for item in ordered if not item.verified]
    if unverified:
        diagnostics.append(Diagnostic(
            "SCALE_UNVERIFIED_EVIDENCE", Severity.INFO,
            "Unverified evidence is retained but cannot confirm scale",
            tuple(f"evidence:{item.source_ref}" for item in sorted(unverified, key=lambda x: x.source_ref)),
        ))
    groups: dict[str, list[ScaleEvidence]] = {}
    for item in ordered:
        if item.verified:
            groups.setdefault(item.source_ref, []).append(item)
    for ref, items in groups.items():
        if _spread([item.factor for item in items]) > relative_tolerance:
            diagnostics.append(Diagnostic(
                "SCALE_EVIDENCE_INCONSISTENT", Severity.WARNING,
                f"Verified evidence for {ref} is internally inconsistent",
                (f"evidence:{ref}",),
            ))
            return ScaleResolution(ScaleState.CONFLICT, None, ordered, tuple(sorted(diagnostics, key=lambda x: (x.code, x.message))))
    representatives: list[tuple[str, float, str]] = []
    for ref, items in sorted(groups.items()):
        factor = _median([item.factor for item in items])
        representatives.append((ref, factor, "manual" if any(item.origin == "manual" for item in items) else ""))
    if not representatives:
        if hint is None:
            diagnostics.append(Diagnostic("SCALE_UNKNOWN", Severity.WARNING, "No verified scale evidence or header hint"))
            return ScaleResolution(ScaleState.UNKNOWN, None, ordered, tuple(sorted(diagnostics, key=lambda x: (x.code, x.message))))
        diagnostics.append(Diagnostic("SCALE_HINT_ONLY", Severity.WARNING, "The header hint is not a confirmation"))
        return ScaleResolution(ScaleState.HINT, hint, ordered, tuple(sorted(diagnostics, key=lambda x: (x.code, x.message))))
    factors = [item[1] for item in representatives]
    refs = tuple(f"evidence:{item[0]}" for item in representatives)
    all_factors = [item.factor for item in ordered if item.verified]
    if hint is not None:
        all_factors.append(hint)
    if _spread(all_factors) > relative_tolerance:
        code = "SCALE_HEADER_CONFLICT" if hint is not None and _spread(
            [item.factor for item in ordered if item.verified]) <= relative_tolerance else "SCALE_EVIDENCE_CONFLICT"
        message = ("Verified evidence conflicts with the header hint" if code == "SCALE_HEADER_CONFLICT"
                   else "Verified evidence factors conflict")
        diagnostics.append(Diagnostic(code, Severity.WARNING, message, refs))
        return ScaleResolution(ScaleState.CONFLICT, None, ordered, tuple(sorted(diagnostics, key=lambda x: (x.code, x.message))))
    factor = _median(factors)
    confirmed = any(origin == "manual" for _, _, origin in representatives) or len(representatives) >= 2
    if confirmed:
        diagnostics.append(Diagnostic("SCALE_CONFIRMED", Severity.INFO, "Scale confirmed by verified evidence"))
        if hint is not None:
            diagnostics.append(Diagnostic("SCALE_HEADER_AGREES", Severity.INFO, "Header hint agrees with verified evidence"))
        state = ScaleState.CONFIRMED
    else:
        diagnostics.append(Diagnostic("SCALE_SINGLE_WITNESS", Severity.WARNING, "A single dimension is not independent confirmation"))
        state = ScaleState.HINT
    return ScaleResolution(state, factor, ordered, tuple(sorted(diagnostics, key=lambda x: (x.code, x.message))))
