"""Command-line composition root."""
from __future__ import annotations

import argparse
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fire_planner",
        description="Research CAD diagnostics (not a fire-safety calculation).",
    )
    subparsers = parser.add_subparsers(dest="command")
    probe_parser = subparsers.add_parser("probe", help="Identify a source CAD file")
    probe_parser.add_argument("path", help="Local CAD file")
    args = parser.parse_args(argv)
    if args.command == "probe":
        from pathlib import Path
        from fire_planner.cli.probe_command import run_probe
        return run_probe(Path(args.path))
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
