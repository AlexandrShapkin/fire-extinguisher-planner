import errno
import os
import shutil
from pathlib import Path
import sys
import time

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.fingerprint import fingerprint
from fire_planner.cad.oda_command import OdaConfig
from fire_planner.cad.oda_converter import OdaConverter


pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX converter scripts")


_VALID_DXF = """import ezdxf
doc = ezdxf.new("R2018")
doc.modelspace().add_line((0, 0), (1, 0))
doc.saveas(target)
"""


def _fake_converter(tmp_path, body=_VALID_DXF):
    script = tmp_path / "fake-oda"
    script.write_text(
        f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
        "source = next(Path(sys.argv[1]).iterdir())\n"
        "target = Path(sys.argv[2]) / (source.stem + '.dxf')\n" + body
    )
    script.chmod(0o755)
    return OdaConverter(OdaConfig(script, "test-1"))


@pytest.fixture
def paths(tmp_path):
    source = tmp_path / "example.dwg"
    source.write_bytes(b"AC1032 synthetic")
    return source, tmp_path / "out"


def _expect_error(tmp_path, paths, body, code, timeout=10):
    with pytest.raises(CadFailure) as failure:
        _fake_converter(tmp_path, body).convert(*paths, timeout_s=timeout)
    assert failure.value.code == code
    return failure.value


def test_publishes_valid_fingerprinted_dxf(tmp_path, paths):
    source, out = paths
    original = source.read_bytes()
    result = _fake_converter(tmp_path).convert(*paths, timeout_s=10)
    assert list(out.iterdir()) == [result.output_path] == [out / "example.dxf"]
    assert result.output_fingerprint == fingerprint(result.output_path)
    assert result.converter_version == "test-1"
    assert source.read_bytes() == original


def test_missing_output(tmp_path, paths):
    _expect_error(tmp_path, paths, "pass", "CONVERSION_OUTPUT_MISSING")


def test_corrupt_output(tmp_path, paths):
    _expect_error(tmp_path, paths, "target.write_bytes(b'not a dxf')", "CONVERSION_OUTPUT_UNREADABLE")
    assert not list(paths[1].iterdir())


def test_two_outputs(tmp_path, paths):
    _expect_error(tmp_path, paths, _VALID_DXF + "doc.saveas(target.with_name('two.dxf'))",
                  "CONVERSION_OUTPUT_AMBIGUOUS")


def test_nonzero_exit(tmp_path, paths):
    _expect_error(tmp_path, paths, "sys.exit(4)", "CONVERTER_FAILED")


def test_slow_converter_does_not_publish(tmp_path, paths):
    start = time.monotonic()
    _expect_error(tmp_path, paths, "import time; time.sleep(30)", "CONVERTER_TIMEOUT", 0.5)
    assert time.monotonic() - start < 10
    assert not (paths[1] / "example.dxf").exists()


def test_existing_target_unchanged(tmp_path, paths):
    paths[1].mkdir()
    target = paths[1] / "example.dxf"
    target.write_bytes(b"keep")
    _expect_error(tmp_path, paths, _VALID_DXF, "CONVERSION_TARGET_EXISTS")
    assert target.read_bytes() == b"keep"


def test_nonempty_output_directory(tmp_path, paths):
    paths[1].mkdir()
    (paths[1] / "other").touch()
    _expect_error(tmp_path, paths, _VALID_DXF, "CONVERSION_OUTPUT_DIR_NOT_EMPTY")


def test_symlink_output(tmp_path, paths):
    _expect_error(tmp_path, paths, "target.symlink_to(source)", "CONVERSION_OUTPUT_SYMLINK")


def test_unsupported_publication_leaves_directory_empty(tmp_path, paths, monkeypatch):
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "nope")

    monkeypatch.setattr(os, "link", unsupported)
    _expect_error(tmp_path, paths, _VALID_DXF, "CONVERSION_PUBLISH_UNSUPPORTED")
    assert list(paths[1].iterdir()) == []


def test_unlink_failure_after_publication_still_succeeds(tmp_path, paths, monkeypatch):
    unlink = os.unlink
    attempts = []

    def fail_staged(path, *args, **kwargs):
        if Path(path).name.startswith(".fire_planner-"):
            attempts.append(path)
            raise OSError("unlink failed")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", fail_staged)
    result = _fake_converter(tmp_path).convert(*paths, timeout_s=10)
    assert attempts
    assert result.output_path.is_file()


def test_copy_error_is_path_free(tmp_path, paths, monkeypatch):
    def fail_copy(source, destination):
        raise OSError(str(destination))

    monkeypatch.setattr(shutil, "copyfile", fail_copy)
    failure = _expect_error(tmp_path, paths, _VALID_DXF, "CONVERSION_IO_FAILED")
    assert "/" not in failure.message


def test_invalid_source_and_output_dir(tmp_path):
    converter = OdaConverter(OdaConfig(Path(sys.executable), "v1"))
    with pytest.raises(CadFailure) as exc:
        converter.convert(tmp_path / "missing.dwg", tmp_path / "out", timeout_s=1)
    assert exc.value.code == "CONVERSION_SOURCE_INVALID"
    source = tmp_path / "x.dwg"
    source.write_bytes(b"AC1032")
    out = tmp_path / "out"
    out.write_text("not a directory")
    with pytest.raises(CadFailure) as exc:
        converter.convert(source, out, timeout_s=1)
    assert exc.value.code == "CONVERSION_OUTPUT_DIR_INVALID"


def test_dxf_source_rejected(tmp_path):
    source = tmp_path / "x.dxf"
    source.write_text("0\nSECTION\n")
    with pytest.raises(CadFailure) as exc:
        OdaConverter(OdaConfig(Path(sys.executable), "v1")).convert(source, tmp_path / "out", timeout_s=1)
    assert exc.value.code == "CONVERSION_SOURCE_NOT_DWG"
