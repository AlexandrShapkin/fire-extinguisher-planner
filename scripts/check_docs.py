#!/usr/bin/env python3
"""Doc checks: local Markdown links, task IDs, dependency DAG, and page integrity."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
ERRORS: list[str] = []
IGNORE = ("https://", "http://", "mailto:", "data:", "#")
LINKS = re.compile(r'(?<!!)\[[^\]]+\]\(([^)]+)\)')

for document in ROOT.rglob("*.md"):
    if any(x in document.parts for x in (".venv", ".git", "node_modules")):
        continue
    try:
        value = document.read_text(encoding="utf-8")
    except UnicodeError:
        ERRORS.append(f"{document}: cannot read UTF-8")
        continue
    for url in LINKS.findall(value):
        url = url.strip().split(" ", 1)[0].strip("<>")
        if url.startswith(IGNORE):
            continue
        filepath = unquote(url.split("#", 1)[0].split("?", 1)[0])
        if not filepath:
            continue
        resolved = (document.parent / filepath).resolve()
        if not resolved.is_relative_to(ROOT):
            ERRORS.append(f"{document.relative_to(ROOT)} links outside repository: {filepath}")
        elif not resolved.exists():
            ERRORS.append(f"{document.relative_to(ROOT)} references missing path: {filepath}")

registry = ROOT / "docs/roadmap/tasks.json"
try:
    payload = json.loads(registry.read_text(encoding="utf-8"))
    rows = payload["tasks"]
    assert isinstance(rows, list) and len(rows) >= 1
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        ERRORS.append("Duplicate task ID")
    mapping = {r["id"]: r for r in rows}
    valid_status = {"PLANNED", "READY", "IN_PROGRESS", "DONE", "BLOCKED"}
    for item in rows:
        if item.get("status") not in valid_status:
            ERRORS.append(f"Invalid status in {item['id']}")
        if not item.get("architecture") or not (ROOT / item["architecture"]).exists():
            ERRORS.append(f"Missing architecture link in {item['id']}")
        for dep in item.get("depends_on", []):
            if dep not in mapping:
                ERRORS.append(f"Unknown dependency {dep} for {item['id']}")
    done: set[str] = set()
    visiting: set[str] = set()
    def visit(node: str) -> None:
        if node in done:
            return
        if node in visiting:
            ERRORS.append(f"Circular dependency at {node}")
            return
        visiting.add(node)
        for prev in mapping[node].get("depends_on", []):
            if prev in mapping:
                visit(prev)
        visiting.remove(node)
        done.add(node)
    for key in mapping:
        visit(key)
except (OSError, ValueError, TypeError, KeyError, AssertionError) as exc:
    ERRORS.append(f"Bad tasks registry: {exc}")

if ERRORS:
    for e in ERRORS:
        print("ERROR:", e)
    sys.exit(1)
print(f"PASS: Markdown references and {len(rows)} roadmap tasks validated")
