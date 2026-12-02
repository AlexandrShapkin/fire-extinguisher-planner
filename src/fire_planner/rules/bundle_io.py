"""Strict JSON interchange for rule bundles."""
from __future__ import annotations
import json
from datetime import date
from pathlib import Path
from typing import Any
from fire_planner.cad.diagnostics import CadFailure
from .bundle import (All, Any as AnyCondition, Not, AttrExists, AttrEquals, AttrIn,
    AttrAtLeast, AttrAtMost, AttrHasAny, EffectiveInterval, Obligation, Rule,
    RuleBundle, Verification, make_bundle)

_ERROR = "RULE_BUNDLE_INVALID"
_ALLOWED_BUNDLE = {"schema_version", "bundle_id", "rules", "verification", "approved_by", "content_hash"}
_ALLOWED_RULE = {"rule_id", "source_document", "edition", "paragraph", "effective", "condition", "obligation", "exceptions", "approved_by"}
_ALLOWED_INTERVAL = {"start", "end"}
_ALLOWED_OBLIGATION = {"kind", "value", "unit", "note"}

def _fail(message: str) -> CadFailure:
    return CadFailure(_ERROR, message)

def _condition_to_dict(c):
    if isinstance(c, (All, AnyCondition)):
        return {"type": c.__class__.__name__.lower(), "children": [_condition_to_dict(x) for x in c.children]}
    if isinstance(c, Not): return {"type": "not", "child": _condition_to_dict(c.child)}
    if isinstance(c, AttrExists): return {"type": "exists", "name": c.name}
    if isinstance(c, AttrEquals): return {"type": "equals", "name": c.name, "value": getattr(c.value, "value", c.value)}
    if isinstance(c, AttrIn): return {"type": "in", "name": c.name, "values": sorted(c.values, key=str)}
    if isinstance(c, AttrAtLeast): return {"type": "at_least", "name": c.name, "n": c.n}
    if isinstance(c, AttrAtMost): return {"type": "at_most", "name": c.name, "n": c.n}
    if isinstance(c, AttrHasAny): return {"type": "has_any", "name": c.name, "values": sorted((getattr(v, "value", v) for v in c.values), key=str)}
    raise _fail("unsupported condition")

def _condition_from_dict(d):
    if not isinstance(d, dict) or "type" not in d: raise _fail("invalid condition")
    typ = d["type"]
    allowed = {"all": {"type", "children"}, "any": {"type", "children"}, "not": {"type", "child"}, "exists": {"type", "name"}, "equals": {"type", "name", "value"}, "in": {"type", "name", "values"}, "at_least": {"type", "name", "n"}, "at_most": {"type", "name", "n"}, "has_any": {"type", "name", "values"}}
    if typ not in allowed or set(d) != allowed[typ]: raise _fail("unknown condition field")
    if typ == "all": return All(tuple(_condition_from_dict(x) for x in d["children"]))
    if typ == "any": return AnyCondition(tuple(_condition_from_dict(x) for x in d["children"]))
    if typ == "not": return Not(_condition_from_dict(d["child"]))
    if typ == "exists": return AttrExists(d["name"])
    if typ == "equals": return AttrEquals(d["name"], d["value"])
    if typ == "in": return AttrIn(d["name"], frozenset(d["values"]))
    if typ == "at_least": return AttrAtLeast(d["name"], d["n"])
    if typ == "at_most": return AttrAtMost(d["name"], d["n"])
    return AttrHasAny(d["name"], frozenset(d["values"]))

def bundle_to_dict(bundle: RuleBundle) -> dict:
    return {"schema_version": bundle.schema_version, "bundle_id": bundle.bundle_id, "verification": bundle.verification.value,
      "approved_by": bundle.approved_by, "content_hash": bundle.content_hash, "rules": [
      {"rule_id": r.rule_id, "source_document": r.source_document, "edition": r.edition, "paragraph": r.paragraph,
       "effective": {"start": r.effective.start.isoformat(), "end": r.effective.end.isoformat()},
       "condition": _condition_to_dict(r.condition), "obligation": {"kind": r.obligation.kind, "value": r.obligation.value, "unit": r.obligation.unit, "note": r.obligation.note},
       "exceptions": list(r.exceptions), "approved_by": r.approved_by} for r in bundle.rules]}

def _strict(d, allowed):
    if not isinstance(d, dict) or set(d) != allowed: raise _fail("unknown or missing field")

def bundle_from_dict(data: dict) -> RuleBundle:
    try:
        _strict(data, _ALLOWED_BUNDLE)
        if data["schema_version"] != "candidate-v1": raise _fail("unsupported schema version")
        rules = []
        for raw in data["rules"]:
            _strict(raw, _ALLOWED_RULE); _strict(raw["effective"], _ALLOWED_INTERVAL); _strict(raw["obligation"], _ALLOWED_OBLIGATION)
            eff = EffectiveInterval(date.fromisoformat(raw["effective"]["start"]), date.fromisoformat(raw["effective"]["end"]))
            ob = raw["obligation"]
            rules.append(Rule(raw["rule_id"], raw["source_document"], raw["edition"], raw["paragraph"], eff, _condition_from_dict(raw["condition"]), Obligation(ob["kind"], ob["value"], ob["unit"], ob["note"]), tuple(raw["exceptions"]), raw["approved_by"]))
        result = make_bundle(data["schema_version"], data["bundle_id"], rules, Verification(data["verification"]), data["approved_by"])
        if result.content_hash != data["content_hash"]: raise _fail("content hash mismatch")
        return result
    except CadFailure: raise
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc: raise _fail("invalid bundle JSON") from exc

def dump_bundle(bundle: RuleBundle, path: str | Path | None = None) -> str:
    text = json.dumps(bundle_to_dict(bundle), sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    if path is not None: Path(path).write_text(text, encoding="utf-8")
    return text

def load_bundle(path: str | Path) -> RuleBundle:
    try: data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc: raise _fail("invalid bundle JSON") from exc
    return bundle_from_dict(data)
