# Sampled coverage correction (MVP v0.1.2 P0)

Status: implementation verified by focused deterministic tests; independent
review is `NOT_RUN` in the implementation child and remains for Architect.
No commit, push, release, GUI change, report-format expansion or private
corpus change is part of this increment.

## Defect and pre-fix evidence

The accepted baseline collapsed every room region to one aggregate distance
per `(candidate, region)` pair (`min` of reachable samples), and the verifier
accepted a region when any one sample was within the limit. A near sample
could therefore discharge far/unreachable samples; one device could appear to
cover a whole region; occupied obstacle samples created false obligations;
empty sampled regions silently used one representative point; and
`SampleLimits` did not cap sample count or `samples × candidates` expansion.

Independent analytical fixtures were added first in
`tests/unit/test_sampled_coverage.py`. The pre-fix run was:

```text
/tmp/opencode/gui-venv/bin/python -m pytest -q tests/unit/test_sampled_coverage.py
10 failed in 0.37s
```

The failures covered missing `DistanceEntry.sample_id`, region-level
coverage collapsing near/far and two-device samples, wrong sample-key
coverage, accepted inadmissible candidate flags, missing occupied-sample
classification and empty-region evidence, and missing sample/expansion
budgets.

## Contracts implemented

- `ProtectedRegion` keeps stable deterministic sample identities
  `<region_id>:S<NNNN>` and explicit statuses `required` / `occupied`.
  `required_samples`, `required_points`, `required_sample_ids`,
  `occupied_samples`, `occupied_points`, and `sampling_state`
  (`sampled`, `partial_occupied`, `all_occupied`, `missing`) expose the
  classification. An obstacle `covers` predicate classifies a sample as
  intentionally excluded/occupied blocked area; such samples are not routed
  or required for coverage. Missing/empty sampling evidence is distinct from
  the occupied-blocked case.
- `protected_regions` uses a deterministic room grid with no silent
  representative-point fallback. Empty grids are returned as unsampled
  `missing` regions; all-boundary-obstacle grids are `all_occupied`.
- `DistanceEntry` carries `sample_id` and candidate `admissible`; the matrix
  is one entry per candidate × required sample (never aggregated per room).
  `DistanceMatrix.unreachable` remains the legacy `(candidate, region)` summary
  and `unreachable_samples` exposes `(candidate, sample_id)` pairs.
  `build_distance_matrix` routes each required sample with the existing
  metric routing core and skips occupied samples.
- `coverage_matrix` evaluates each required sample independently: candidate
  admissibility, explicit required fire classes supported by the profile,
  profile mount-height predicate, reachable metric length, inclusive
  `length_m <= limits` (profile and materialized `MAX_DISTANCE` constraint),
  and exact distance equality. `Coverage.covers(candidate, region_or_sample)`
  accepts sample IDs and returns true for a region only when all required
  samples are covered; legacy direct region-keyed `Coverage` rows remain
  compatible.
- `greedy_cover` and `exhaustive_cover` consume sample obligations. Two
  devices can collectively cover a region when neither covers all samples
  alone. A region with zero required walkable samples is never vacuously
  covered; `PlacementSolution.uncovered` keeps sorted region IDs for existing
  CLI compatibility.
- `verify_placement` never consumes a coverage matrix or optimizer flags. It
  independently builds the domain/graph from the confirmed model and
  recomputes routes for every selected admissible device × required sample,
  using the same class/distance predicates. Issues include
  `UNCOVERED_REGION` with `ref = sample_id` for each uncovered required
  sample, `INADMISSIBLE_POSITION` for `admissible=False` candidates,
  `REGION_SAMPLING_MISSING` for missing sampling evidence, and
  `NO_WALKABLE_SAMPLES` for an all-occupied sampled region. Occupied samples
  are explicitly excluded from obligations rather than reported as
  unreachable coverage failures.
- Resource limits are fail-closed and never truncate:
  `SampleLimits(max_candidates=2000, max_regions=2000, max_samples=2000,
  max_expansion=50000)` rejects oversized grids/counts/expansion with typed
  `SAMPLING_LIMIT`; `PlacementConstraints` adds matching `max_samples` and
  `max_expansion` checks with typed `CONSTRAINT_INVALID`. Sampling checks the
  grid expansion before allocating; matrix and verifier check
  `candidates × required_samples`.
- CLI `place` only received the minimal correctness changes needed for sample
  obligations: coverage counters use required sample pairs, SVG uncovered
  markers use required points, and report route checks use required samples.
  Existing `sampled_coverage=True`, experimental/no-normative flags,
  limitations and JSON keys remain compatible. No report IDs, DOCX/PDF/GUI
  export or normative/whole-area proof is added here.

## Verification observed in this child

```text
/tmp/opencode/gui-venv/bin/python -m pytest -q tests/unit/test_sampled_coverage.py
PASS: 10 passed

/tmp/opencode/gui-venv/bin/python -m pytest -q \
  tests/unit/test_coverage.py tests/unit/test_placement_distance.py \
  tests/unit/test_placement_candidates.py tests/unit/test_placement_exact.py \
  tests/unit/test_placement_verify.py tests/unit/test_sampled_coverage.py \
  tests/unit/test_rule_constraints.py tests/integration/test_place_cli.py \
  tests/integration/test_demo_pipeline.py tests/unit/test_manual_trace.py
PASS: 116 passed
```

Independent review, live data, Windows packaging and deferred private
benchmark are not claims of this note.

## Interface for next dependent route-evidence increment

The next increment (`OUT-01-005`, planned) should use the stable identities
already exposed here:

- `ProtectedRegion.required_samples` -> `tuple[(sample_id, point_m), ...]`
  with `sample_id = "<region_id>:S<NNNN>"`;
- `DistanceEntry.sample_id`, `DistanceEntry.length_m`, and
  `DistanceEntry.admissible` -> per candidate/sample route evidence;
- verifier issue `ref` == uncovered `sample_id` -> machine-traceable
  uncovered obligation;
- `Coverage.values` rows keyed `(candidate_id, sample_id, bool)`.

The current `place` report still emits only same-room region-level route
entries (`routes[].selected`, `routes[].region`, `checked_segments`) and no
shared report IDs. The next increment must add route evidence for every
selected admissible device × required sample, including confirmed cross-room
paths, with deterministic report/evidence IDs and no change to routing or
coverage semantics.
