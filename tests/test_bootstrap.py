import subprocess
import sys


def test_help():
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "--help"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0
    assert "CAD diagnostics" in result.stdout


def test_import_has_no_cad_or_server_side_effects():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys; import fire_planner; import fire_planner.__main__; "
         "assert 'ezdxf' not in sys.modules; assert 'fastapi' not in sys.modules"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
