# Release security checks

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
