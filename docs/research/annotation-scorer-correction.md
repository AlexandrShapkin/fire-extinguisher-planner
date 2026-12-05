# Annotation scorer correction record

Status: proposed for the atomic registry (not a registry edit).

Scope: `src/fire_planner/evaluation/annotations.py` and
`tests/unit/test_annotations.py`.  The scorer must compare only annotations
with the same source SHA-256, page/layout, region, bounding box, and declared
coordinate frame.  Thresholds are finite and bounded; line tolerances are
non-negative, and room IoU is never negative or matched across disjoint
polygons.  Wall, door, and room counts/errors are reported independently.
Legacy JSON without a coordinate frame is a proposal only and remains
`NOT_RUN`; the migration requires a human to declare the frame rather than
inventing verification.

Proposed atomic registry row:

```json
{
  "id": "EVAL-ANNOTATION-SCORER-CORRECTION",
  "title": "Correct source-linked annotation scoring",
  "status": "READY",
  "scope": ["src/fire_planner/evaluation/annotations.py", "tests/unit/test_annotations.py", "docs/research/annotation-format.md"],
  "acceptance": "Source/page/region/bbox/frame mismatches are rejected; invalid thresholds are typed; IoU is nonnegative and disjoint rooms never match; wall/door/room metrics are deterministic and separate; unreviewed and legacy proposals are NOT_RUN.",
  "evidence": ["tests/unit/test_annotations.py", "docs/research/annotation-format.md"]
}
```

No local geometry editor was exercised for this correction.  A practical
offline workflow is to edit the JSON overlay in any local text editor, then
have a human reviewer declare the coordinate frame and set `reviewed:true`;
the original CAD/DWG remains unchanged.
