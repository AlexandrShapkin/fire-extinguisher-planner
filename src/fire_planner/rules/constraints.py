"""Fail-closed bridge from rule evaluations to placement constraints."""
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from math import isfinite
import re

from .bundle import EffectiveInterval, RuleBundle, Verification


class ConstraintKind(StrEnum):
    MIN_RANK = "MIN_RANK"
    MAX_DISTANCE = "MAX_DISTANCE"
    MIN_PER_FLOOR = "MIN_PER_FLOOR"
    EXEMPTION = "EXEMPTION"


class ConstraintProvenance(StrEnum):
    VERIFIED_RULE = "VERIFIED_RULE"
    EXPERIMENTAL = "EXPERIMENTAL"


@dataclass(frozen=True)
class PlacementConstraint:
    constraint_id: str
    kind: ConstraintKind
    value: float | str
    unit: str
    scope: str
    source_rule_id: str
    bundle_id: str
    bundle_hash: str
    effective: EffectiveInterval
    verification: Verification
    provenance: ConstraintProvenance

    def __post_init__(self):
        if not self.constraint_id or not self.source_rule_id or not self.unit or not self.scope:
            raise ValueError("CONSTRAINT_INVALID")
        if not isinstance(self.effective, EffectiveInterval):
            raise ValueError("CONSTRAINT_INVALID")
        if not self.bundle_id or not re.fullmatch(r"[0-9a-f]{64}", self.bundle_hash, re.IGNORECASE):
            raise ValueError("CONSTRAINT_INVALID")
        if isinstance(self.value, bool):
            raise ValueError("CONSTRAINT_INVALID")
        if isinstance(self.value, (int, float)):
            if not isfinite(float(self.value)):
                raise ValueError("CONSTRAINT_INVALID")
            object.__setattr__(self, "value", float(self.value))
        elif not isinstance(self.value, str) or not self.value:
            raise ValueError("CONSTRAINT_INVALID")


@dataclass(frozen=True)
class ConstraintBridge:
    constraints: tuple[PlacementConstraint, ...]
    rejected: tuple[str, ...]
    normative_authorized: bool


def _kind(obligation):
    return {
        "min_rank": (ConstraintKind.MIN_RANK, "rank"),
        "max_distance": (ConstraintKind.MAX_DISTANCE, "m"),
        "floor_minimum": (ConstraintKind.MIN_PER_FLOOR, "count"),
        "exemption": (ConstraintKind.EXEMPTION, "bool"),
    }.get(obligation.kind)


def constraints_from_evaluation(evaluation, *, bundle: RuleBundle, as_of: date) -> ConstraintBridge:
    rejected = []
    if not bundle.rules or not bundle.content_hash:
        rejected.append("BUNDLE_INCOMPLETE")
    elif bundle.verification is not Verification.VERIFIED or not bundle.approved_by:
        rejected.append("BUNDLE_UNVERIFIED")
    elif not all(rule.effective.covers(as_of) for rule in bundle.rules):
        rejected.append("BUNDLE_EXPIRED")

    by_id = {rule.rule_id: rule for rule in bundle.rules}
    raw = []
    for index, obligation in enumerate(evaluation.candidate_obligations):
        mapped = _kind(obligation)
        if mapped is None:
            continue
        trace = evaluation.trace[index] if index < len(evaluation.trace) else {}
        rule_id = trace.get("rule_id", "") if isinstance(trace, dict) else ""
        rule = by_id.get(rule_id)
        if rule is None:
            rejected.append("BUNDLE_INCOMPLETE")
            continue
        value = obligation.value
        if isinstance(value, dict):
            value = value.get("per_floor", value.get("total", ""))
        raw.append(PlacementConstraint(
            f"{rule_id}:{mapped[0].value}", mapped[0], value, obligation.unit or mapped[1],
            rule.paragraph or "building", rule_id, bundle.bundle_id, bundle.content_hash,
            rule.effective, bundle.verification, ConstraintProvenance.EXPERIMENTAL,
        ))

    unique = {}
    for constraint in raw:
        key = (constraint.kind, constraint.scope)
        existing = unique.get(key)
        if existing is not None and existing.value != constraint.value:
            rejected.append("CONSTRAINT_CONFLICT")
            unique[key] = None
        elif existing is None and key not in unique:
            unique[key] = constraint
    constraints = [c for c in unique.values() if c is not None]
    authorized = not rejected and bool(constraints) and bundle.verification is Verification.VERIFIED
    if authorized:
        constraints = [
            PlacementConstraint(c.constraint_id, c.kind, c.value, c.unit, c.scope,
                                c.source_rule_id, c.bundle_id, c.bundle_hash, c.effective,
                                c.verification, ConstraintProvenance.VERIFIED_RULE)
            for c in constraints
        ]
    else:
        # A candidate or invalid bundle can never be upgraded by the bridge.
        rejected = list(dict.fromkeys(rejected))
    return ConstraintBridge(tuple(constraints), tuple(rejected), authorized)
