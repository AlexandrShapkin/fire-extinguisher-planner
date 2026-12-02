"""Command-line composition root."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fire_planner",
        description="Research CAD diagnostics (not a fire-safety calculation).",
    )
    subparsers = parser.add_subparsers(dest="command")
    probe_parser = subparsers.add_parser("probe", help="Identify a source CAD file")
    probe_parser.add_argument("path", help="Local CAD file")
    pdf_parser = subparsers.add_parser("inspect-pdf", help="Inspect PDF page content")
    pdf_parser.add_argument("path", help="Local PDF file")
    inspect_parser = subparsers.add_parser("inspect", help="Inventory a CAD source")
    inspect_parser.add_argument("path", help="Local CAD file")
    inspect_parser.add_argument("--oda-executable", type=Path)
    inspect_parser.add_argument("--oda-version")
    inspect_parser.add_argument("--output-dir", type=Path)
    inspect_parser.add_argument("--timeout-s", type=float, default=120.0)
    args = parser.parse_args(argv)
    if args.command == "probe":
        from fire_planner.cli.probe_command import run_probe
        return run_probe(Path(args.path))
    if args.command == "inspect-pdf":
        from fire_planner.cli.pdf_command import run_inspect_pdf
        return run_inspect_pdf(Path(args.path))
    if args.command == "inspect":
        from fire_planner.cli.inspect_command import run_inspect
        return run_inspect(
            Path(args.path), oda_executable=args.oda_executable,
            oda_version=args.oda_version, output_dir=args.output_dir,
            timeout_s=args.timeout_s,
        )
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
