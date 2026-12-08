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
    geometry_parser = subparsers.add_parser("geometry", help="Build proposed source-unit geometry")
    geometry_parser.add_argument("path")
    geometry_parser.add_argument("--layout")
    geometry_parser.add_argument("--page", type=int)
    geometry_parser.add_argument("--region", type=lambda s: tuple(float(v) for v in s.split(",")))
    geometry_parser.add_argument("--output-dir", type=Path)
    geometry_parser.add_argument("--svg", type=Path)
    geometry_parser.add_argument("--min-length", type=float, default=0.0)
    geometry_parser.add_argument("--max-gap", type=float, default=0.0)
    geometry_parser.add_argument("--angle-tolerance", type=float, default=2.0)
    geometry_parser.add_argument("--min-door-width", type=float, default=0.6)
    geometry_parser.add_argument("--max-door-width", type=float, default=1.5)
    geometry_parser.add_argument("--snap-tolerance", type=float, default=0.0)
    geometry_parser.add_argument("--max-primitives", type=int, default=500)
    geometry_parser.add_argument("--semantic-filter", action="store_true")
    geometry_parser.add_argument("--min-symbol-size", type=float)
    geometry_parser.add_argument("--symbol-fraction", type=float, default=0.01)
    model_parser = subparsers.add_parser("model", help="Build a reviewed metric model")
    model_parser.add_argument("path")
    model_parser.add_argument("--review", type=Path)
    model_parser.add_argument("--metres-per-unit", type=float)
    model_parser.add_argument("--attributes-json", type=Path)
    model_parser.add_argument("--floor-id", default="F1")
    model_parser.add_argument("--route-from")
    model_parser.add_argument("--route-to")
    model_parser.add_argument("--svg", type=Path)
    model_parser.add_argument("--layout")
    model_parser.add_argument("--page", type=int)
    model_parser.add_argument("--min-door-width", type=float, default=600.0)
    model_parser.add_argument("--max-door-width", type=float, default=1500.0)
    model_parser.add_argument("--snap-tolerance", type=float, default=0.0)
    model_parser.add_argument("--max-primitives", type=int, default=200)
    model_parser.add_argument("--trace", type=Path)
    model_parser.add_argument("--trace-review", type=Path)
    place_parser = subparsers.add_parser("place", help="Build placement report")
    place_parser.add_argument("path")
    place_parser.add_argument("--review", type=Path)
    place_parser.add_argument("--metres-per-unit", type=float)
    place_parser.add_argument("--attributes-json", type=Path)
    place_parser.add_argument("--profile-json", type=Path)
    place_parser.add_argument("--spacing-m", type=float, default=2.0)
    place_parser.add_argument("--max-distance-m", type=float, default=30.0)
    place_parser.add_argument("--min-per-floor", type=int)
    place_parser.add_argument("--svg", type=Path)
    place_parser.add_argument("--trace", type=Path)
    place_parser.add_argument("--trace-review", type=Path)
    place_parser.add_argument("--page", type=int)
    place_parser.add_argument("--layout")
    rules_parser = subparsers.add_parser("rules", help="Validate and evaluate rule bundles")
    rules_parser.add_argument("rules_args", nargs=argparse.REMAINDER)
    trace_parser = subparsers.add_parser("manual-trace", help="Validate an experimental reviewed manual trace")
    trace_parser.add_argument("path", type=Path)
    trace_parser.add_argument("--approval", required=True, type=Path)
    trace_parser.add_argument("--source", type=Path)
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
    if args.command == "geometry":
        from fire_planner.cli.geometry_command import run_geometry
        return run_geometry(Path(args.path), layout=args.layout, page=args.page,
                            region=args.region, output_dir=args.output_dir, svg=args.svg,
                            min_length=args.min_length, max_gap=args.max_gap,
                            angle_tolerance=args.angle_tolerance,
                            min_door_width=args.min_door_width, max_door_width=args.max_door_width,
                             snap_tolerance=args.snap_tolerance, max_primitives=args.max_primitives,
                             semantic_filter=args.semantic_filter, min_symbol_size=args.min_symbol_size,
                             symbol_fraction=args.symbol_fraction)
    if args.command == "model":
        from fire_planner.cli.model_command import run_model
        parse_point = lambda value: None if value is None else tuple(float(x) for x in value.split(","))
        return run_model(Path(args.path), review=args.review, metres_per_unit=args.metres_per_unit,
                         floor_id=args.floor_id, route_from=parse_point(args.route_from),
                         route_to=parse_point(args.route_to), svg=args.svg, layout=args.layout,
                         page=args.page, min_door_width=args.min_door_width,
                         max_door_width=args.max_door_width, snap_tolerance=args.snap_tolerance,
                         max_primitives=args.max_primitives, attributes_json=args.attributes_json,
                         trace=args.trace, trace_review=args.trace_review)
    if args.command == "place":
        from fire_planner.cli.place_command import run_place
        return run_place(Path(args.path), review=args.review, metres_per_unit=args.metres_per_unit,
                         profile_json=args.profile_json, spacing_m=args.spacing_m,
                         max_distance_m=args.max_distance_m, min_per_floor=args.min_per_floor,
                         svg=args.svg, attributes_json=args.attributes_json,
                         trace=args.trace, trace_review=args.trace_review,
                         page=args.page, layout=args.layout)
    if args.command == "rules":
        from fire_planner.cli.rules_command import run_rules
        return run_rules(args.rules_args)
    if args.command == "manual-trace":
        from fire_planner.cli.manual_trace_command import run_manual_trace
        return run_manual_trace(args.path, args.approval, args.source)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
