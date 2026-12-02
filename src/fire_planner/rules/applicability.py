from dataclasses import dataclass
from datetime import date
from .bundle import Rule, RuleBundle, Tri


@dataclass(frozen=True)
class BlockedRule:
    rule_id: str
    code: str
    detail: str


@dataclass(frozen=True)
class ApplicabilityResult:
    applicable: tuple[Rule, ...]
    blocked: tuple[BlockedRule, ...]
    diagnostics: tuple[BlockedRule, ...]


def evaluate_applicability(bundle: RuleBundle, attributes, *, as_of: date) -> ApplicabilityResult:
    applicable, blocked = [], []
    for rule in sorted(bundle.rules, key=lambda r: r.rule_id):
        if not rule.effective.covers(as_of):
            blocked.append(BlockedRule(rule.rule_id, "RULE_NOT_IN_FORCE", "Rule interval does not cover date"))
            continue
        outcome = rule.condition.evaluate(attributes)
        if outcome is Tri.TRUE:
            applicable.append(rule)
        elif outcome is Tri.UNKNOWN:
            blocked.append(BlockedRule(rule.rule_id, "MISSING_ATTRIBUTE", "Condition requires an unknown attribute"))
    if not applicable and not blocked:
        blocked.append(BlockedRule("", "NO_APPLICABLE_RULE", "No rule applies"))
    return ApplicabilityResult(tuple(applicable), tuple(blocked), tuple(blocked))
