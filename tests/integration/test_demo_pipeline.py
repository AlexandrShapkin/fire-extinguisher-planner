import subprocess
import sys
from pathlib import Path


def test_demo_pipeline_uses_active_interpreter_and_three_outcomes():
    script = Path(__file__).parents[2] / "scripts" / "demo_pipeline.py"
    result = subprocess.run([sys.executable, str(script)], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "feasible: exit=0" in result.stdout
    assert "route_length_m=8.000" in result.stdout
    assert "infeasible: exit=2" in result.stdout
    assert "issue=UNCOVERED_REGION" in result.stdout
    assert "tampered: verifier_valid=False issue=UNKNOWN_CANDIDATE" in result.stdout
