"""Generate a complete, fail-closed notice bundle for the frozen build."""
from __future__ import annotations

import argparse
import importlib.metadata as metadata
from pathlib import Path
import sys
import sysconfig
import tomllib

from packaging.markers import default_environment
from packaging.requirements import Requirement


BUILD_PACKAGES = ("pyinstaller",)
LICENCE_NAMES = ("license", "licence", "copying", "notice", "copyright")


def _distribution(name: str) -> metadata.Distribution:
    try:
        return metadata.distribution(name)
    except metadata.PackageNotFoundError as exc:
        raise SystemExit(f"missing distribution evidence: {name}") from exc


def _licence_files(dist: metadata.Distribution) -> list[Path]:
    candidates: list[Path] = []
    for item in dist.files or ():
        path = Path(dist.locate_file(item))
        lower_parts = [part.lower() for part in path.parts]
        if path.suffix.lower() in {".pyc", ".pyo"} or "__pycache__" in lower_parts:
            continue
        if path.is_file() and (
            any(token in path.name.lower() for token in LICENCE_NAMES)
            or any(part in {"license", "licenses", "licence", "licences"} for part in lower_parts)
        ):
            candidates.append(path)
    return sorted(set(candidates))


def _runtime_roots() -> list[str]:
    with Path("pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)["project"]
    roots = [Requirement(item).name for item in project.get("dependencies", ())]
    return roots


def _requirement_names(dist: metadata.Distribution) -> list[str]:
    environment = default_environment()
    environment["extra"] = ""
    names: list[str] = []
    for raw in dist.requires or ():
        requirement = Requirement(raw)
        if requirement.marker is None or requirement.marker.evaluate(environment):
            names.append(requirement.name)
    return names


def _python_licence() -> Path:
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    candidates = [
        Path(sys.base_prefix) / "LICENSE.txt",
        Path(sys.base_prefix) / "license.txt",
        stdlib / "LICENSE.txt",
        stdlib / "license.txt",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit("missing CPython LICENSE.txt evidence")


def _read_licence(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8").rstrip()
    except UnicodeDecodeError:
        return raw.decode("latin-1").rstrip()


def collect(output: Path) -> None:
    names = _runtime_roots() + list(BUILD_PACKAGES)
    seen: set[str] = set()
    distributions: list[metadata.Distribution] = []
    while names:
        name = names.pop(0)
        key = name.lower().replace("-", "_")
        if key in seen:
            continue
        seen.add(key)
        dist = _distribution(name)
        distributions.append(dist)
        names.extend(_requirement_names(dist))

    evidence = [(f"CPython {sys.version.split()[0]}", _python_licence())]
    missing: list[str] = []
    for dist in distributions:
        files = _licence_files(dist)
        if not files:
            missing.append(f"{dist.metadata['Name']} {dist.version}")
        evidence.extend(
            (f"{dist.metadata['Name']} {dist.version}", path) for path in files
        )
    if missing:
        raise SystemExit(
            "missing full licence text for installed components: "
            + ", ".join(sorted(missing))
        )

    sections = [
        "# Third-party notices (generated at build time)",
        "",
        "Generated from the exact installed Windows environment. The project "
        "has no selected licence; this file grants no redistribution rights.",
        "",
    ]
    for title, path in evidence:
        sections.extend(
            [
                f"## {title}",
                "",
                f"Evidence file: `{path.name}`",
                "",
                _read_licence(path),
                "",
            ]
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(sections) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    collect(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
