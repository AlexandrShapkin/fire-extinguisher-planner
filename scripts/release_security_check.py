"""Fail-closed security checks for the files changed in a release."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import shutil
import os
from html.parser import HTMLParser
from pathlib import Path

SUPPORTED = {".py", ".js", ".html", ".css", ".ps1", ".spec", ".toml", ".yml", ".yaml", ".json", ".md", ".txt", ".dxf"}
SUPPORTED_NAMES = {".gitignore"}
SECRET = re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]")
EXTERNAL = re.compile(r"(?i)^(?:https?:)?//|^javascript:")


def _nul(command: list[str], root: Path) -> list[str]:
    result = subprocess.run(command, cwd=root, check=True, capture_output=True)
    return [item.decode("utf-8", "surrogateescape") for item in result.stdout.split(b"\0") if item]


def inventory(root: Path) -> list[Path]:
    """Return changed paths, including staged and untracked paths, losslessly."""
    baseline = os.environ.get("SEMGREP_BASELINE_COMMIT", "HEAD")
    names: list[str] = []
    for command in (
        ["git", "diff", "--name-only", "-z", baseline, "--"],
        ["git", "diff", "--name-only", "-z", "--"],
        ["git", "diff", "--cached", "--name-only", "-z", "--"],
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
    ):
        names.extend(_nul(command, root))
    result: list[Path] = []
    for name in sorted(set(names)):
        path = root / name
        if path.is_symlink():
            raise RuntimeError(f"{name}: symlinks are not release inputs")
        if not path.exists():
            raise RuntimeError(f"{name}: deleted/unavailable changed file")
        result.append(path)
    return result


class _Markup(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_script = False
        self.has_csp = False
        self.errors: list[str] = []

    def handle_comment(self, data: str) -> None:
        # Comments are not policy or executable markup.
        return

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): (value or "") for key, value in attrs}
        if tag.lower() == "script":
            self.has_script = True
        if tag.lower() == "meta" and values.get("http-equiv", "").lower() == "content-security-policy":
            self.has_csp = bool(values.get("content", "").strip())
        for key, value in values.items():
            if key.lower().startswith("on"):
                self.errors.append("inline event handler")
            if key.lower() in {"src", "href"} and EXTERNAL.search(value):
                self.errors.append("external or javascript HTML resource")


def _check_html(text: str, rel: str) -> list[str]:
    parser = _Markup()
    parser.feed(text)
    errors = [f"{rel}: {error}" for error in parser.errors]
    if parser.has_script and not parser.has_csp:
        errors.append(f"{rel}: executable HTML requires a non-comment CSP")
    return errors


def _check_css(text: str, rel: str) -> list[str]:
    clean = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    resources = re.findall(r"(?is)(?:@import\s+)?url\(\s*['\"]?([^)'\"\s]+)", clean)
    imports = re.findall(r"(?is)@import\s+(?:url\(\s*)?['\"]?([^)'\"\s;]+)", clean)
    if any(EXTERNAL.search(value) for value in resources + imports):
        return [f"{rel}: external CSS import/resource"]
    return []


def check_files(files: list[Path], root: Path) -> list[str]:
    errors: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED and path.name not in SUPPORTED_NAMES:
            errors.append(f"{rel}: unsupported changed file type")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            errors.append(f"{rel}: unreadable input: {exc}")
            continue
        if SECRET.search(text):
            errors.append(f"{rel}: secret-like literal")
        if suffix in {".py", ".spec"}:
            try:
                ast.parse(text, filename=rel)
            except SyntaxError as exc:
                errors.append(f"{rel}: Python parse failure: {exc.msg}")
        elif suffix == ".html":
            errors.extend(_check_html(text, rel))
        elif suffix == ".css":
            errors.extend(_check_css(text, rel))
        elif suffix == ".json":
            try:
                json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}: JSON parse failure: {exc.msg}")
        elif suffix == ".toml":
            try:
                tomllib.loads(text)
            except tomllib.TOMLDecodeError as exc:
                    errors.append(f"{rel}: TOML parse failure: {exc}")
        elif suffix in {".yml", ".yaml"}:
            try:
                import yaml
                yaml.safe_load(text)
            except ImportError:
                errors.append(f"{rel}: YAML parser unavailable")
            except Exception as exc:
                errors.append(f"{rel}: YAML parse failure: {exc}")
    return errors


def _scan_json(command: list[str], expected: set[str], root: Path) -> None:
    try:
        # Git inventory already applied the release baseline. Scan whole targets,
        # not just changed lines (including the mapped spec outside the repo).
        env = os.environ.copy()
        env.pop("SEMGREP_BASELINE_COMMIT", None)
        completed = subprocess.run([*command, "--strict", "--json"], cwd=root, env=env, check=True, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise RuntimeError("semgrep is required for executable/secrets coverage") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"semgrep failed with exit code {exc.returncode}") from exc
    try:
        report = json.loads(completed.stdout)
        if report["errors"] != [] or report["results"] != []:
            raise RuntimeError("semgrep reported errors or findings")
        if not isinstance(report["paths"]["scanned"], list):
            raise ValueError("invalid scanned paths")
        scanned = {Path(item).as_posix() for item in report["paths"]["scanned"]}
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("semgrep returned invalid JSON coverage") from exc
    expected = {Path(item).as_posix() for item in expected}
    if scanned != expected:
        raise RuntimeError(f"semgrep coverage mismatch: expected {sorted(expected)}, got {sorted(scanned)}")
    print(f"Semgrep confirmed {len(scanned)} targets: {', '.join(sorted(scanned))}")

def run_semgrep(root: Path, files: list[Path]) -> None:
    release_roots = ("src/", "scripts/", "packaging/", ".github/workflows/", "pyproject.toml")
    applicable = [p for p in files if p.suffix.lower() in {".py", ".js", ".spec"} and any(p.relative_to(root).as_posix() == item or p.relative_to(root).as_posix().startswith(item.rstrip("/") + "/") for item in release_roots)]
    if not applicable: return
    configs = ["p/python", "p/javascript", "p/security-audit", "p/secrets"]
    normal = [p for p in applicable if p.suffix.lower() in {".py", ".js"}]
    if normal:
        names = [str(p.relative_to(root)) for p in normal]
        _scan_json(["semgrep", *(item for config in configs for item in ("--config", config)), "--error", "--no-git-ignore", *names], set(names), root)
    specs = [p for p in applicable if p.suffix.lower() == ".spec"]
    if specs:
        with tempfile.TemporaryDirectory(prefix="release-security-spec-") as temp:
            snapshot = Path(temp); mapped = []
            for source in specs:
                rel = source.relative_to(root).as_posix(); destination = snapshot / (rel + ".py")
                destination.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(source, destination); mapped.append(destination.relative_to(snapshot).as_posix())
            _scan_json(["semgrep", *(item for config in configs for item in ("--config", config)), "--error", "--no-git-ignore", *mapped], set(mapped), snapshot)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        files = inventory(root)
        errors = check_files(files, root)
        run_semgrep(root, files)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        errors = [str(exc)]
        files = []
    if errors:
        print("\n".join(f"FAIL: {error}" for error in errors), file=sys.stderr)
        return 1
    print(f"PASS: supplementary changed-file checks covered {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
