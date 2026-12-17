# Offline operations runbook

## Scoped correction (2026-12-03)

The demo correction is limited to `scripts/demo_pipeline.py`, this runbook,
the normative verification checklist, and its dedicated integration regression.
The demo runs under the interpreter that launched it (`sys.executable`); it
does not select or re-exec into a repository-local virtual environment. It
uses an explicit, unapproved `demo-test-profile` and reports three outcomes:
a feasible 8 m route, an infeasible placement, and a deliberately tampered
solution rejected by the independent verifier.

Run offline from an environment with project dependencies installed:

```text
python scripts/demo_pipeline.py
python -m pytest -q tests/integration/test_demo_pipeline.py
```

`python` means the active interpreter; use its equivalent invocation when it
is not on `PATH`. The demo writes only temporary files and does not modify the
source CAD file or track private artifacts.

## External conversion blocker

ODA AppImage endpoint probing currently returns **HTTP 403** on `HEAD`, and the
expected binary is absent locally. PDF/DWG conversion is therefore blocked.
This is an operational blocker, not evidence that conversion succeeded; the
offline DXF demo remains independently runnable.

## MVP v0.1.2 pre-review acceptance (2026-12-16)

Pre-review candidate state: version `0.1.2` (`packaging/windows/VERSION.txt`
matches `pyproject.toml`, app session version `gui-v0.1.2`). `reportlab==4.4.9`
is a runtime dependency so frozen PDF export and licence collection include
ReportLab and its Pillow dependency; fonts are not bundled and are resolved
from installed system TrueType fonts with fail-closed error codes when a
Cyrillic-capable font is absent. The Windows workflow triggers on
`task/mvp-v0.1.2`, validates the packaged version/archive name, and runs
frozen Chromium browser acceptance over all five export formats
(JSON/SVG/HTML/DOCX/PDF) plus the synthetic editor workflow. Local Linux
fixtures and a local Linux one-folder PyInstaller build are not Windows
runner or clean-VM evidence.

### Release notes / scope

- Precision source-native editor with explicit snapping, orthogonal drawing,
  vertex move/insert/delete, polygon obstacles, and affected-door/readiness/
  stale-export invalidation.
- Shared verified report model producing editable DOCX and print-ready PDF
  (A4 borders, title blocks, page fields, TOC, tables, embedded diagram)
  from the same verified result as HTML/SVG/JSON; sampled coverage only, no
  normative compliance or whole-area proof claim.
- Versioned portable Windows build metadata and license-evidence path include
  ReportLab/Pillow; runtime failures return fail-closed errors without
  emitting a report.
- No private corpus identifiers, screenshots, hashes, or source plans are
  committed; private acceptance artifacts stay under the ignored private data
  directory only.

### Offline gate commands

Run from the repository root with Python 3.12 and installed dependencies:

```text
python scripts/check_docs.py
python scripts/check_atomic_tasks.py
python3 scripts/release_security_check.py
node --check src/fire_planner/local/frontend/app.js
git diff --check
python -m pytest -q
```

The browser suite additionally needs local Playwright Chromium. Private PDF/DXF
browser acceptance is operator-supplied through
`FIRE_PLANNER_PRIVATE_PDF`/`FIRE_PLANNER_PRIVATE_PDF_SHA256` and
`FIRE_PLANNER_PRIVATE_DXF`/`FIRE_PLANNER_PRIVATE_DXF_SHA256` (with evidence
kept outside Git); missing or mismatched inputs skip/fail closed, never
fabricate acceptance. In this environment the two operator-supplied private
sources were verified against their recorded digests and prior evidence before
the browser run; no identifiers or images were published.

### Local observed evidence and remaining gates

- Full local suite: **585 passed, 1 third-party Starlette deprecation warning**
  (Python 3.12.14, ezdxf 1.4.4, ReportLab 4.4.9, Chromium 134 headless shell),
  including real private PDF/DXF browser acceptance and all five synthetic
  export downloads.
- Packaging/security focused checks: `scripts/collect_licenses.py` emitted
  complete third-party notices including ReportLab 4.4.9 and Pillow 13.0.0;
  focused packaging/licence/security/reporting tests passed; supplementary
  Semgrep/PyYAML changed-file gate passed locally.
- Reports: an actual verified synthetic report set was rendered to editable
  DOCX and 8-page A4 PDF outside Git; all 8 rendered PDF pages were visually
  inspected from PNG rasterization (Cyrillic readability, borders/title block,
  page numbering, TOC-to-heading page links, tables, diagram, and consistent
  numeric/evidence IDs). DOCX structure was parsed as OOXML/ZIP with embedded
  PNG and TOC fields, but was **not** opened in a real office application
  because no local office application is installed and system package
  installation is prohibited; office visual/pagination/print preview remains
  `NOT_RUN` with that exact external blocker.
- Independent review: `NOT_RUN` (Architect to dispatch Evaluator; stop before
  commit, push, main merge, or release).
- Windows runner/frozen artifact/PSScriptAnalyzer/clean VM: `NOT_RUN` until
  the candidate is pushed and the versioned workflow builds it.
- Private architectural plan benchmark and real DWG conversion remain
  `NOT_RUN`/`BLOCKED` at the ODA converter; no fabricated claims are made.
