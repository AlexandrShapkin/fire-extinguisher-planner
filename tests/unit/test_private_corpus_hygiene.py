from pathlib import Path
import shutil
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_private_corpus_gitignore_rules() -> None:
    content = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/data/private/" in content
    assert any(line == "*.egg-info/" for line in content)


def test_private_corpus_is_ignored_but_source_is_not() -> None:
    if shutil.which("git") is None:
        pytest.skip("git is unavailable")
    private = subprocess.run(
        ["git", "check-ignore", "-q", "data/private/inputs/dwg/example.dwg"],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    source = subprocess.run(
        ["git", "check-ignore", "-q", "src/fire_planner/__init__.py"],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    assert private.returncode == 0
    assert source.returncode != 0


def test_manifest_path_is_private() -> None:
    if shutil.which("git") is None:
        pytest.skip("git is unavailable")
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "data/private/manifest.json"],
        cwd=REPO_ROOT,
    )
    tracked = subprocess.run(
        ["git", "ls-files", "data/private"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert ignored.returncode == 0
    assert tracked.stdout == ""
