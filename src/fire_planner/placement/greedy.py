from dataclasses import dataclass
@dataclass(frozen=True)
class PlacementSolution:
 selected: tuple[str,...]; uncovered: tuple[str,...]; objective:int; optimality:str; profile_id:str=""
def greedy_cover(protected,candidates,coverage,profile_id=""):
 regions=tuple(sorted(r.region_id for r in protected)); remaining=set(regions); chosen=[]; ids=sorted(c.candidate_id for c in candidates if c.admissible)
 while remaining:
  options=[(sum(coverage.covers(cid,r) for r in remaining),cid) for cid in ids]
  best=max(options,key=lambda x:(x[0],-ids.index(x[1]))) if options else (0,"")
  if best[0]==0: break
  chosen.append(best[1]); remaining-={r for r in remaining if coverage.covers(best[1],r)}; ids.remove(best[1])
 return PlacementSolution(tuple(sorted(chosen)),tuple(sorted(remaining)),len(chosen),"greedy",profile_id)
