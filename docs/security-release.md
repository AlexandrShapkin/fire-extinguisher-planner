# Release security checks

## Acceptance and evidence policy for release gates

Release acceptance must use integrated deterministic regressions and the actual
browser pointer/keyboard E2E suite, including baseline reproductions of
reported GUI defects, complete synthetic PDF/DXF workflows, persisted geometry
and calculation checks, readable HTML/SVG/JSON/DOCX/PDF consistency, and stale
invalidation. API-only GUI checks, injected browser state, screenshots alone,
or domain experts as first-line testers do not count. Distributable acceptance
must run on the exact versioned Windows x64 ZIP and SHA-256 in a clean
environment; local Linux or source-tree runs are not substituted. Missing
evidence (Windows runner, clean VM, office-suite DOCX visual opening,
authorized private plans, independent review) is explicitly `NOT_RUN` or
`BLOCKED` with its external blocker and unblock path. Private plans may be used
only as owner-authorized local copies with verified hashes, never committed or
disclosed and never fetched from srv0/SSH/secrets without approved access/copy.

`python scripts/release_security_check.py` is an authorized supplementary
gate, not the global security gate. It examines the changed-file set relative
to `HEAD`, including staged and untracked files via NUL-delimited Git output.
It fails closed on unsupported types, deleted/unavailable files, symlinks,
parser failures, secret-like literals, and scanner failure. Changed tests and
documentation are inventoried as well as release inputs.

Python and JavaScript, including `.spec` through an explicit Python language
mapping, are scanned with Semgrep (`p/python`, `p/javascript`,
`p/security-audit`, and `p/secrets`). HTML is parsed (comments cannot satisfy
policy), requiring CSP for scripts and rejecting external/protocol-relative
resources, `javascript:` URLs, and inline event handlers. CSS comments are
removed before rejecting external `@import`/`url()` resources. TOML, JSON, and
YAML manifests are parsed. PowerShell is checked by the Windows release
workflow with native PSScriptAnalyzer; Windows evidence is required for a
release and is not inferred from Linux.

Local evidence is limited to checks that ran locally. If a Windows-only check
cannot run locally, it remains `NOT_RUN` until CI succeeds. The original
global fail-closed gate remains authoritative; this script does not claim
global coverage or weaken it.

CI runs this supplementary gate in a separate Ubuntu job with full Git history,
Semgrep `1.185.0`, PyYAML `6.0.3`, and an explicit
`SEMGREP_BASELINE_COMMIT`; the Windows build requires that job and separately
runs PSScriptAnalyzer `1.24.0` over the enumerated `.ps1` assets. Diagnostics
are printed before either native PowerShell findings or scanner failures fail
the job.

Commands:

```text
python scripts/release_security_check.py
/tmp/opencode/gui-venv/bin/python -m pytest -q tests/security/test_release_security.py
```

The gate requires a YAML parser (the Windows workflow installs the pinned
PyYAML release). A local environment without that parser is an explicit
`NOT_RUN`/failure, not a pass; the observed local supplementary pass used
`/usr/bin/python3` with PyYAML and Semgrep.

## MVP v0.1.2 release-gate notes (2026-12-16)

- Runtime dependency metadata promotes pinned `reportlab==4.4.9`; the licence
  collector therefore traverses and fails closed on missing ReportLab/Pillow
  licence texts in the exact build environment. No font binaries or private
  drawings are added to the repository or frozen bundle.
- The versioned Windows workflow now builds only from the declared
  `0.1.2` metadata, validates `packaging/windows/VERSION.txt` against
  `pyproject.toml` in the build script, verifies the packaged version and
  archive name in the smoke script, and runs frozen Chromium acceptance for
  JSON/SVG/HTML/DOCX/PDF plus the editor workflow. PSScriptAnalyzer and the
  clean-VM/frozen artifact run remain `NOT_RUN` until the Windows runner
  builds the pushed candidate; Linux frozen-build results are not substituted
  for Windows evidence.
- Local changed-file supplementary checks (`python3
  scripts/release_security_check.py` with Semgrep 1.185.0 and PyYAML 6.0.3)
  passed on the pre-review worktree, and `node --check` passed for the local
  frontend script. Independent review and the global release gate remain
  pending; no commit, push, or release is performed by this evidence step.

## MVP v0.1.3 release-gate notes (2026-12-23)

- Candidate metadata is `0.1.3` (`pyproject.toml`,
  `packaging/windows/VERSION.txt`, session `gui-v0.1.3`); the versioned
  workflow triggers on `task/mvp-v0.1.3` and uploads the versioned ZIP/SHA-256.
  CI-first workflow: committing/pushing the candidate to its task branch before
  acceptance is explicitly authorized so Actions run full regression,
  docs/atomic, Windows packaging/security and frozen-archive browser acceptance
  on that exact artifact. Merge to `main`, tagging and prerelease remain gated
  on all mandatory gates passing for the exact final SHA/artifact; publish the
  exact accepted ZIP without rebuild/repack after verifying downloaded bytes.
- Local supplementary security check (`python3
  scripts/release_security_check.py` with Semgrep 1.185.0 and PyYAML 6.0.5)
  passed on the changed-file set; `node --check`, docs/atomic checks and `git
  diff --check` passed locally.
- Real pointer/keyboard browser regressions cover the v0.1.2 defect baseline
  reproductions, synthetic PDF and DXF full workflows, readable exports and
  stale invalidation. Earlier full local regression run skipped the two
  operator-private tests because their env inputs were absent; the continuation
  ran the existing private acceptance locally with owner-provided fixtures and
  SHA-256 input contracts (**2 passed**), keeping evidence outside Git/CI and
  disclosing no private geometry, reports, contents or digests. Attribution is
  explicit: A/C/D/E are true behavioral baseline reproductions; B improves
  readiness cause/diagnosis without proving baseline fabricated traversability
  or a single field-rejection cause; F improves the small-area diagnostic
  reason (baseline already blocked; no proven wrong-scale defect).
- Frozen-runtime proof: `/api/session` exposes `runtime: frozen|source`; Windows
  smoke asserts the packaged frozen runtime/version and the release browser
  suite fails closed when RELEASE_MODE/REQUIRE_FROZEN lacks
  `FIRE_PLANNER_FROZEN_EXE`, with the frozen child launched from its extracted
  directory and Python paths removed.
- Independent Evaluator static code review: **PASS** recorded (source/tests
  static inspection only; no literal git diff inspection and no independent
  baseline/suite rerun).
- CI-first candidate branch push to `task/mvp-v0.1.3` was performed for
  acceptance. Implementation commit `7d01f5b` passed Python tests (590 passed,
  3 skipped in 93.27 s), Documentation integrity (docs/atomic PASS) and the
  Windows portable package workflow (supplementary-security, PSScriptAnalyzer
  build, exact artifact SHA verification, frozen-runtime proof and **15 passed,
  2 deselected** browser acceptance on the exact extracted ZIP).
- Exact Windows artifact/PSScriptAnalyzer/frozen-browser acceptance is observed
  in Actions for the implementation commit; a documentation-only evidence
  follow-up commit must pass the same required workflows on its final SHA before
  merge/publish. Merge to `main` (prefer fast-forward), tag and prerelease use
  the exact accepted commit and exact ZIP/SHA-256 from the final successful run
  with verified downloadable bytes, without rebuild/repack. MS Word/print
  preview remains `NOT_RUN`; Linux or source-tree evidence is not substituted.
  No atomic task is marked `DONE` absent completed dependencies; no private
  identifiers, hashes, screenshots or plans were committed or disclosed.

## MVP v0.1.4 release-gate notes (2026-12-24)

- Candidate metadata is `0.1.4` (`pyproject.toml`,
  `packaging/windows/VERSION.txt`, session `gui-v0.1.4`); the versioned
  Windows workflow triggers on `task/mvp-v0.1.4` and uploads the versioned
  ZIP/SHA-256. CI-first push to that task branch is authorized for full
  regression/docs/Windows exact-artifact acceptance on the candidate SHA.
- Focused local checks passed (177 focused unit tests, 15 new v0.1.4
  regressions, docs/atomic checks, `node --check` on frontend JS; focused
  Chromium synthetic workflows passed). No private data, hashes, coordinates or
  evidence are committed or uploaded.
- Mandatory complete local real-browser acceptance on the authorized private
  plan is **BLOCKED**: no verified scale reference or room purpose/fire-class
  attributes are available from the plan, and fabricating/guessing domain inputs
  is forbidden. Existing import-only private tests are not substituted. Minimum
  unblock is owner-supplied grounded scale/domain workflow inputs plus the
  existing SHA-256 digest contract, executed locally with evidence outside repo.
- CI-first candidate push to `task/mvp-v0.1.4` commit `981c75e` passed:
  Python tests (609 passed, 3 skipped), Documentation integrity (PASS) and
  Windows portable package (exact artifact verification, frozen smoke browser
  acceptance 19 passed, 2 deselected). Downloaded artifact
  `fire-planner-windows-x64-v0.1.4.zip` matched sidecar SHA-256
  `9a3d819392cd12bd6dfce9fab2007bf54317d505b0340ab392d8f5ffc8a94748`.
- Still pending: final-SHA Actions full regression/docs on the documentation
  evidence follow-up commit, complete private workflow PASS, independent
  Evaluator review, and merge/tag/prerelease gating. No merge/tag/publication
  was performed.
