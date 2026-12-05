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
