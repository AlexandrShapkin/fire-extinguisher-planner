from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts import collect_licenses


def test_markers_exclude_uninstalled_extras(monkeypatch) -> None:
    dist = SimpleNamespace(
        requires=[
            "runtime-lib>=1",
            "dev-lib; extra == 'dev'",
            "win-lib; sys_platform == 'win32'",
        ]
    )
    monkeypatch.setattr(collect_licenses, "default_environment", lambda: {
        "python_version": "3.12",
        "sys_platform": "linux",
        "platform_machine": "x86_64",
        "platform_system": "Linux",
        "extra": "",
    })
    assert collect_licenses._requirement_names(dist) == ["runtime-lib"]


def test_missing_license_evidence_fails_closed(tmp_path, monkeypatch) -> None:
    dist = SimpleNamespace(
        metadata={"Name": "example"},
        files=(),
        requires=(),
        version="1.0",
    )
    monkeypatch.setattr(collect_licenses, "_runtime_roots", lambda: [])
    monkeypatch.setattr(collect_licenses, "_distribution", lambda name: dist)
    monkeypatch.setattr(
        collect_licenses,
        "_python_licence",
        lambda: tmp_path / "python-license.txt",
    )
    (tmp_path / "python-license.txt").write_text("CPython", encoding="utf-8")
    with pytest.raises(SystemExit, match="missing full licence"):
        collect_licenses.collect(tmp_path / "notices.md")


def test_runtime_roots_are_read_from_project_metadata(tmp_path, monkeypatch) -> None:
    project = tmp_path / "pyproject.toml"
    project.write_text(
        '[project]\ndependencies = ["fastapi==1", "uvicorn==2"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert collect_licenses._runtime_roots() == ["fastapi", "uvicorn"]


def test_windows_layout_uses_base_interpreter_license(tmp_path, monkeypatch) -> None:
    root = tmp_path / "python"
    stdlib = root / "Lib"
    root.mkdir()
    stdlib.mkdir()
    expected = root / "LICENSE.txt"
    expected.write_text("CPython Windows license", encoding="utf-8")
    monkeypatch.setattr(collect_licenses.sys, "base_prefix", str(root))
    monkeypatch.setattr(
        collect_licenses.sysconfig,
        "get_paths",
        lambda: {"stdlib": str(stdlib)},
    )
    assert collect_licenses._python_licence() == expected
