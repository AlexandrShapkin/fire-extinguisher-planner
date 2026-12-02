from dataclasses import dataclass
@dataclass(frozen=True)
class PlacementSolution:
 selected: tuple[str,...]; uncovered: tuple[str,...]; objective:int; optimality:str; profile_id:str=""
def greedy_cover(protected,candidates,coverage,profile_id="",min_per_floor=None):
 regions=tuple(sorted(r.region_id for r in protected)); remaining=set(regions); chosen=[]; ids=sorted(c.candidate_id for c in candidates if c.admissible)
 while remaining:
  options=[(sum(coverage.covers(cid,r) for r in remaining),cid) for cid in ids]
  best=max(options,key=lambda x:(x[0],-ids.index(x[1]))) if options else (0,"")
  if best[0]==0: break
  chosen.append(best[1]); remaining-={r for r in remaining if coverage.covers(best[1],r)}; ids.remove(best[1])
 if min_per_floor is not None:
  if not isinstance(min_per_floor, int) or min_per_floor < 0:
   raise ValueError("min_per_floor must be a nonnegative integer")
  by_room = {}
  for c in candidates:
   by_room.setdefault(c.room_id, []).append(c.candidate_id)
  for room_id in sorted(by_room):
   available = [cid for cid in sorted(by_room[room_id]) if cid not in chosen]
   while sum(next((c.room_id == room_id for c in candidates if c.candidate_id == cid), False) for cid in chosen) < min_per_floor and available:
    chosen.append(available.pop(0))
  chosen = sorted(set(chosen))
 return PlacementSolution(tuple(sorted(chosen)),tuple(sorted(remaining)),len(chosen),"greedy",profile_id)
