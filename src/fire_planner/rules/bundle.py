"""Versioned rule bundles.  Values in this module are machine candidates only."""
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
import hashlib
import json
from math import isfinite
from typing import Any


class Tri(StrEnum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class All:
    children: tuple[Any, ...]
    def evaluate(self, attrs) -> Tri:
        values = tuple(c.evaluate(attrs) for c in self.children)
        return Tri.FALSE if Tri.FALSE in values else (Tri.UNKNOWN if Tri.UNKNOWN in values else Tri.TRUE)


@dataclass(frozen=True)
class Any:
    children: tuple[Any, ...]
    def evaluate(self, attrs) -> Tri:
        values = tuple(c.evaluate(attrs) for c in self.children)
        return Tri.TRUE if Tri.TRUE in values else (Tri.UNKNOWN if Tri.UNKNOWN in values else Tri.FALSE)


@dataclass(frozen=True)
class Not:
    child: Any
    def evaluate(self, attrs) -> Tri:
        value = self.child.evaluate(attrs)
        return {Tri.TRUE: Tri.FALSE, Tri.FALSE: Tri.TRUE, Tri.UNKNOWN: Tri.UNKNOWN}[value]


def _value(attrs, name):
    if hasattr(attrs, "as_mapping"):
        attrs = attrs.as_mapping()
    return attrs.get(name) if isinstance(attrs, dict) else getattr(attrs, name, None)


@dataclass(frozen=True)
class AttrExists:
    name: str
    def evaluate(self, attrs) -> Tri:
        return Tri.UNKNOWN if _value(attrs, self.name) is None else Tri.TRUE


@dataclass(frozen=True)
class AttrEquals:
    name: str
    value: Any
    def evaluate(self, attrs) -> Tri:
        actual = _value(attrs, self.name)
        return Tri.UNKNOWN if actual is None else (Tri.TRUE if actual == self.value else Tri.FALSE)


@dataclass(frozen=True)
class AttrIn:
    name: str
    values: frozenset[Any]
    def evaluate(self, attrs) -> Tri:
        actual = _value(attrs, self.name)
        return Tri.UNKNOWN if actual is None else (Tri.TRUE if actual in self.values else Tri.FALSE)


@dataclass(frozen=True)
class AttrAtLeast:
    name: str
    n: float
    def evaluate(self, attrs) -> Tri:
        actual = _value(attrs, self.name)
        return Tri.UNKNOWN if actual is None else (Tri.TRUE if actual >= self.n else Tri.FALSE)


@dataclass(frozen=True)
class AttrAtMost:
    name: str
    n: float
    def evaluate(self, attrs) -> Tri:
        actual = _value(attrs, self.name)
        return Tri.UNKNOWN if actual is None else (Tri.TRUE if actual <= self.n else Tri.FALSE)


@dataclass(frozen=True)
class AttrHasAny:
    name: str
    values: frozenset[Any]
    def evaluate(self, attrs) -> Tri:
        actual = _value(attrs, self.name)
        return Tri.UNKNOWN if actual is None else (Tri.TRUE if set(actual) & set(self.values) else Tri.FALSE)


_UNSPECIFIED_END = object()


@dataclass(frozen=True)
class Obligation:
    kind: str
    value: Any
    unit: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class EffectiveInterval:
    start: date
    end: date | object = _UNSPECIFIED_END
    def __post_init__(self):
        if self.end is _UNSPECIFIED_END:
            object.__setattr__(self, "end", date.max)
        elif self.end is None:
            raise ValueError("RULE_BUNDLE_INVALID")
        if self.end <= self.start:
            raise ValueError("RULE_BUNDLE_INVALID")
    def covers(self, as_of: date) -> bool:
        return self.start <= as_of < self.end


@dataclass(frozen=True)
class Rule:
    rule_id: str
    source_document: str
    edition: str
    paragraph: str
    effective: EffectiveInterval
    condition: Any
    obligation: Obligation
    exceptions: tuple[str, ...] = ()
    approved_by: str | None = None


class Verification(StrEnum):
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"


@dataclass(frozen=True)
class RuleBundle:
    schema_version: str
    bundle_id: str
    rules: tuple[Rule, ...]
    verification: Verification
    approved_by: str | None
    content_hash: str


def _plain(value):
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {k: _plain(getattr(value, k)) for k in value.__dataclass_fields__}
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(v) for v in value), key=repr)
    if isinstance(value, date):
        return value.isoformat()
    return value


def bundle_content_hash(bundle: RuleBundle) -> str:
    """Return the canonical hash independently of the serialized hash field."""
    canonical = json.dumps([_plain(r) for r in sorted(bundle.rules, key=lambda r: r.rule_id)],
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def make_bundle(schema_version, bundle_id, rules, verification=Verification.UNVERIFIED,
                approved_by=None) -> RuleBundle:
    rules = tuple(rules)
    verification = Verification(verification)
    if not rules or len({r.rule_id for r in rules}) != len(rules):
        raise ValueError("RULE_BUNDLE_INVALID")
    if verification is Verification.VERIFIED and not approved_by:
        raise ValueError("RULE_BUNDLE_INVALID")
    canonical = json.dumps([_plain(r) for r in sorted(rules, key=lambda r: r.rule_id)],
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return RuleBundle(schema_version, bundle_id, rules, verification, approved_by, digest)


def is_authoritative(bundle: RuleBundle, as_of: date) -> bool:
    return (bundle.verification is Verification.VERIFIED and bool(bundle.approved_by)
            and bool(bundle.rules) and all(r.effective.covers(as_of) for r in bundle.rules))
