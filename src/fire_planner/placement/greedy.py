from dataclasses import dataclass
from fire_planner.rules.constraints import ConstraintKind, PlacementConstraint, normalize_floor_minimum
@dataclass(frozen=True)
class PlacementSolution:
 selected: tuple[str,...]; uncovered: tuple[str,...]; objective:int; optimality:str; profile_id:str=""
@dataclass(frozen=True)
class PlacementInputs:
 constraints: tuple[PlacementConstraint, ...] = ()

def greedy_cover(protected,candidates,coverage,profile_id="",min_per_floor=None, constraints=()):
 if constraints:
  if hasattr(constraints, "min_per_floor"):
   min_per_floor = constraints.min_per_floor
  else:
   rows = getattr(constraints, "constraints", constraints)
   floor = next((c.value for c in rows if c.kind is ConstraintKind.MIN_PER_FLOOR), None)
   if floor is not None:
    min_per_floor = normalize_floor_minimum(floor.get("per_floor", floor.get("total")) if isinstance(floor, dict) else floor)
 regions=tuple(sorted(r.region_id for r in protected)); remaining=set(regions); chosen=[]; ids=sorted(c.candidate_id for c in candidates if c.admissible)
 while remaining:
  options=[(sum(coverage.covers(cid,r) for r in remaining),cid) for cid in ids]
  best=max(options,key=lambda x:(x[0],-ids.index(x[1]))) if options else (0,"")
  if best[0]==0: break
  chosen.append(best[1]); remaining-={r for r in remaining if coverage.covers(best[1],r)}; ids.remove(best[1])
 if min_per_floor is not None:
  if not isinstance(min_per_floor, int) or min_per_floor < 0:
   raise ValueError("min_per_floor must be a nonnegative integer")
  available = [c.candidate_id for c in sorted(candidates, key=lambda item: item.candidate_id)
               if c.admissible and c.candidate_id not in chosen]
  while len(chosen) < min_per_floor and available:
   chosen.append(available.pop(0))
  chosen = sorted(set(chosen))
 return PlacementSolution(tuple(sorted(chosen)),tuple(sorted(remaining)),len(chosen),"greedy",profile_id)
