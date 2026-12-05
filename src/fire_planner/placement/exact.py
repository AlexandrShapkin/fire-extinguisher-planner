from itertools import combinations
from fire_planner.cad.diagnostics import CadFailure
from .greedy import PlacementSolution
from fire_planner.rules.constraints import normalize_floor_minimum
def exhaustive_cover(protected,candidates,coverage,*,max_candidates=12,profile_id="",constraints=(),min_per_floor=None):
 ids=tuple(sorted(c.candidate_id for c in candidates if c.admissible))
 if max_candidates > 12:
  raise CadFailure("PLACEMENT_EXACT_LIMIT", "max_candidates must be at most 12")
 if max_candidates < 0:
  raise ValueError("max_candidates must be nonnegative")
 if len(ids)>max_candidates: raise CadFailure("PLACEMENT_EXACT_LIMIT", "candidate count exceeds exact limit")
 regs=tuple(sorted(r.region_id for r in protected))
 for n in range(len(ids)+1):
  sols=[]
  for combo in combinations(ids,n):
   minimum = getattr(constraints, "min_per_floor", None)
   if minimum is None:
    minimum = min_per_floor
   if minimum is None:
    minimum = next((normalize_floor_minimum(c.value.get("per_floor", c.value.get("total")) if isinstance(c.value, dict) else c.value)
                    for c in getattr(constraints, "constraints", constraints)
                    if getattr(c, "kind", None).value == "MIN_PER_FLOOR"), None)
   if minimum is not None:
    if sum(1 for c in candidates if c.candidate_id in combo and c.admissible) < minimum:
     continue
   unc=tuple(r for r in regs if not any(coverage.covers(c,r) for c in combo))
   if not unc: sols.append(combo)
  if sols:
   selected=min(sols); return PlacementSolution(selected,(),n,"exact",profile_id)
 uncovered = tuple(r for r in regs
                   if not any(coverage.covers(cid, r) for cid in ids))
 return PlacementSolution((),uncovered,0,"exact",profile_id)
