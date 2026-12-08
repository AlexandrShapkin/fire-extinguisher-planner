"""Experimental manual trace validation command; never a normative result."""
from __future__ import annotations
import json
import sys
from pathlib import Path
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.manual_trace import apply_manual_trace
from fire_planner.model.building import build_building_model
from fire_planner.model.validation import validate_model

def run_manual_trace(path: Path, approval: Path, source: Path | None = None) -> int:
    try:
        if source is None:
            raise CadFailure("MANUAL_SOURCE_REQUIRED", "source is required for geometry readiness")
        reviewed, scale, metadata = apply_manual_trace(path, approval, source_path=source)
        model = build_building_model(
            reviewed, scale=scale, source_sha256=metadata["source"]["sha256"], attributes={})
        validation = validate_model(model)
        print(json.dumps({"command": "manual-trace", "status": "experimental_reviewed",
                          "normative_compliance": False, "source": metadata["source"],
                          "trace_sha256": metadata["trace_sha256"],
                          "approval": {k: metadata["approval"].get(k) for k in ("reviewer", "date", "scope_attestation")},
                          "scale": {"state": scale.state.value, "metres_per_unit": scale.metres_per_unit,
                                    "evidence": [e.source_ref for e in scale.evidence]},
                          "candidate_ids": [list(group) for group in reviewed.candidate_ids],
                          "unresolved_loops": len(reviewed.unresolved_loops),
                          "readiness": {"geometry": validation.geometry_ready, "routing": validation.routing_ready,
                                        "normative": False},
                          "issues": [{"code": i.code, "message": i.message,
                                      "related_object_ids": list(i.related_object_ids)}
                                     for i in validation.issues]},
                         sort_keys=True, ensure_ascii=False))
        return 0 if validation.geometry_ready and validation.routing_ready else 2
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
