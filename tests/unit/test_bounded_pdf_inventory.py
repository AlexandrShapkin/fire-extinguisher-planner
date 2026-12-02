import sys
import time

import pytest

from fixtures.pdf_factory import write_pdf
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.pdf import bounded_inventory
from fire_planner.pdf.reader import inspect_pdf


def test_bounded_result_matches_reader(tmp_path):
    path = write_pdf(tmp_path / "source.pdf", ("vector", "rotated"))
    original = path.read_bytes()
    bounded = bounded_inventory.inspect_pdf_bounded(path, timeout_s=10)
    assert bounded == inspect_pdf(path)
    assert bounded.scale_confirmed is False
    assert path.read_bytes() == original


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX-style test worker")
def test_bounded_timeout(monkeypatch, tmp_path):
    path = write_pdf(tmp_path / "source.pdf", ("vector",))
    monkeypatch.setattr(
        bounded_inventory, "_build_worker_argv",
        lambda *args: [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    with pytest.raises(CadFailure, match="timed out") as failure:
        bounded_inventory.inspect_pdf_bounded(path, timeout_s=0.2)
    assert failure.value.code == "PDF_TIMEOUT"


def test_bounded_validation(tmp_path):
    path = write_pdf(tmp_path / "source.pdf", ("vector",))
    for timeout in (0, float("nan"), float("inf"), True):
        with pytest.raises(CadFailure) as failure:
            bounded_inventory.inspect_pdf_bounded(path, timeout_s=timeout)
        assert failure.value.code == "PDF_TIMEOUT_INVALID"
    with pytest.raises(CadFailure) as failure:
        bounded_inventory.inspect_pdf_bounded(path, timeout_s=1, max_pages=0)
    assert failure.value.code == "PDF_LIMIT_INVALID"


def _worker_failure(tmp_path, monkeypatch, script, timeout=5):
    source = write_pdf(tmp_path / "source.pdf", ("vector",))
    monkeypatch.setattr(bounded_inventory, "_build_worker_argv",
                        lambda path, result, *_: [sys.executable, "-c",
                        "import sys\nfrom pathlib import Path\n" + script, str(result)])
    with pytest.raises(CadFailure) as failure:
        bounded_inventory.inspect_pdf_bounded(source, timeout_s=timeout)
    return failure.value


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process group and flock")
def test_timeout_terminates_grandchild(tmp_path, monkeypatch):
    import fcntl

    # A live grandchild holds this lock even if its parent has been killed.
    lock = tmp_path / "grandchild.lock"
    grandchild = (f"import time, fcntl; f=open({str(lock)!r}, 'w'); "
                  "fcntl.flock(f, fcntl.LOCK_EX); f.write('ready'); f.flush(); time.sleep(30)")
    script = (f"import subprocess, time\nsubprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
              "time.sleep(30)")
    started = time.monotonic()
    assert _worker_failure(tmp_path, monkeypatch, script, .5).code == "PDF_TIMEOUT"
    with lock.open() as stream:
        assert stream.read() == "ready"
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() - started < 10
                time.sleep(.01)
    assert time.monotonic() - started < 10


def test_malformed_result(tmp_path, monkeypatch):
    failure = _worker_failure(tmp_path, monkeypatch, "Path(sys.argv[-1]).write_text('{not json')")
    assert failure.code == "PDF_RESULT_INVALID"


def test_worker_failure_discards_large_stderr(tmp_path, monkeypatch):
    started = time.monotonic()
    failure = _worker_failure(tmp_path, monkeypatch,
                              "sys.stderr.write('x'*(5<<20) + str(Path.cwd()) + '/child'); sys.exit(4)")
    assert failure.code == "PDF_WORKER_FAILED"
    assert failure.message == "pdf worker exited with code 4"
    assert time.monotonic() - started < 10


def test_worker_error_payload(tmp_path, monkeypatch):
    failure = _worker_failure(tmp_path, monkeypatch, """Path(sys.argv[-1]).write_text(
        '{"error":{"code":"PDF_PASSWORD_REQUIRED","message":"locked"}}')
sys.exit(3)""")
    assert (failure.code, failure.message) == ("PDF_PASSWORD_REQUIRED", "locked")


def test_invalid_error_envelope_is_typed(tmp_path, monkeypatch):
    failure = _worker_failure(tmp_path, monkeypatch, """Path(sys.argv[-1]).write_text(
        '{"error":{"code":"bad code","message":"x"}}')
sys.exit(3)""")
    assert failure.code == "PDF_RESULT_INVALID"
    assert failure.message == "invalid worker error payload"


def test_oversized_result_rejected(tmp_path, monkeypatch):
    size = bounded_inventory._MAX_RESULT_BYTES + 1
    failure = _worker_failure(tmp_path, monkeypatch, f"Path(sys.argv[-1]).write_bytes(b'x'*{size})")
    assert failure.code == "PDF_RESULT_LIMIT"


def test_worker_limits_serialized_payload(tmp_path, monkeypatch):
    failure = _worker_failure(tmp_path, monkeypatch, """
from fire_planner.pdf.bounded_inventory import _write_result, _MAX_RESULT_BYTES
_write_result(Path(sys.argv[-1]), {"value": "x"*(_MAX_RESULT_BYTES + 1)})
""")
    assert failure.code == "PDF_RESULT_LIMIT"
