"""One shared verified data model for HTML, DOCX and PDF engineering reports.

No renderer recomputes placement, coverage or route distances.  Every number
shown in the report is taken from the independently verified report/evidence
payload (and confirmed source-native geometry for room/obstacle areas), with
strict provenance and stale-state gates checked before any export.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import asdict, dataclass
from numbers import Real
from typing import Any

from shapely.geometry import Polygon
from shapely.errors import GEOSException

from . import REPORT_SCHEMA_VERSION, ReportGateError
from .templates import ENGINEERING_TEMPLATE, TEMPLATE_VERSION

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MISSING = "—"


def _get(obj: Any, key: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def fmt_number(value: Any, digits: int = 3) -> str:
    number = _number(value)
    return _MISSING if number is None else f"{number:.{digits}f}"


def fmt_text(value: Any, fallback: str | None = None) -> str:
    if value is None:
        return fallback if fallback is not None else ENGINEERING_TEMPLATE.missing
    text = str(value).strip()
    return text if text else (fallback if fallback is not None else ENGINEERING_TEMPLATE.missing)


def friendly_attribute(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return ENGINEERING_TEMPLATE.missing
    text = str(value).strip()
    return ENGINEERING_TEMPLATE.attribute_labels.get(text, text)


def friendly_type(value: Any) -> str:
    text = str(value or "").strip()
    return ENGINEERING_TEMPLATE.profile_types.get(text, text or ENGINEERING_TEMPLATE.missing)


def friendly_parameter(key: str, value: Any) -> tuple[str, str]:
    label, unit = ENGINEERING_TEMPLATE.parameter_labels.get(key, (key, ""))
    if value is None:
        rendered = ENGINEERING_TEMPLATE.not_specified
    elif isinstance(value, bool):
        rendered = "да" if value else "нет"
    elif isinstance(value, Real) and math.isfinite(float(value)):
        rendered = f"{float(value):.3f}" if isinstance(value, float) else str(value)
    else:
        rendered = str(value)
    return label, f"{rendered} {unit}".strip()


@dataclass(frozen=True)
class RoomRow:
    room_id: str
    display_id: str
    label: str
    category: str
    purpose: str
    fire_class: str
    area_m2: float | None
    area_text: str
    missing_attributes: tuple[str, ...]
    outline: tuple[tuple[float, float], ...] = ()
    holes: tuple[tuple[tuple[float, float], ...], ...] = ()


@dataclass(frozen=True)
class DeviceRow:
    position: str
    candidate_id: str
    room_id: str | None
    room_label: str
    device_type: str
    rank: str
    profile_id: str
    provenance: str
    x_m: float
    y_m: float
    x_text: str
    y_text: str
    effective_distance_limit_m: float | None
    effective_limit_text: str
    max_checked_distance_m: float | None
    max_checked_text: str
    mount_height_m: float | None
    verified_eligible: bool
    covered_samples: int
    constraints: tuple[str, ...]


@dataclass(frozen=True)
class RoomCoverageRow:
    room_id: str
    room_label: str
    required_count: int
    covered_count: int
    uncovered_count: int
    occupied_count: int
    missing_evidence: bool
    no_walkable_samples: bool
    witness_count: int
    max_checked_distance_m: float | None
    max_checked_text: str
    sampling_state: str


@dataclass(frozen=True)
class RouteRow:
    sample_id: str
    region_id: str
    room_id: str
    room_label: str
    selected_room_id: str | None
    selected_room_label: str
    position: str
    length_m: float
    length_text: str
    segment_count: int
    segment_sum_m: float
    segment_sum_text: str
    max_segment_m: float
    max_segment_text: str
    segments: tuple[tuple[float, float, float, float, float], ...]
    is_critical: bool = False


@dataclass(frozen=True)
class ReportModel:
    schema_version: str
    template_version: str
    project_name: str
    report_id: str
    evidence_id: str
    fingerprint: str
    document_date: str
    title: str
    subtitle: str
    status_text: str
    source: dict[str, Any]
    trace: dict[str, Any]
    scale: dict[str, Any]
    profile: dict[str, Any]
    parameters: dict[str, Any]
    rules: dict[str, Any]
    rules_status: str
    rooms: tuple[RoomRow, ...]
    rooms_by_id: dict[str, str]
    devices: tuple[DeviceRow, ...]
    coverage: dict[str, Any]
    counts_text: dict[str, str]
    room_coverage: tuple[RoomCoverageRow, ...]
    critical_route: RouteRow | None
    device_routes: tuple[RouteRow, ...]
    witness_routes: tuple[RouteRow, ...]
    route_segments_limit: int
    placement: dict[str, Any]
    constraints: dict[str, Any]
    objects: dict[str, int]
    topology: dict[str, Any]
    missing_fields: tuple[str, ...]
    limitations: tuple[str, ...]
    methodology: tuple[str, ...]
    verifier: dict[str, Any]
    preview: dict[str, Any] | None
    diagram_truncated: bool
    document_notice: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise ReportGateError(code)


def _source_region(preview: dict | None) -> tuple[float, float, float, float]:
    _require(isinstance(preview, dict), "SOURCE_PREVIEW_MISSING")
    region = preview.get("region")
    _require(isinstance(region, dict), "SOURCE_PREVIEW_INVALID")
    values = [_number(region.get(k)) for k in ("x", "y", "w", "h")]
    _require(all(v is not None for v in values), "SOURCE_PREVIEW_INVALID")
    x, y, w, h = values  # type: ignore[misc]
    _require(float(w) > 0 and float(h) > 0, "SOURCE_PREVIEW_INVALID")  # type: ignore[arg-type]
    return float(x), float(y), float(w), float(h)  # type: ignore[arg-type]


def _room_area_m2(geometry: Any, scale_mpu: float | None) -> float | None:
    if not isinstance(geometry, dict) or geometry.get("coordinate_frame") != "source-native":
        return None
    if scale_mpu is None or not math.isfinite(scale_mpu) or scale_mpu <= 0:
        return None
    try:
        if geometry.get("points", geometry.get("shell")) is not None:
            raw = geometry.get("points", geometry.get("shell"))
            _require(isinstance(raw, list) and len(raw) >= 3, "ROOM_GEOMETRY_INVALID")
            points = [(float(p[0]), float(p[1])) for p in raw]
            if points[0] == points[-1]:
                points = points[:-1]
            holes = []
            for hole in geometry.get("holes", []) or []:
                ring = [(float(p[0]), float(p[1])) for p in hole]
                if ring and ring[0] == ring[-1]:
                    ring = ring[:-1]
                if len(ring) >= 3:
                    holes.append(ring)
            polygon = Polygon(points, holes)
        elif all(k in geometry for k in ("x", "y", "w", "h")):
            x, y, w, h = (float(geometry[k]) for k in ("x", "y", "w", "h"))
            if w <= 0 or h <= 0:
                return None
            polygon = Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
        else:
            return None
        if not polygon.is_valid or polygon.area <= 0:
            return None
        area = polygon.area * scale_mpu * scale_mpu
        return area if math.isfinite(area) and area > 0 else None
    except (TypeError, ValueError, IndexError, GEOSException):
        return None


def _segments(raw: Any) -> tuple[tuple[float, float, float, float, float], ...]:
    result = []
    if not isinstance(raw, list):
        return ()
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ReportGateError("ROUTE_SEGMENT_INVALID")
        a, b, length = item
        if (not isinstance(a, (list, tuple)) or len(a) != 2 or
                not isinstance(b, (list, tuple)) or len(b) != 2):
            raise ReportGateError("ROUTE_SEGMENT_INVALID")
        coords = [_number(v) for v in (*a, *b, length)]
        if any(v is None for v in coords) or float(coords[4]) < 0:  # type: ignore[arg-type]
            raise ReportGateError("ROUTE_SEGMENT_INVALID")
        result.append((float(coords[0]), float(coords[1]),  # type: ignore[arg-type]
                       float(coords[2]), float(coords[3]), float(coords[4])))  # type: ignore[arg-type]
    return tuple(result)


def _route_from_dict(item: dict[str, Any], *, room_labels: dict[str, str],
                     position_by_candidate: dict[str, str], is_critical: bool = False) -> RouteRow:
    segments = _segments(item.get("checked_segments"))
    length = _number(item.get("length_m"))
    _require(length is not None and length >= 0, "ROUTE_LENGTH_INVALID")
    seg_sum = sum(s[4] for s in segments)
    max_seg = max((s[4] for s in segments), default=0.0)
    length_f = float(length)  # type: ignore[arg-type]
    _require(abs(seg_sum - length_f) <= max(1e-6, abs(length_f) * 1e-6), "ROUTE_LENGTH_MISMATCH")
    room_id = str(item.get("room_id") or "")
    selected_id = str(item.get("selected_room_id") or "") or None
    cid = str(item.get("candidate_id") or item.get("selected") or "")
    return RouteRow(
        sample_id=str(item.get("sample_id") or ""),
        region_id=str(item.get("region_id") or ""),
        room_id=room_id,
        room_label=room_labels.get(room_id, ENGINEERING_TEMPLATE.not_confirmed),
        selected_room_id=selected_id,
        selected_room_label=room_labels.get(selected_id or "", ENGINEERING_TEMPLATE.not_confirmed),
        position=position_by_candidate.get(cid, ENGINEERING_TEMPLATE.not_confirmed),
        length_m=length_f,
        length_text=fmt_number(length_f),
        segment_count=len(segments),
        segment_sum_m=seg_sum,
        segment_sum_text=fmt_number(seg_sum),
        max_segment_m=max_seg,
        max_segment_text=fmt_number(max_seg),
        segments=segments,
        is_critical=is_critical,
    )


def _room_outline(geometry: Any) -> tuple[tuple[tuple[float, float], ...], tuple[tuple[tuple[float, float], ...], ...]]:
    if not isinstance(geometry, dict) or geometry.get("coordinate_frame") != "source-native":
        return (), ()
    try:
        raw = geometry.get("points", geometry.get("shell"))
        if raw is not None:
            points = tuple((float(p[0]), float(p[1])) for p in raw)
            if points and points[0] == points[-1]:
                points = points[:-1]
            holes = []
            for hole in geometry.get("holes", []) or []:
                ring = tuple((float(p[0]), float(p[1])) for p in hole)
                if ring and ring[0] == ring[-1]:
                    ring = ring[:-1]
                if len(ring) >= 3:
                    holes.append(ring)
            return points, tuple(holes)
        if all(k in geometry for k in ("x", "y", "w", "h")):
            x, y, w, h = (float(geometry[k]) for k in ("x", "y", "w", "h"))
            if w > 0 and h > 0:
                return ((x, y), (x + w, y), (x + w, y + h), (x, y + h)), ()
    except (TypeError, ValueError, IndexError):
        return (), ()
    return (), ()


def build_report_model(state: Any, result: Any, report: dict | None = None, *,
                       expected_fingerprint: str | None = None,
                       require_verified: bool = True) -> ReportModel:
    """Validate verified payload/provenance and build the shared report model."""
    _require(isinstance(result, dict), "RESULT_MISSING")
    report = report if isinstance(report, dict) else result.get("report")
    _require(isinstance(report, dict), "REPORT_MISSING")
    if require_verified:
        _require(result.get("status") == "verified", "RESULT_NOT_VERIFIED")
        verification = result.get("verification")
        _require(isinstance(verification, dict) and verification.get("valid") is True,
                 "RESULT_VERIFICATION_INVALID")
        _require(verification.get("issues") == [], "RESULT_VERIFICATION_ISSUES")
        _require(verification.get("compliance_authorized") is False,
                 "NORMATIVE_COMPLIANCE_NOT_AUTHORIZED")
        report_verification = report.get("verification")
        _require(isinstance(report_verification, dict) and report_verification.get("valid") is True,
                 "REPORT_VERIFICATION_INVALID")
        _require(report_verification.get("issues") == [], "REPORT_VERIFICATION_ISSUES")
        _require(report.get("sampled_coverage") is True, "SAMPLED_COVERAGE_REQUIRED")
        _require(report.get("experimental_placement") is True, "EXPERIMENTAL_MODE_REQUIRED")
        _require(report.get("normative_compliance") is False, "NORMATIVE_COMPLIANCE_REQUIRED_FALSE")
    evidence = report.get("evidence")
    _require(isinstance(evidence, dict), "EVIDENCE_MISSING")
    if require_verified:
        _require(evidence.get("verification_valid") is True, "EVIDENCE_VERIFICATION_INVALID")
        limits = evidence.get("limits")
        _require(isinstance(limits, dict), "EVIDENCE_LIMITS_MISSING")
        _require(limits.get("sampled_coverage") is True, "EVIDENCE_SAMPLED_COVERAGE_REQUIRED")
        _require(limits.get("whole_area_proof") is False, "WHOLE_AREA_PROOF_NOT_ALLOWED")
        _require(limits.get("normative_compliance") is False, "EVIDENCE_NORMATIVE_REQUIRED_FALSE")

    report_id = result.get("report_id") or report.get("report_id")
    evidence_id = result.get("evidence_id") or evidence.get("evidence_id")
    _require(isinstance(report_id, str) and bool(_HEX64.fullmatch(report_id)), "REPORT_ID_INVALID")
    _require(isinstance(evidence_id, str) and bool(_HEX64.fullmatch(evidence_id)), "EVIDENCE_ID_INVALID")
    if result.get("report_id") and report.get("report_id"):
        _require(result["report_id"] == report["report_id"], "REPORT_ID_MISMATCH")
    if report.get("report_id") and report["report_id"] != report_id:
        _require(report["report_id"] == report_id, "REPORT_ID_MISMATCH")
    if evidence.get("evidence_id"):
        _require(evidence["evidence_id"] == evidence_id, "EVIDENCE_ID_MISMATCH")
    if result.get("evidence_id"):
        _require(result["evidence_id"] == evidence_id, "EVIDENCE_ID_MISMATCH")

    fingerprint = result.get("fingerprint")
    _require(isinstance(fingerprint, str) and bool(fingerprint), "RESULT_FINGERPRINT_MISSING")
    if expected_fingerprint is not None:
        _require(fingerprint == expected_fingerprint, "STALE_RESULT_FINGERPRINT")
    state_result = _get(state, "result")
    if isinstance(state_result, dict) and state_result.get("fingerprint") not in (None, fingerprint):
        _require(state_result.get("fingerprint") == fingerprint, "STALE_RESULT_FINGERPRINT")

    source_info = report.get("source")
    _require(isinstance(source_info, dict), "SOURCE_INFO_MISSING")
    source_sha = source_info.get("sha256")
    _require(isinstance(source_sha, str) and bool(_HEX64.fullmatch(source_sha)), "SOURCE_SHA256_INVALID")
    trace_sha = source_info.get("trace_sha256")
    _require(isinstance(trace_sha, str) and bool(_HEX64.fullmatch(trace_sha)), "TRACE_SHA256_INVALID")
    state_sha = _get(state, "source_sha256")
    _require(isinstance(state_sha, str) and state_sha == source_sha, "STALE_SOURCE_SHA256")
    preview = _get(state, "source_preview")
    _require(isinstance(preview, dict), "SOURCE_PREVIEW_MISSING")
    _require(preview.get("truncated") is False, "SOURCE_PREVIEW_TRUNCATED")
    if preview.get("source_sha256") is not None:
        _require(preview.get("source_sha256") == source_sha, "STALE_SOURCE_PREVIEW")
    preview_format = preview.get("format")
    _require(preview_format in ("dxf", "pdf"), "SOURCE_PREVIEW_FORMAT_INVALID")
    _require(preview.get("coordinate_system") == "top-left-display", "SOURCE_PREVIEW_COORDINATES_INVALID")
    region_x, region_y, region_w, region_h = _source_region(preview)
    _require(preview.get("width") == region_w and preview.get("height") == region_h,
             "SOURCE_PREVIEW_REGION_MISMATCH")

    confirmation = _get(state, "trace_confirmation")
    _require(isinstance(confirmation, dict), "TRACE_CONFIRMATION_MISSING")
    approval = confirmation.get("approval")
    _require(isinstance(approval, dict), "TRACE_APPROVAL_MISSING")
    _require(approval.get("source_sha256") == source_sha, "STALE_TRACE_SOURCE")
    _require(approval.get("trace_sha256") == trace_sha, "STALE_TRACE_APPROVAL")
    state_revision = _get(state, "source_revision")
    if approval.get("revision") is not None:
        _require(state_revision == approval.get("revision"), "STALE_SOURCE_REVISION")
    for key in ("reviewer", "date", "scope_attestation"):
        _require(isinstance(approval.get(key), str) and bool(approval[key].strip()),
                 f"TRACE_APPROVAL_{key.upper()}_MISSING")

    scale_state = _get(state, "scale")
    _require(isinstance(scale_state, dict) and scale_state.get("attested") is True,
             "SCALE_NOT_ATTESTED")
    report_scale = report.get("scale")
    _require(isinstance(report_scale, dict) and report_scale.get("state") == "CONFIRMED",
             "REPORT_SCALE_NOT_CONFIRMED")
    scale_mpu = _number(report_scale.get("metres_per_unit"))
    _require(scale_mpu is not None and float(scale_mpu) > 0,
             "REPORT_SCALE_INVALID")
    scale_mpu = float(scale_mpu)  # type: ignore[arg-type]

    counts = evidence.get("counts")
    _require(isinstance(counts, dict), "EVIDENCE_COUNTS_MISSING")
    for key in ("regions", "required_samples", "covered_samples", "uncovered_samples",
                "occupied_samples", "missing_regions", "all_occupied_regions"):
        value = counts.get(key)
        _require(type(value) is int and value >= 0, "EVIDENCE_COUNTS_INVALID")
    _require(counts["required_samples"] > 0, "NO_REQUIRED_SAMPLES")
    _require(counts["uncovered_samples"] == 0, "UNCOVERED_SAMPLES_PRESENT")
    _require(counts["covered_samples"] == counts["required_samples"], "COVERAGE_INCOMPLETE")
    _require(counts["missing_regions"] == 0, "MISSING_REGION_EVIDENCE")
    regions = evidence.get("regions")
    _require(isinstance(regions, list) and len(regions) == counts["regions"],
             "EVIDENCE_REGIONS_MISMATCH")

    placement = report.get("placement")
    _require(isinstance(placement, dict), "PLACEMENT_MISSING")
    _require(placement.get("uncovered") == [], "PLACEMENT_HAS_UNCOVERED")
    selected = placement.get("selected")
    _require(isinstance(selected, list) and bool(selected), "PLACEMENT_SELECTION_MISSING")
    _require(all(isinstance(item, dict) for item in selected), "PLACEMENT_SELECTION_INVALID")
    evidence_devices = evidence.get("selected_devices")
    _require(isinstance(evidence_devices, list) and all(isinstance(item, dict) for item in evidence_devices),
             "SELECTED_DEVICE_EVIDENCE_MISSING")
    devices_by_id: dict[str, dict[str, Any]] = {}
    for item in evidence_devices:
        cid = item.get("candidate_id")
        _require(isinstance(cid, str) and cid and cid not in devices_by_id,
                 "SELECTED_DEVICE_EVIDENCE_INVALID")
        _require(item.get("verified_eligible") is True, "SELECTED_DEVICE_NOT_VERIFIED")
        devices_by_id[cid] = item
    selected_ids = [item.get("candidate_id") for item in selected]
    _require(all(isinstance(cid, str) and cid for cid in selected_ids), "PLACEMENT_CANDIDATE_ID_MISSING")
    _require(len(selected_ids) == len(set(selected_ids)), "PLACEMENT_DUPLICATE_DEVICE")
    _require(set(selected_ids) == set(devices_by_id), "DEVICE_EVIDENCE_MISMATCH")
    for item in selected:
        cid = item["candidate_id"]
        device = devices_by_id[cid]
        for key in ("x", "y"):
            a, b = _number(item.get(key)), _number(device.get(key))
            _require(a is not None and b is not None and abs(a - b) <= 1e-9,
                     "DEVICE_POSITION_EVIDENCE_MISMATCH")
        if item.get("room_id") is not None and device.get("room_id") is not None:
            _require(str(item["room_id"]) == str(device["room_id"]), "DEVICE_ROOM_EVIDENCE_MISMATCH")

    # Confirmed editor rooms and labels; labels come from the same snapshot
    # bound by source/trace SHA-256 above.
    raw_rooms = _get(state, "rooms")
    _require(isinstance(raw_rooms, list), "STATE_ROOMS_MISSING")
    room_labels: dict[str, str] = {}
    for room in raw_rooms:
        rid = str(_get(room, "id") or "")
        if not rid:
            continue
        label = fmt_text(_get(room, "label"), ENGINEERING_TEMPLATE.missing)
        room_labels[rid] = label
        room_labels[f"room:{rid}"] = label

    def room_label(room_id: Any) -> str:
        if room_id is None:
            return ENGINEERING_TEMPLATE.not_confirmed
        return room_labels.get(str(room_id), ENGINEERING_TEMPLATE.not_confirmed)

    # Independent witness consistency and route summaries.
    witnesses: list[dict[str, Any]] = []
    for region in regions:
        _require(isinstance(region, dict), "EVIDENCE_REGION_INVALID")
        samples = region.get("samples")
        _require(isinstance(samples, list), "EVIDENCE_SAMPLES_INVALID")
        for sample in samples:
            if not isinstance(sample, dict):
                raise ReportGateError("EVIDENCE_SAMPLE_INVALID")
            if sample.get("status") == "covered":
                witness = sample.get("witness")
                _require(isinstance(witness, dict), "COVERED_SAMPLE_WITNESS_MISSING")
                witnesses.append({
                    **witness,
                    "sample_id": sample.get("sample_id"),
                    "region_id": sample.get("region_id", region.get("region_id")),
                    "room_id": sample.get("room_id", region.get("room_id")),
                })
    _require(bool(witnesses), "NO_VERIFIED_WITNESSES")

    position_by_candidate = {cid: f"ОТ-{index}" for index, cid in enumerate(selected_ids, 1)}
    device_rows_raw: list[DeviceRow] = []
    coverage_per_device: dict[str, int] = {cid: 0 for cid in selected_ids}
    for index, item in enumerate(selected, 1):
        cid = item["candidate_id"]
        device = devices_by_id[cid]
        x, y = float(item["x"]), float(item["y"])
        max_distance = _number(device.get("max_checked_qualifying_distance_m"))
        effective_limit = _number(device.get("effective_distance_limit_m"))
        if effective_limit is None:
            effective_limit = _number((evidence.get("limits") or {}).get("effective_distance_limit_m"))
        constraints = device.get("constraints")
        constraints_tuple = tuple(str(c) for c in constraints) if isinstance(constraints, list) else ()
        device_rows_raw.append(DeviceRow(
            position=f"ОТ-{index}",
            candidate_id=cid,
            room_id=str(device.get("room_id")) if device.get("room_id") is not None else None,
            room_label=room_label(device.get("room_id")),
            device_type=friendly_type(device.get("device_type") or report.get("profile", {}).get("device_type")),
            rank=fmt_text(device.get("rank") or (evidence.get("limits") or {}).get("profile_rank")),
            profile_id=fmt_text(device.get("profile_id") or report.get("profile", {}).get("profile_id")),
            provenance=fmt_text(device.get("provenance") or (evidence.get("limits") or {}).get("profile_provenance")),
            x_m=x, y_m=y, x_text=fmt_number(x), y_text=fmt_number(y),
            effective_distance_limit_m=effective_limit,
            effective_limit_text=fmt_number(effective_limit),
            max_checked_distance_m=max_distance,
            max_checked_text=fmt_number(max_distance),
            mount_height_m=_number(device.get("mount_height_m")),
            verified_eligible=device.get("verified_eligible") is True,
            covered_samples=0,
            constraints=constraints_tuple,
        ))

    # Witness rows and per-device covered sample counts.
    route_rows: list[RouteRow] = []
    max_observed = 0.0
    for witness in witnesses:
        cid = witness.get("candidate_id")
        if isinstance(cid, str) and cid in coverage_per_device:
            coverage_per_device[cid] += 1
        route = _route_from_dict(witness, room_labels=room_labels,
                                 position_by_candidate=position_by_candidate)
        max_observed = max(max_observed, route.length_m)
        route_rows.append(route)
    device_rows = tuple(
        DeviceRow(**{**row.__dict__, "covered_samples": coverage_per_device.get(row.candidate_id, 0)})
        for row in device_rows_raw
    )

    critical_raw = evidence.get("critical_route")
    _require(isinstance(critical_raw, dict), "CRITICAL_ROUTE_MISSING")
    critical_route = _route_from_dict(critical_raw, room_labels=room_labels,
                                      position_by_candidate=position_by_candidate,
                                      is_critical=True)
    max_evidence = _number(evidence.get("maximum_checked_qualifying_distance_m"))
    _require(max_evidence is not None, "MAXIMUM_DISTANCE_MISSING")
    tolerance = max(1e-6, max_observed * 1e-6)
    _require(abs(float(max_evidence) - max_observed) <= tolerance, "MAXIMUM_DISTANCE_MISMATCH")  # type: ignore[arg-type]
    _require(abs(critical_route.length_m - max_observed) <= tolerance, "CRITICAL_ROUTE_MISMATCH")
    critical_sample_ids = {row.sample_id for row in route_rows if row.sample_id}
    _require(critical_route.sample_id in critical_sample_ids, "CRITICAL_ROUTE_SAMPLE_MISMATCH")

    # Per-device farthest verified route rows.
    device_routes: list[RouteRow] = []
    for device in device_rows:
        own = [row for row in route_rows if row.position == device.position]
        if own:
            farthest = min(own, key=lambda r: (-r.length_m, r.sample_id, r.region_id))
            _require(device.max_checked_distance_m is not None and
                     abs(device.max_checked_distance_m - farthest.length_m) <= tolerance,
                     "DEVICE_MAX_DISTANCE_MISMATCH")
            device_routes.append(farthest)

    # Room schedule and areas in metric units from confirmed source geometry.
    room_rows: list[RoomRow] = []
    missing_area_rooms: list[str] = []
    missing_attr_rooms: list[str] = []
    for room in raw_rooms:
        rid = str(_get(room, "id") or "")
        attrs = _get(room, "attributes") or {}
        label = fmt_text(_get(room, "label"), ENGINEERING_TEMPLATE.missing)
        category = friendly_attribute(_get(attrs, "category"))
        purpose = friendly_attribute(_get(attrs, "purpose"))
        fire_class = friendly_attribute(_get(attrs, "fire_class"))
        missing_attrs = tuple(
            name for key, name in (("category", "категория"), ("purpose", "назначение"),
                                   ("fire_class", "класс пожара"))
            if not str(_get(attrs, key) or "").strip()
        )
        if missing_attrs:
            missing_attr_rooms.append(f"{label} ({', '.join(missing_attrs)})")
        area = _room_area_m2(_get(room, "geometry"), scale_mpu)
        if area is None:
            missing_area_rooms.append(label)
        room_rows.append(RoomRow(
            room_id=rid,
            display_id=f"room:{rid}" if rid and not rid.startswith("room:") else rid,
            label=label,
            category=category,
            purpose=purpose,
            fire_class=fire_class,
            area_m2=area,
            area_text=fmt_number(area) if area is not None else "Не указана",
            missing_attributes=missing_attrs,
            outline=_room_outline(_get(room, "geometry"))[0],
            holes=_room_outline(_get(room, "geometry"))[1],
        ))

    room_coverage_rows: list[RoomCoverageRow] = []
    for region in regions:
        samples = region.get("samples") or []
        witness_lengths = []
        witness_count = 0
        for sample in samples:
            witness = sample.get("witness") if isinstance(sample, dict) else None
            if isinstance(witness, dict):
                witness_count += 1
                length = _number(witness.get("length_m"))
                if length is not None:
                    witness_lengths.append(length)
        max_len = max(witness_lengths) if witness_lengths else None
        room_id = str(region.get("room_id") or "")
        room_coverage_rows.append(RoomCoverageRow(
            room_id=room_id,
            room_label=room_label(room_id),
            required_count=int(region.get("required_count", 0)),
            covered_count=int(region.get("covered_count", 0)),
            uncovered_count=int(region.get("uncovered_count", 0)),
            occupied_count=int(region.get("occupied_count", 0)),
            missing_evidence=bool(region.get("missing_evidence")),
            no_walkable_samples=bool(region.get("no_walkable_samples")),
            witness_count=witness_count,
            max_checked_distance_m=max_len,
            max_checked_text=fmt_number(max_len),
            sampling_state=fmt_text(region.get("sampling_state"), ENGINEERING_TEMPLATE.missing),
        ))
    _require(sum(row.required_count for row in room_coverage_rows) == counts["required_samples"],
             "ROOM_COVERAGE_COUNT_MISMATCH")
    _require(sum(row.covered_count for row in room_coverage_rows) == counts["covered_samples"],
             "ROOM_COVERAGE_COUNT_MISMATCH")

    # Rules/source provenance: never upgrade absent/unverified metadata.
    rules_raw = report.get("rules")
    rules_payload = dict(rules_raw) if isinstance(rules_raw, dict) else {}
    rules_verified = (
        bool(rules_payload.get("bundle_id"))
        and str(rules_payload.get("verification") or "").upper() in ("VERIFIED", "VERIFIED_RULE")
        and bool(rules_payload.get("bundle_hash"))
        and report.get("normative_compliance") is False
    )
    rules_status = "verified" if rules_verified else "unverified"
    rules_defaults = {
        "bundle_id": ENGINEERING_TEMPLATE.not_specified,
        "bundle_hash": ENGINEERING_TEMPLATE.not_specified,
        "verification": "UNVERIFIED",
        "scope": ENGINEERING_TEMPLATE.not_specified,
        "as_of": ENGINEERING_TEMPLATE.not_specified,
        "bridge_authorized": ENGINEERING_TEMPLATE.not_specified,
        "effective": ENGINEERING_TEMPLATE.not_specified,
    }
    if not rules_payload:
        rules_payload = rules_defaults
    else:
        for key, default in rules_defaults.items():
            if rules_payload.get(key) is None or (
                key != "verification" and not str(rules_payload.get(key) or "").strip()
            ):
                rules_payload[key] = default

    profile_raw = report.get("profile") if isinstance(report.get("profile"), dict) else {}
    evidence_limits = evidence.get("limits") if isinstance(evidence.get("limits"), dict) else {}
    profile = {
        "profile_id": fmt_text(profile_raw.get("profile_id") or evidence_limits.get("profile_id")),
        "device_type_raw": fmt_text(profile_raw.get("device_type") or evidence_limits.get("profile_device_type")),
        "device_type": friendly_type(profile_raw.get("device_type") or evidence_limits.get("profile_device_type")),
        "mode": fmt_text(profile_raw.get("mode"), ENGINEERING_TEMPLATE.not_specified),
        "provenance": fmt_text(evidence_limits.get("profile_provenance"), ENGINEERING_TEMPLATE.not_specified),
        "rank": fmt_text(evidence_limits.get("profile_rank"), ENGINEERING_TEMPLATE.not_specified),
        "fire_classes": ", ".join(str(v) for v in evidence_limits.get("profile_fire_classes", [])) or ENGINEERING_TEMPLATE.not_specified,
        "max_distance_m": _number(evidence_limits.get("profile_max_distance_m")),
        "max_mount_height_m": _number(evidence_limits.get("profile_max_mount_height_m")),
        "effective_distance_limit_m": _number(evidence_limits.get("effective_distance_limit_m")),
        "effective_max_mount_height_m": _number(evidence_limits.get("effective_max_mount_height_m")),
    }

    source = {
        "sha256": source_sha,
        "revision": _get(state, "source_revision"),
        "format": fmt_text(preview_format),
        "binding_format": fmt_text(source_info.get("format"), ENGINEERING_TEMPLATE.not_specified),
        "source_frame": fmt_text(preview.get("source_frame")),
        "page": preview.get("page"),
        "sheet": fmt_text(source_info.get("sheet") or preview.get("page"), ENGINEERING_TEMPLATE.not_specified),
        "region": {"x": region_x, "y": region_y, "w": region_w, "h": region_h},
        "bbox": source_info.get("bbox"),
        "trace_sha256": trace_sha,
        "omissions": len(preview.get("omissions") or []) if isinstance(preview.get("omissions"), list) else 0,
    }
    trace = {
        "reviewer": fmt_text(approval.get("reviewer")),
        "date": fmt_text(approval.get("date")),
        "scope": fmt_text(approval.get("scope_attestation")),
        "decisions": len(approval.get("decisions") or {}) if isinstance(approval.get("decisions"), dict) else 0,
        "source_revision": approval.get("revision") if approval.get("revision") is not None else _get(state, "source_revision"),
        "trace_sha256": trace_sha,
    }
    scale = {
        "metres_per_unit": scale_mpu,
        "state": fmt_text(report_scale.get("state")),
        "attested": True,
    }
    parameters = dict(report.get("parameters") or {})
    constraints = report.get("constraints") if isinstance(report.get("constraints"), dict) else {}
    objects = {
        "rooms": len(_get(state, "rooms") or []),
        "walls": len(_get(state, "walls") or []),
        "doors": len(_get(state, "doors") or []),
        "obstacles": len(_get(state, "obstacles") or []),
        "confirmed_decisions": trace["decisions"],
    }
    readiness = _get(state, "readiness")
    topology = {
        "status": fmt_text(_get(readiness, "status"), ENGINEERING_TEMPLATE.not_confirmed) if isinstance(readiness, dict) else ENGINEERING_TEMPLATE.not_confirmed,
        "portals": len(readiness.get("portals") or []) if isinstance(readiness, dict) else 0,
        "room_links": len(readiness.get("room_links") or []) if isinstance(readiness, dict) else 0,
    }

    limitations: list[str] = []
    for item in report.get("limitations") or []:
        key = str(item)
        text = ENGINEERING_TEMPLATE.limitation_translations.get(key, key)
        if text not in limitations:
            limitations.append(text)
    if not limitations:
        limitations.append(ENGINEERING_TEMPLATE.limitation_translations["no whole-area proof"])

    missing_fields: list[str] = []
    if not rules_verified:
        missing_fields.append(ENGINEERING_TEMPLATE.unverified_rules)
    missing_fields.append(ENGINEERING_TEMPLATE.certified_equipment_missing)
    if missing_area_rooms:
        missing_fields.append("Площадь не подтверждена для помещений: " + ", ".join(missing_area_rooms))
    if missing_attr_rooms:
        missing_fields.append("Не заполнены подтверждённые атрибуты: " + ", ".join(missing_attr_rooms))
    if source["revision"] is None:
        missing_fields.append("Ревизия исходника не указана")
    missing_fields.append("Гарантия покрытия всей площади отсутствует (выборочная проверка контрольных точек)")

    verifier = {
        "result_valid": bool((result.get("verification") or {}).get("valid")) if isinstance(result.get("verification"), dict) else False,
        "report_valid": bool((report.get("verification") or {}).get("valid")) if isinstance(report.get("verification"), dict) else False,
        "evidence_valid": evidence.get("verification_valid") is True,
        "compliance_authorized": bool((result.get("verification") or {}).get("compliance_authorized")) if isinstance(result.get("verification"), dict) else False,
        "normative_compliance": False,
        "sampled_coverage": True,
        "whole_area_proof": False,
        "limitations": tuple(limitations),
    }

    counts_text = {
        "regions": str(counts["regions"]),
        "required_samples": str(counts["required_samples"]),
        "covered_samples": str(counts["covered_samples"]),
        "uncovered_samples": str(counts["uncovered_samples"]),
        "occupied_samples": str(counts["occupied_samples"]),
        "missing_regions": str(counts["missing_regions"]),
        "all_occupied_regions": str(counts["all_occupied_regions"]),
        "maximum_checked_qualifying_distance_m": fmt_number(max_evidence),
        "critical_route_length_m": critical_route.length_text,
        "critical_route_segments": str(critical_route.segment_count),
    }

    # Bounded diagram metadata: full preview remains in state/JSON, but
    # rendering caps are evaluated explicitly for the report.
    segment_count = sum(row.segment_count for row in route_rows)
    diagram_truncated = segment_count > ENGINEERING_TEMPLATE.diagram_segment_limit
    preview_payload = {
        "format": preview_format,
        "page": preview.get("page"),
        "source_frame": preview.get("source_frame"),
        "width": region_w,
        "height": region_h,
        "region": {"x": region_x, "y": region_y, "w": region_w, "h": region_h},
        "primitives": preview.get("primitives") if isinstance(preview.get("primitives"), list) else [],
        "raster_data_uri": preview.get("raster_data_uri"),
    }
    project_name = fmt_text(_get(state, "name"), ENGINEERING_TEMPLATE.missing)
    model = ReportModel(
        schema_version=REPORT_SCHEMA_VERSION,
        template_version=TEMPLATE_VERSION,
        project_name=project_name,
        report_id=report_id,
        evidence_id=evidence_id,
        fingerprint=fingerprint,
        document_date=trace["date"],
        title=ENGINEERING_TEMPLATE.title,
        subtitle=ENGINEERING_TEMPLATE.subtitle,
        status_text=ENGINEERING_TEMPLATE.experimental_status,
        source=source,
        trace=trace,
        scale=scale,
        profile=profile,
        parameters=parameters,
        rules=rules_payload,
        rules_status=rules_status,
        rooms=tuple(room_rows),
        rooms_by_id=room_labels,
        devices=device_rows,
        coverage={
            "counts": {key: counts[key] for key in counts if isinstance(counts[key], (int, str, bool)) or counts[key] is None},
            "limits": dict(evidence_limits),
            "maximum_checked_qualifying_distance_m": float(max_evidence),  # type: ignore[arg-type]
        },
        counts_text=counts_text,
        room_coverage=tuple(room_coverage_rows),
        critical_route=critical_route,
        device_routes=tuple(device_routes),
        witness_routes=tuple(route_rows),
        route_segments_limit=ENGINEERING_TEMPLATE.route_segments_limit,
        placement={
            "selected": list(selected),
            "uncovered": [],
            "objective": placement.get("objective"),
            "optimality": fmt_text(placement.get("optimality"), ENGINEERING_TEMPLATE.not_specified),
        },
        constraints=dict(constraints),
        objects=objects,
        topology=topology,
        missing_fields=tuple(missing_fields),
        limitations=tuple(limitations),
        methodology=ENGINEERING_TEMPLATE.methodology,
        verifier=verifier,
        preview=preview_payload,
        diagram_truncated=diagram_truncated,
        document_notice=ENGINEERING_TEMPLATE.title_page_notice,
    )
    return model


__all__ = [
    "ReportModel", "RoomRow", "DeviceRow", "RoomCoverageRow", "RouteRow",
    "build_report_model", "fmt_number", "fmt_text", "friendly_attribute",
    "friendly_type", "friendly_parameter",
]
