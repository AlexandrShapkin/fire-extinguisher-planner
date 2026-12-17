"""Strict, deterministic JSON persistence for geometry review."""
from __future__ import annotations
import json
from pathlib import Path
from .review import GeometryReview, ReviewDecision, ReviewAction, ReviewedGeometry
from fire_planner.cad.diagnostics import CadFailure

def _invalid(message: str):
    raise CadFailure("REVIEW_INVALID", message)

def load_review(path) -> GeometryReview:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != "geometry-review-v1":
            _invalid("invalid schema")
        decisions = []
        seen = set()
        for item in data["decisions"]:
            if item["candidate_id"] in seen: _invalid("duplicate candidate id")
            seen.add(item["candidate_id"])
            decisions.append(ReviewDecision(item["kind"], item["candidate_id"], ReviewAction(item["action"]),
                                            item.get("payload"), item.get("note", ""), item.get("reviewer", ""), item.get("decided_at", "")))
        return GeometryReview(data["schema"], data["source_sha256"], data["base_revision"], tuple(decisions))
    except CadFailure:
        raise
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        _invalid(str(exc))

def dump_review(review: GeometryReview, path) -> None:
    data = {"schema": review.schema, "source_sha256": review.source_sha256, "base_revision": review.base_revision,
            "decisions": [{"kind": d.kind, "candidate_id": d.candidate_id, "action": d.action.value, "payload": d.payload,
                           "note": d.note, "reviewer": d.reviewer, "decided_at": d.decided_at} for d in review.decisions]}
    try:
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        _invalid(str(exc))

def reviewed_to_dict(reviewed: ReviewedGeometry):
    return {"rooms": [x.to_dict() for x in reviewed.rooms], "walls": [x.to_dict() for x in reviewed.walls],
            "doors": [x.to_dict() for x in reviewed.doors], "obstacles": [x.to_dict() if hasattr(x, "to_dict") else list(x) for x in reviewed.obstacles],
            "unresolved_loops": [[list(p) for p in l] for l in reviewed.unresolved_loops],
            "rejected_ids": list(reviewed.rejected_ids), "revision": reviewed.revision,
            "source_sha256": reviewed.source_sha256,
            "diagnostics": [{"code": d.code, "message": d.message, "severity": d.severity.value} for d in reviewed.diagnostics]}
