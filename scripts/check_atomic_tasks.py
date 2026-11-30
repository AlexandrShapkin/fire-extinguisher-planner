#!/usr/bin/env python3
"""Validate atomic task contracts and show runnable work, without dependencies."""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
data = json.loads((ROOT / "docs/roadmap/atomic/index.json").read_text(encoding="utf-8"))
macro = json.loads((ROOT / "docs/roadmap/tasks.json").read_text(encoding="utf-8"))
parents = {r["id"] for r in macro["tasks"]}
rows = data["tasks"]
by_id = {r["id"]: r for r in rows}
errors = []
if len(by_id) != len(rows):
    errors.append("duplicate atomic task ID")
for row in rows:
    ident = row["id"]
    for field in ("title", "interface", "behavior", "acceptance", "non_goals", "allowed_paths"):
        if not row.get(field):
            errors.append(f"{ident}: missing {field}")
    if row["parent"] not in parents or not ident.startswith(row["parent"] + "-"):
        errors.append(f"{ident}: invalid parent")
    if row["status"] not in {"PLANNED","READY","IN_PROGRESS","DONE","BLOCKED"}:
        errors.append(f"{ident}: invalid status")
    for path in row["allowed_paths"]:
        p = Path(path)
        if p.is_absolute() or ".." in p.parts:
            errors.append(f"{ident}: invalid owned path {path}")
    for dep in row["depends_on"]:
        if dep not in by_id:
            errors.append(f"{ident}: unknown dependency {dep}")
    if row["status"] == "DONE" and (not row.get("evidence") or any(by_id.get(d, {}).get("status") != "DONE" for d in row["depends_on"])):
        errors.append(f"{ident}: DONE needs evidence and completed dependencies")
    if row["status"] == "READY" and any(by_id.get(d, {}).get("status") != "DONE" for d in row["depends_on"]):
        errors.append(f"{ident}: READY dependency not DONE")
    if row["status"] == "BLOCKED" and not row.get("blocker"):
        errors.append(f"{ident}: BLOCKED needs a concrete blocker")
visiting, visited = set(), set()
def visit(ident):
    if ident in visiting:
        errors.append(f"cycle at {ident}")
        return
    if ident in visited:
        return
    visiting.add(ident)
    for dep in by_id[ident]["depends_on"]:
        if dep in by_id:
            visit(dep)
    visiting.remove(ident)
    visited.add(ident)
for ident in by_id:
    visit(ident)
if errors:
    print("\n".join(errors), file=sys.stderr)
    raise SystemExit(1)
ready = [r["id"] for r in rows if r["status"] in {"PLANNED","READY"} and all(by_id[d]["status"] == "DONE" for d in r["depends_on"])]
print(f"PASS: {len(rows)} atomic task contracts, acyclic dependencies")
print("Runnable:", ", ".join(ready) or "none")
