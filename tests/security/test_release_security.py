import os
import subprocess
from pathlib import Path

from scripts.release_security_check import _scan_json, check_files, inventory


def test_release_inventory_rejects_unknown_file_type(tmp_path: Path) -> None:
    unknown = tmp_path / "asset.bin"
    unknown.write_bytes(b"not scanned")
    assert "unsupported changed file type" in check_files([unknown], tmp_path)[0]


def test_release_inventory_rejects_unknown_extensionless_file(tmp_path: Path) -> None:
    unknown = tmp_path / "asset"
    unknown.write_bytes(b"not scanned")
    assert "unsupported changed file type" in check_files([unknown], tmp_path)[0]


def test_spec_is_parsed_as_python(tmp_path: Path) -> None:
    spec = tmp_path / "app.spec"
    spec.write_text("a = [", encoding="utf-8")
    assert "Python parse failure" in check_files([spec], tmp_path)[0]


def test_markup_and_css_external_resources_are_rejected(tmp_path: Path) -> None:
    html = tmp_path / "index.html"
    html.write_text('<script src="https://cdn.invalid/a.js"></script>', encoding="utf-8")
    css = tmp_path / "style.css"
    css.write_text("body { background: url(https://cdn.invalid/a.png) }", encoding="utf-8")
    errors = check_files([html, css], tmp_path)
    assert any("external or javascript HTML resource" in error for error in errors)
    assert any("external CSS import/resource" in error for error in errors)


def test_commented_csp_and_protocol_relative_resources_are_not_policy(tmp_path: Path) -> None:
    html = tmp_path / "index.html"
    html.write_text("<!-- content-security-policy --><script src='//cdn.invalid/a.js'></script>", encoding="utf-8")
    errors = check_files([html], tmp_path)
    assert any("non-comment CSP" in error for error in errors)
    assert any("external or javascript HTML resource" in error for error in errors)


def test_json_and_toml_manifests_are_parsed(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text("name = [", encoding="utf-8")
    errors = check_files([manifest, config], tmp_path)
    assert any("JSON parse failure" in error for error in errors)
    assert any("TOML parse failure" in error for error in errors)


def test_inventory_includes_staged_unstaged_and_untracked_files(tmp_path: Path, monkeypatch) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "security-test"], cwd=tmp_path, check=True)
    for name in ("staged.py", "unstaged.py"):
        (tmp_path / name).write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "staged.py", "unstaged.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "staged.py").write_text("value = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "staged.py"], cwd=tmp_path, check=True)
    (tmp_path / "unstaged.py").write_text("value = 3\n", encoding="utf-8")
    (tmp_path / "untracked.py").write_text("value = 4\n", encoding="utf-8")
    baseline = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    monkeypatch.setenv("SEMGREP_BASELINE_COMMIT", baseline)

    assert {path.name for path in inventory(tmp_path)} == {
        "staged.py", "unstaged.py", "untracked.py"
    }


def test_semgrep_json_coverage_rejects_skipped_target(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "target.py"
    target.write_text("value = 1\n", encoding="utf-8")

    class Completed:
        stdout = '{"errors":[],"results":[],"paths": {"scanned": []}}'

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: Completed())
    try:
        _scan_json(["semgrep", str(target)], {str(target)}, tmp_path)
    except RuntimeError as exc:
        assert "coverage mismatch" in str(exc)
    else:
        raise AssertionError("skipped target was accepted as scanned")


def test_semgrep_rejects_partial_parse_even_if_target_listed(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace

    for output in ('not JSON', '{"results":[],"errors":[{"type":"PartialParsing"}],"paths":{"scanned":["a.py"]}}'):
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=output))
        with pytest.raises(RuntimeError):
            _scan_json(["semgrep", "a.py"], {"a.py"}, tmp_path)
