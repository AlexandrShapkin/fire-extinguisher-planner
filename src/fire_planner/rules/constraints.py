"""Fail-closed bridge from rule evaluations to placement constraints."""
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from math import isfinite
import re


# CLI-compatible, JSON-safe bound for integral placement counts.
MAX_FLOOR_MINIMUM = 2**31 - 1

from .bundle import EffectiveInterval, Obligation, RuleBundle, Verification, bundle_content_hash
from .applicability import evaluate_applicability


class ConstraintKind(StrEnum):
    MIN_RANK = "MIN_RANK"
    MAX_DISTANCE = "MAX_DISTANCE"
    MIN_PER_FLOOR = "MIN_PER_FLOOR"
    EXEMPTION = "EXEMPTION"


class ConstraintProvenance(StrEnum):
    VERIFIED_RULE = "VERIFIED_RULE"
    EXPERIMENTAL = "EXPERIMENTAL"
    EXPLICIT_CLI = "EXPLICIT_CLI"


@dataclass(frozen=True)
class PlacementConstraint:
    constraint_id: str
    kind: ConstraintKind
    value: float | str
    unit: str
    scope: str
    source_rule_id: str | None
    bundle_id: str | None
    bundle_hash: str | None
    effective: EffectiveInterval | None
    verification: Verification | None
    provenance: ConstraintProvenance

    def __post_init__(self):
        if not self.constraint_id or not self.unit or not self.scope:
            raise ValueError("CONSTRAINT_INVALID")
        explicit_cli = self.provenance is ConstraintProvenance.EXPLICIT_CLI
        if not explicit_cli and (not self.source_rule_id or not self.bundle_id
                                 or not self.bundle_hash or not self.effective
                                 or self.verification is None):
            raise ValueError("CONSTRAINT_INVALID")
        if not explicit_cli and (not isinstance(self.effective, EffectiveInterval)
                                 or not re.fullmatch(r"[0-9a-f]{64}", self.bundle_hash, re.IGNORECASE)):
            raise ValueError("CONSTRAINT_INVALID")
        if isinstance(self.value, bool):
            raise ValueError("CONSTRAINT_INVALID")
        if isinstance(self.value, (int, float)):
            if self.kind is ConstraintKind.MIN_PER_FLOOR:
                object.__setattr__(self, "value", normalize_floor_minimum(self.value))
            else:
                try:
                    numeric = float(self.value)
                except (OverflowError, TypeError, ValueError):
                    raise ValueError("CONSTRAINT_INVALID") from None
                if not isfinite(numeric):
                    raise ValueError("CONSTRAINT_INVALID")
                object.__setattr__(self, "value", numeric)
        elif not isinstance(self.value, str) or not self.value:
            raise ValueError("CONSTRAINT_INVALID")


@dataclass(frozen=True)
class ConstraintBridge:
    constraints: tuple[PlacementConstraint, ...]
    rejected: tuple[str, ...]
    normative_authorized: bool
    deduplicated: tuple[str, ...] = ()
    as_of: date | None = None


@dataclass(frozen=True)
class EffectivePlacementConstraints:
    """Single immutable, validated constraint set consumed by placement."""
    constraints: tuple[PlacementConstraint, ...] = ()
    min_per_floor: int | None = None
    max_distance_m: float | None = None
    rejected: tuple[str, ...] = ()
    normative_authorized: bool = False
    deduplicated: tuple[str, ...] = ()
    contributors: tuple[PlacementConstraint, ...] = ()
    as_of: date | None = None
    rejected_contributors: tuple[PlacementConstraint, ...] = ()

    def __iter__(self):
        return iter(self.constraints)

    def __len__(self):
        return len(self.constraints)

    def __getitem__(self, index):
        return self.constraints[index]


def effective_constraints(raw, *, explicit_min=None) -> EffectivePlacementConstraints:
    """Normalize the one placement boundary without losing provenance."""
    rejected = list(getattr(raw, "rejected", ()))
    rows = tuple(getattr(raw, "constraints", raw) or ())
    if explicit_min is not None:
        try:
            explicit_min = normalize_floor_minimum(explicit_min)
        except ValueError:
            raise ValueError("CONSTRAINT_INVALID") from None
    valid = []
    for constraint in rows:
        kind = getattr(constraint, "kind", None)
        if kind not in (ConstraintKind.MIN_PER_FLOOR, ConstraintKind.MAX_DISTANCE):
            rejected.append("CONSTRAINT_UNSUPPORTED_KIND")
            continue
        if constraint.scope != "building":
            rejected.append("CONSTRAINT_SCOPE_UNRESOLVED")
            continue
        try:
            value, unit = canonical_constraint_value(kind, constraint.value, constraint.unit)
        except ValueError as exc:
            rejected.append(str(exc))
            continue
        canonical = PlacementConstraint(
            constraint.constraint_id, kind, value, unit, constraint.scope,
            constraint.source_rule_id, constraint.bundle_id, constraint.bundle_hash,
            constraint.effective, constraint.verification, constraint.provenance)
        key = (kind, constraint.scope, unit, value)
        semantic = (kind, constraint.scope)
        valid.append((key, semantic, canonical))

    def contributor_key(item):
        return (0 if item.verification is Verification.VERIFIED else 1,
                0 if item.provenance is ConstraintProvenance.VERIFIED_RULE else 1,
                item.kind.value, item.scope, item.unit, repr(item.value),
                 item.source_rule_id or "", item.constraint_id, item.bundle_id or "",
                 item.bundle_hash or "",
                 item.effective.start.isoformat() if item.effective else "",
                 item.effective.end.isoformat() if item.effective else "")

    if explicit_min:
        valid.append((
            (ConstraintKind.MIN_PER_FLOOR, "building", "count", explicit_min),
            (ConstraintKind.MIN_PER_FLOOR, "building"),
            PlacementConstraint(
                "cli:min_per_floor", ConstraintKind.MIN_PER_FLOOR,
                explicit_min, "count", "building", None, None, None, None, None,
                ConstraintProvenance.EXPLICIT_CLI,
            ),
        ))

    contributors = tuple(item for _, _, item in sorted(valid, key=lambda row: contributor_key(row[2])))
    groups = {}
    for key, semantic, item in valid:
        groups.setdefault(semantic, {}).setdefault(key, []).append(item)
    conflicted = set()
    for semantic, values in groups.items():
        if len(values) > 1:
            conflicted.add(semantic)
            rejected.append("CONSTRAINT_CONFLICT")
    rejected_contributors = tuple(
        item for semantic, values in groups.items()
        if semantic in conflicted
        for group in values.values()
        for item in group
    )
    rejected_contributors = tuple(
        sorted(rejected_contributors, key=contributor_key))
    accepted = [
        min(group, key=contributor_key)
        for semantic, values in groups.items()
        if semantic not in conflicted
        for group in values.values()
    ]
    accepted.sort(key=contributor_key)
    duplicate_rows = [
        item
        for semantic, values in groups.items()
        if semantic not in conflicted
        for group in values.values()
        for item in sorted(group, key=contributor_key)[1:]
    ]
    deduplicated = tuple(
        item.constraint_id for item in sorted(duplicate_rows, key=contributor_key))
    floor = (None if (ConstraintKind.MIN_PER_FLOOR, "building") in conflicted
             else next((c.value for c in accepted if c.kind is ConstraintKind.MIN_PER_FLOOR), None))
    distance = next((c.value for c in accepted if c.kind is ConstraintKind.MAX_DISTANCE), None)
    as_of = getattr(raw, "as_of", None)
    complete = len(valid) == len(rows) and bool(rows)
    all_authoritative = complete and as_of is not None and all(
        item.provenance is ConstraintProvenance.VERIFIED_RULE
        and item.verification is Verification.VERIFIED for item in contributors)
    all_authoritative = (all_authoritative and as_of is not None
                         and all(item.effective is not None and item.effective.covers(as_of)
                                 for item in contributors))
    return EffectivePlacementConstraints(
        tuple(accepted), floor if floor is not None or (ConstraintKind.MIN_PER_FLOOR, "building") in conflicted
        else explicit_min,
        distance, tuple(dict.fromkeys(rejected)),
        bool(getattr(raw, "normative_authorized", False)) and not rejected
        and all_authoritative,
        deduplicated, contributors, as_of, rejected_contributors)


def _kind(obligation):
    return {
        "min_rank": (ConstraintKind.MIN_RANK, "rank"),
        "max_distance": (ConstraintKind.MAX_DISTANCE, "m"),
        "floor_minimum": (ConstraintKind.MIN_PER_FLOOR, "count"),
        "exemption": (ConstraintKind.EXEMPTION, "bool"),
    }.get(obligation.kind)


def normalize_floor_minimum(value):
    """Return an integral floor count in the inclusive CLI-safe range [0, 2**31-1]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("CONSTRAINT_INVALID")
    if isinstance(value, int):
        normalized = value
    else:
        if not isfinite(value) or not value.is_integer():
            raise ValueError("CONSTRAINT_INVALID")
        normalized = int(value)
    if normalized < 0 or normalized > MAX_FLOOR_MINIMUM:
        raise ValueError("CONSTRAINT_INVALID")
    return normalized


def canonical_constraint_value(kind, value, unit):
    """Validate an application contract and return its canonical value/unit."""
    if kind is ConstraintKind.MIN_PER_FLOOR:
        if unit not in {"count", "per_floor"}:
            raise ValueError("CONSTRAINT_UNIT_UNSUPPORTED")
        if isinstance(value, dict):
            if set(value) != {"per_floor", "total"}:
                raise ValueError("CONSTRAINT_INVALID")
            normalize_floor_minimum(value["total"])
            value = value["per_floor"]
        return normalize_floor_minimum(value), "count"
    if kind is ConstraintKind.MAX_DISTANCE:
        if unit != "m" or isinstance(value, bool):
            raise ValueError("CONSTRAINT_UNIT_UNSUPPORTED")
        try:
            value = float(value)
        except (OverflowError, TypeError, ValueError):
            raise ValueError("CONSTRAINT_INVALID") from None
        if not isfinite(value) or value <= 0:
            raise ValueError("CONSTRAINT_INVALID")
        return value, "m"
    raise ValueError("CONSTRAINT_UNSUPPORTED_KIND")


def canonical_obligation(obligation):
    """Canonicalize one untrusted trace/candidate obligation independently."""
    if not isinstance(obligation, Obligation):
        raise ValueError("CONSTRAINT_INVALID")
    mapped = _kind(obligation)
    if mapped is None:
        raise ValueError("CONSTRAINT_UNSUPPORTED_KIND")
    if mapped[0] is ConstraintKind.MIN_RANK:
        if obligation.unit != "rank" or not isinstance(obligation.value, str) or not obligation.value:
            raise ValueError("CONSTRAINT_UNIT_UNSUPPORTED")
        return obligation.kind, obligation.value, "rank"
    if mapped[0] is ConstraintKind.EXEMPTION:
        if obligation.unit not in (None, "bool") or not isinstance(obligation.value, bool):
            raise ValueError("CONSTRAINT_UNIT_UNSUPPORTED")
        return obligation.kind, obligation.value, "bool"
    value, unit = canonical_constraint_value(mapped[0], obligation.value, obligation.unit or mapped[1])
    return obligation.kind, value, unit


def materialize_obligation(obligation, attributes):
    """Expand a floor obligation from the authoritative rule value."""
    if not isinstance(obligation, Obligation):
        raise ValueError("CONSTRAINT_INVALID")
    if obligation.kind != "floor_minimum":
        return obligation
    if obligation.unit not in {"count", "per_floor"} or isinstance(obligation.value, bool):
        raise ValueError("CONSTRAINT_UNIT_UNSUPPORTED")
    if not isinstance(obligation.value, (int, float)):
        raise ValueError("CONSTRAINT_INVALID")
    floors = getattr(attributes, "floor_count", None)
    if isinstance(floors, bool) or not isinstance(floors, int) or floors < 0:
        raise ValueError("CONSTRAINT_INVALID")
    per_floor = normalize_floor_minimum(obligation.value)
    try:
        total = per_floor * floors
    except (OverflowError, TypeError):
        raise ValueError("CONSTRAINT_INVALID") from None
    if total > MAX_FLOOR_MINIMUM:
        raise ValueError("CONSTRAINT_INVALID")
    return type(obligation)("floor_minimum", {"per_floor": per_floor, "total": total},
                           "count", obligation.note)


def constraints_from_evaluation(evaluation, *, bundle: RuleBundle, as_of: date) -> ConstraintBridge:
    """Bridge only a self-consistent, authoritative evaluation.

    Evaluation data is untrusted: its rule ids, hash/date and blockers are checked
    before any placement constraint can be authorized.
    """
    rejected: list[str] = []
    if (not isinstance(bundle, RuleBundle) or not bundle.rules or not bundle.bundle_id
            or not bundle.content_hash):
        return ConstraintBridge((), ("BUNDLE_INCOMPLETE",), False)
    if not isinstance(bundle, RuleBundle) or bundle.content_hash != bundle_content_hash(bundle):
        rejected.append("BUNDLE_HASH_MISMATCH")
    if isinstance(bundle, RuleBundle):
        if bundle.verification is not Verification.VERIFIED or not bundle.approved_by:
            rejected.append("BUNDLE_UNVERIFIED")
        if not all(rule.effective.covers(as_of) for rule in bundle.rules):
            rejected.append("BUNDLE_EXPIRED")
    required = ("bundle_id", "bundle_hash", "as_of", "scope", "attributes",
                "candidate_obligations", "trace")
    if any(not hasattr(evaluation, field) for field in required):
        rejected.append("EVALUATION_IDENTITY_MISSING")
    if getattr(evaluation, "bundle_id", None) != bundle.bundle_id:
        rejected.append("EVALUATION_BUNDLE_ID_MISMATCH")
    if getattr(evaluation, "bundle_hash", None) != bundle.content_hash:
        rejected.append("EVALUATION_BUNDLE_HASH_MISMATCH")
    if getattr(evaluation, "as_of", None) != as_of:
        rejected.append("EVALUATION_DATE_MISMATCH")
    if getattr(evaluation, "scope", None) != "building":
        rejected.append("EVALUATION_SCOPE_MISMATCH")
    blocked = getattr(evaluation, "blocked", ())
    if not isinstance(blocked, tuple):
        rejected.append("EVALUATION_BLOCKERS_INVALID")
        blocked = ()
    if blocked:
        rejected.extend(getattr(item, "code", "EVALUATION_BLOCKED") for item in blocked)

    by_id = {rule.rule_id: rule for rule in bundle.rules}
    trace_rows = getattr(evaluation, "trace", ())
    candidate_rows = getattr(evaluation, "candidate_obligations", ())
    if not isinstance(trace_rows, tuple) or not isinstance(candidate_rows, tuple):
        rejected.append("EVALUATION_ROWS_INVALID")
        trace_rows, candidate_rows = (), ()
    trace_ids = [row.get("rule_id") if isinstance(row, dict) else None
                 for row in trace_rows]
    if (any(not rule_id for rule_id in trace_ids)
            or len(set(trace_ids)) != len(trace_ids)):
        rejected.append("EVALUATION_TRACE_INVALID")
    # Re-evaluate the original rules from the same frozen attributes.  An
    # evaluation without those inputs is evidence we cannot independently
    # establish, never a basis for authority.
    applicable = ()
    if hasattr(evaluation, "attributes"):
        reevaluated = evaluate_applicability(bundle, evaluation.attributes, as_of=as_of)
        applicable = reevaluated.applicable
        applicable_ids = {rule.rule_id for rule in applicable}
        expected_ids = tuple(rule.rule_id for rule in applicable)
        if tuple(trace_ids) != expected_ids:
            rejected.append("EVALUATION_RULE_SET_MISMATCH")
        observed_blockers = {getattr(item, "code", "EVALUATION_BLOCKED")
                             for item in blocked}
        required_blockers = {item.code for item in reevaluated.blocked}
        if (required_blockers != observed_blockers
                or len(observed_blockers) != len(blocked)):
            rejected.append("EVALUATION_BLOCKERS_MISMATCH")
    else:
        applicable_ids = set()

    def expected_obligation(rule):
        # Validate the source representation before expanding it.  In
        # particular, a supplied total is never allowed to be silently
        # replaced by a value derived from the current attributes.
        canonical_obligation(rule.obligation)
        return materialize_obligation(rule.obligation, evaluation.attributes)

    def same_obligation(left, right):
        if not isinstance(left, Obligation) or not isinstance(right, Obligation):
            return False
        return (left.kind, left.value, left.unit, left.note) == (
            right.kind, right.value, right.unit, right.note)

    raw = []
    bindings = []
    for index, (trace, obligation) in enumerate(zip(trace_rows, candidate_rows)):
        rule = by_id.get(trace.get("rule_id")) if isinstance(trace, dict) else None
        try:
            expected = expected_obligation(rule) if rule is not None else None
            trace_obligation = trace.get("obligation") if isinstance(trace, dict) else None
            trace_canonical = canonical_obligation(trace_obligation)
            candidate_canonical = canonical_obligation(obligation)
            expected_canonical = canonical_obligation(expected)
        except (AttributeError, TypeError, ValueError):
            trace_canonical = candidate_canonical = expected_canonical = None
        if (rule is None or rule.rule_id not in applicable_ids
                or trace_canonical is None
                or candidate_canonical is None
                or expected_canonical is None
                or not same_obligation(trace_obligation, expected)
                or not same_obligation(obligation, expected)
                or trace_canonical != expected_canonical
                or candidate_canonical != expected_canonical):
            rejected.append("EVALUATION_OBLIGATION_MISMATCH")
            continue
        # Bind only the independently materialized authoritative value.  The
        # candidate is evidence, never the value used to construct placement.
        bindings.append((index, rule, expected))
    if len(trace_rows) != len(candidate_rows) or len(bindings) != len(applicable):
        rejected.append("EVALUATION_OBLIGATION_SET_MISMATCH")
    if rejected:
        # Do not let a partially bound evaluation produce a normative result.
        # Experimental constraints are still useful to explain the attempted run.
        pass
    for _, rule, obligation in bindings:
        if obligation.kind == "exemption" or isinstance(obligation.value, bool):
            rejected.append("BOOLEAN_EXEMPTION_UNSUPPORTED")
            continue
        if obligation.kind == "min_rank":
            rejected.append("CONSTRAINT_UNSUPPORTED_MIN_RANK")
            continue
        mapped = _kind(obligation)
        if mapped is None:
            rejected.append("OBLIGATION_UNSUPPORTED")
            continue
        value, unit = canonical_constraint_value(mapped[0], obligation.value,
                                                 obligation.unit or mapped[1])
        raw.append(PlacementConstraint(
            f"{rule.rule_id}:{mapped[0].value}", mapped[0], value, unit,
            getattr(evaluation, "scope", None) or "building", rule.rule_id, bundle.bundle_id, bundle.content_hash,
            rule.effective, bundle.verification, ConstraintProvenance.EXPERIMENTAL))

    rejected = list(dict.fromkeys(rejected))
    # Keep every canonical applicable row at the bridge boundary.  Grouping,
    # conflict rejection, and representative selection happen exactly once in
    # effective_constraints, after provenance has been fully collected.
    authorized = (not rejected and bool(raw) and bundle.verification is Verification.VERIFIED)
    if authorized:
        raw = [PlacementConstraint(c.constraint_id, c.kind, c.value, c.unit, c.scope,
                                   c.source_rule_id, c.bundle_id, c.bundle_hash,
                                   c.effective, c.verification,
                                   ConstraintProvenance.VERIFIED_RULE) for c in raw]
    return ConstraintBridge(tuple(raw), tuple(rejected), authorized, (), as_of)
