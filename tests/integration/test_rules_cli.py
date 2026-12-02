import json
from datetime import date
from pathlib import Path
from subprocess import run

from fire_planner.rules.bundle_io import dump_bundle
from fire_planner.rules.engine import candidate_ppr1479_bundle


def _run(*args):
    return run([".venv/bin/python", "-m", "fire_planner", *args], capture_output=True, text=True)


def test_rules_validate_and_evaluate_candidate(tmp_path):
    bundle = tmp_path / "bundle.json"; attrs = tmp_path / "attributes.json"
    dump_bundle(candidate_ppr1479_bundle(), bundle)
    attrs.write_text(json.dumps({"fire_classes": ["A"], "purpose": "public", "floor_count": 2}))
    valid = _run("rules", "validate", str(bundle))
    assert valid.returncode == 0 and json.loads(valid.stdout)["valid"] is True
    evaluated = _run("rules", "evaluate", "--bundle", str(bundle), "--attributes", str(attrs), "--as-of", "2026-12-02")
    result = json.loads(evaluated.stdout)
    assert evaluated.returncode == 0
    assert result["compliance_authorized"] is False
    assert {x["rule_id"] for x in result["trace"]} >= {"NORM-EX-01", "NORM-EX-04"}
    assert any(x["kind"] == "floor_minimum" for x in result["candidate_obligations"])
    assert any(x["code"] == "RULESET_UNVERIFIED" for x in result["blocked"])


def test_rules_cli_errors_are_typed_and_deterministic(tmp_path):
    bad = tmp_path / "bad.json"; bad.write_text("{")
    first = _run("rules", "validate", str(bad)); second = _run("rules", "validate", str(bad))
    assert first.returncode == second.returncode == 1
    assert json.loads(first.stderr)["code"] == "RULE_BUNDLE_INVALID"
    assert first.stdout == second.stdout and first.stderr == second.stderr
