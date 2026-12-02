import math
import os
from pathlib import Path
import sys
import time

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.process_runner import run_conversion_process


pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX subprocess scripts")


def test_success_and_failure(tmp_path):
    assert run_conversion_process([sys.executable, "-c", "print('ok')"], timeout_s=2, cwd=tmp_path) is None
    with pytest.raises(CadFailure) as exc:
        run_conversion_process([sys.executable, "-c", "raise SystemExit(3)"], timeout_s=2, cwd=tmp_path)
    assert exc.value.code == "CONVERTER_FAILED"


def test_timeout_is_bounded(tmp_path):
    started = time.monotonic()
    with pytest.raises(CadFailure) as exc:
        run_conversion_process([sys.executable, "-c", "import time; time.sleep(30)"],
                               timeout_s=.5, cwd=tmp_path)
    assert exc.value.code == "CONVERTER_TIMEOUT"
    assert time.monotonic() - started < 5


def test_noisy_failure_discards_stderr(tmp_path):
    started = time.monotonic()
    child = "import sys, os; sys.stderr.write('x'*(5<<20) + os.getcwd() + '/child'); sys.exit(7)"
    with pytest.raises(CadFailure) as failure:
        run_conversion_process([sys.executable, "-c", child], timeout_s=5, cwd=tmp_path)
    assert failure.value.code == "CONVERTER_FAILED"
    assert failure.value.message == "converter exited with code 7"
    assert time.monotonic() - started < 10


def test_validation_and_unavailable(tmp_path):
    with pytest.raises(CadFailure) as exc:
        run_conversion_process([""], timeout_s=1, cwd=tmp_path)
    assert exc.value.code == "CONVERTER_ARGV_INVALID"
    for timeout in (0, -1, math.nan, math.inf, True):
        with pytest.raises(CadFailure):
            run_conversion_process([sys.executable], timeout_s=timeout, cwd=tmp_path)
    with pytest.raises(CadFailure) as exc:
        run_conversion_process(["/missing/converter"], timeout_s=1, cwd=tmp_path)
    assert exc.value.code == "CONVERTER_UNAVAILABLE"
    with pytest.raises(CadFailure) as exc:
        run_conversion_process([sys.executable], timeout_s=1, cwd=Path("/missing"))
    assert exc.value.code == "CONVERTER_WORKDIR_INVALID"
