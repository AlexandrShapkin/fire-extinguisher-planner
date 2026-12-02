from __future__ import annotations
import argparse, json, sys
from datetime import date
from pathlib import Path
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.rules.bundle_io import load_bundle, dump_bundle
from fire_planner.rules.engine import evaluate_room
from fire_planner.rules.attributes import RoomFireAttributes, FireClass

def _attrs(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    d["fire_classes"] = frozenset(FireClass(x) for x in d["fire_classes"])
    return RoomFireAttributes(**d)

def run_rules(argv) -> int:
    parser = argparse.ArgumentParser(prog="fire_planner rules")
    sub = parser.add_subparsers(dest="action", required=True)
    val = sub.add_parser("validate"); val.add_argument("bundle")
    ev = sub.add_parser("evaluate"); ev.add_argument("--bundle", required=True); ev.add_argument("--attributes", required=True); ev.add_argument("--as-of", default="2026-12-02"); ev.add_argument("--catalogue")
    try:
        args = parser.parse_args(argv)
        bundle = load_bundle(args.bundle)
        if args.action == "validate":
            print(json.dumps({"valid": True, "bundle_id": bundle.bundle_id, "schema_version": bundle.schema_version}, sort_keys=True)); return 0
        result = evaluate_room(None, bundle, _attrs(args.attributes), (), as_of=date.fromisoformat(args.as_of))
        out = {"compliance_authorized": result.compliance_authorized, "candidate_obligations": [{"kind": o.kind, "value": o.value, "unit": o.unit, "note": o.note} for o in result.candidate_obligations], "blocked": [{"rule_id": b.rule_id, "code": b.code, "detail": b.detail} for b in result.blocked], "trace": [{"rule_id": t["rule_id"]} for t in result.trace]}
        print(json.dumps(out, sort_keys=True, ensure_ascii=False)); return 0
    except (CadFailure, ValueError, OSError, json.JSONDecodeError) as exc:
        code = getattr(exc, "code", "RULE_BUNDLE_INVALID")
        print(json.dumps({"code": code, "message": str(exc)}, sort_keys=True), file=sys.stderr); return 1
