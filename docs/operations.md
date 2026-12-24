# Offline operations runbook

## Acceptance policy (permanent)

GUI and release acceptance is not valid from API-only checks, injected browser
state, direct API mutations, screenshots alone, or existence of functions. It
requires integrated regressions and actual browser pointer/keyboard E2E
(Playwright Chromium) covering import, clicks, drags, wheel zoom, keyboard
typing/Delete, downloads and rendered exports; assertions of persisted
source-native geometry, readiness, calculation and readable
HTML/SVG/JSON/DOCX/PDF with consistent numbers and identifiers; baseline
regression tests for every reported GUI defect before the fix where possible,
retaining negative/edge tests; and complete synthetic PDF and DXF workflows
(import, known-reference scale confirmation, zoom/pan/snap, room/door/
rectangle/polygon create/edit, object/vertex Delete, readiness/calculation,
open/verify exports, stale invalidation).

Distributable acceptance runs on the exact versioned Windows x64 ZIP and its
SHA-256 in a clean environment; local Linux builds or source-tree runs do not
substitute. Missing evidence (Windows runner/clean VM, visual DOCX opening in a
real office suite, authorized private-plan acceptance, independent review) is
recorded explicitly as `NOT_RUN`/`BLOCKED` with its external blocker and unblock
path. Scale, topology and traversability are never guessed or fabricated:
unconfirmed values block, and areas without verification samples block
explicitly. Domain experts are not first-line testers; deterministic automated
regressions and technical acceptance come first. CI-first workflow: committing
and pushing a candidate to its task branch before acceptance is explicitly
authorized so GitHub Actions can run full regression, docs/atomic, Windows
security/packaging and frozen-archive browser acceptance. That permission does
not authorize merging an unaccepted SHA to `main`, tagging, or publishing:
merge (prefer fast-forward so `main`/tag SHA equals the verified CI source),
tag and GitHub prerelease require all mandatory gates to pass for the exact
final SHA and the exact Windows ZIP/SHA-256, and the accepted ZIP is published
without rebuild/repack. Private plans may be used only as owner-authorized local
copies with verified SHA-256, with local evidence kept outside Git and CI;
never commit, upload, disclose contents/digests, or fetch from srv0/SSH/secrets
without approved access or a copy.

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

## MVP v0.1.3 stabilization and pre-review evidence (2026-12-23)

Candidate version `0.1.3` (`packaging/windows/VERSION.txt` matches
`pyproject.toml`; session version `gui-v0.1.3`). The versioned Windows workflow
now also triggers on `task/mvp-v0.1.3`, but no commit/push was performed here.

### Release notes / scope

- Fixed v0.1.2 GUI defects: measurement overlays hide while drawing without
  dropping selected-panel values; rectangle obstacles accept the diagonal
  without orthogonal clamping while polygon/wall/door ortho remains explicit;
  Delete removes an explicitly selected vertex first and otherwise the selected
  object, ignored in text/forms and active drawing; wheel zoom is anchored at
  the pointer and preserves drafts, snapping, pan, controls and `Вписать`.
- Readiness reports specific input/snap/topology/portal causes with corrective
  hints; unconfirmed passability returns `PORTAL_NOT_TRAVERSABLE` and a
  non-traversable portal without building/accepting a fabricated model; small
  regions without sampled evidence fail with `REGION_SAMPLING_MISSING` and an
  explicit scale/size hint rather than guessed scale or fake verification.
- Local font discovery additionally checks common Arch/Fedora-style Linux font
  directories (`/usr/share/fonts/TTF`, `dejavu`, `liberation`) while remaining
  fail-closed and Windows-first; no font binaries are bundled.
- Added baseline-reproduced regressions and complete synthetic PDF/DXF browser
  workflows using actual pointer/keyboard events, verification of persisted
  source-native geometry/calculation, readable HTML/SVG/JSON/DOCX/PDF exports
  with consistent values/IDs, and stale invalidation; existing negative tests
  retained. Russian quickstart updated for 0.1.3.

### Local observed evidence

- Baseline reproduction nuance: detached worktree at v0.1.2 `bd46e3c` failed
  all six new defect tests, but the failure evidence distinguishes true
  behavior defects A/C/D/E (measurement overlay count 5 vs 0, rectangle save
  timeout, Delete-key object response timeout, missing wheel transform) from
  B, where baseline returned a less specific cause (better diagnosis/actionable
  reason, not proof baseline fabricated a traversable portal or that the exact
  field-rejection failure has one confirmed cause), and F, where baseline
  already blocked the small area (diagnostic improvement only; no proven
  incorrect scale defect). Worktree removed after reproduction.
- Full local suite: **590 passed, 2 skipped, 1 third-party Starlette
  deprecation warning** in 222.05 s (Python 3.12.16, ezdxf 1.4.4, ReportLab
  4.4.9, Chromium 134); browser-only run: **14 passed, 2 skipped** in 130.33 s.
  The two skips are the operator-private PDF/DXF browser tests because no
  authorized private local files or env vars are present.
- Docs/atomic/security: `python3 scripts/check_docs.py` PASS; `python3
  scripts/check_atomic_tasks.py` PASS (100 atomic tasks); `node --check
  src/fire_planner/local/frontend/app.js`; `git diff --check`; system
  `python3 scripts/release_security_check.py` (Semgrep 1.185.0, PyYAML 6.0.5)
  PASS on changed files.
- Visual inspection: an actual verified synthetic report was rendered to an
  8-page A4 PDF and an editable DOCX; LibreOffice headless opened the DOCX and
  rendered it to 8 A4 pages. Pages 1, 2 and 8 of both PDF renderings were
  rasterized and visually inspected: Cyrillic readable, borders/title block,
  page fields (`Лист X из 8`), TOC entries, room/route tables, embedded diagram
  and consistent numeric/ID values. MS Word field update, GUI office pagination
  and print dialog were not tested (`NOT_RUN`).
- Independent Evaluator static code review: **PASS** recorded. Evaluator
  inspected source and tests statically; it did not inspect a literal git diff
  and did not independently rerun baseline reproductions or the local suite.
  Its attribution matches the nuance above: A/C/D/E are behavioral baseline
  reproductions, while B and F are improved diagnosis/cause isolation rather
  than proof of fabricated traversability or wrong scale.
- Authorized local private acceptance (continuation): existing operator-private
  browser tests ran locally with owner-provided PDF/DXF fixtures and their
  SHA-256 input contracts; **2 passed**. Evidence/screenshots were written only
  to a non-repo local directory; fixtures/evidence are not uploaded to CI and
  no private geometry, reports, contents or digests are disclosed.
- Frozen-runtime proof: `/api/session` reports `runtime: "frozen"` or
  `"source"`; the packaged Windows acceptance asserts `frozen`, the packaged
  session version, and launches the frozen executable with Python paths removed
  and working directory outside the source checkout so the GUI cannot silently
  fall back to source. The browser suite fails closed if RELEASE_MODE/
  REQUIRE_FROZEN is set without `FIRE_PLANNER_FROZEN_EXE`.

### Acceptance gates and observed CI-first evidence

- Candidate branch `task/mvp-v0.1.3` was committed/pushed for CI-first
  acceptance. Implementation commit `7d01f5b75084f25ada8fc59a418320fd8209f42c`
  passed all workflows:
  - Python tests run
    [51301702254](https://github.com/AlexandrShapkin/fire-extinguisher-planner/actions/runs/51301702254):
    success; `pytest -q` **590 passed, 3 skipped, 1 third-party warning in
    93.27 s**.
  - Documentation integrity run
    [51301702305](https://github.com/AlexandrShapkin/fire-extinguisher-planner/actions/runs/51301702305):
    success; `PASS` Markdown links/26 roadmap tasks and `PASS` 100 atomic task
    contracts.
  - Windows portable package run
    [51301702395](https://github.com/AlexandrShapkin/fire-extinguisher-planner/actions/runs/51301702395):
    success; supplementary-security PASS; native Windows build PASS with
    PSScriptAnalyzer 1.24.0 and versioned ZIP/SHA-256 upload; smoke PASS verifying
    the exact downloaded archive/checksum, frozen-runtime proof and browser
    acceptance against the extracted frozen archive (**15 passed, 2 deselected**
    in 78.39 s; private tests excluded). Uploaded public browser evidence
    artifact and `fire-planner-windows-x64-<run_id>` ZIP/sidecar artifacts were
    produced from that SHA; downloaded ZIP bytes matched its `.sha256` sidecar.
- Authorized private-plan browser acceptance was run locally with the
  owner-provided fixtures and SHA-256 contracts (**2 passed**); CI intentionally
  excludes private tests (`-k "not private"`), and evidence remains local/
  non-repo with no private contents/digests disclosed.
- A documentation-only evidence follow-up commit must pass the same required
  workflows on its final SHA before merge/publish. Integration into `main` uses
  fast-forward so `main`/tag SHA equals the verified CI source; tag and GitHub
  prerelease use the exact ZIP/SHA-256 artifact from the final successful
  Windows run after verifying downloadable bytes, without rebuild/repack.
  No atomic task is marked `DONE` absent completed dependencies.

The permanent acceptance policy above still applies: API-only GUI acceptance
and domain experts as first-line testers are not acceptable; missing evidence
must stay explicit.

## MVP v0.1.4 openings, adaptive sampling and readiness (2026-12-24)

Candidate version `0.1.4` (`packaging/windows/VERSION.txt` matches
`pyproject.toml`; session `gui-v0.1.4`); Windows workflow also triggers on
`task/mvp-v0.1.4`. Local focused evidence: baseline `beca318` failed 11/13 new
unit regressions and the real-Chromium separated-contour door regression (HTTP
422 due to farther vertex snap); after fixes focused unit modules passed (177),
new unit regressions passed (15), docs/atomic checks passed, and focused
Chromium scenarios passed for separated-contour internal/external openings,
small/narrow/concave/occupied adaptive sampling, calibration/readiness blockers
and readable exports. Full local regression is not claimed; CI will run full
regression/docs on the pushed candidate.

Mandatory private acceptance for this release is a COMPLETE local real-browser
workflow on an authorized private CAD plan, not the existing import-only tests.
The locally authorized plan was inspected only via its existing SHA-256 input
contract (`FIRE_PLANNER_PRIVATE_DXF`/`FIRE_PLANNER_PRIVATE_DXF_SHA256`); no
private contents, hashes, coordinates or screenshots are stored in Git/CI.
Complete workflow status is **BLOCKED**: the authorized plan provides no
verified scale reference (no dimension/title-block scale evidence) and no room
purpose/fire-class domain attributes, and no owner-supplied grounded workflow
inputs are available; guessing/fabricating them is prohibited. Minimum unblock:
provide owner-attested local scale reference endpoints/distance and room
category/purpose/fire-class (or a grounded owner workflow fixture) plus the
existing verified input digest contract, then run a complete real-browser
workflow with geometry edits, confirmations, readiness, calculation and
readable report exports locally outside Git/CI.

CI-first: candidate commits were pushed only to `task/mvp-v0.1.4`. Commit
`981c75e` passed Actions Python tests (run 51519918288: 609 passed, 3 skipped),
Documentation integrity (run 51519918085: PASS) and Windows portable package
(run 51519918064: supplementary security/PSScriptAnalyzer, exact artifact
verification and 19 passed, 2 deselected frozen-archive browser acceptance).
The downloaded `fire-planner-windows-x64-v0.1.4.zip` matched its `.sha256`
sidecar `9a3d819392cd12bd6dfce9fab2007bf54317d505b0340ab392d8f5ffc8a94748`.
A documentation-only evidence follow-up must pass the same required workflows
on its final SHA. Merge to `main`, tag and prerelease remain gated until all
mandatory gates (including complete private workflow and independent Evaluator
review) pass; publish the exact accepted ZIP without rebuild/repack.
