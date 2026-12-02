from dataclasses import dataclass
@dataclass(frozen=True)
class Issue:
 code:str; ref:str; message:str
@dataclass(frozen=True)
class VerificationReport:
 valid:bool; issues:tuple[Issue,...]; checked:tuple[str,...]
 optimality:str = ""
def verify_placement(solution,protected,coverage,candidates,*,constraints=None):
 constraints=constraints or {}; cmap={c.candidate_id:c for c in candidates}; issues=[]; checked=[]
 for r in sorted(protected,key=lambda x:x.region_id):
  checked.append(r.region_id)
  if not any(coverage.covers(c,r.region_id) for c in solution.selected): issues.append(Issue("UNCOVERED_REGION",r.region_id,"protected region is not covered"))
 for cid in solution.selected:
  c=cmap.get(cid)
  if c is None or not c.admissible: issues.append(Issue("INADMISSIBLE_POSITION",cid,"position is inadmissible"))
  if c and c.mount_height_m is not None and c.mount_height_m>constraints.get("max_mount_height_m",float("inf")): issues.append(Issue("MOUNT_HEIGHT_EXCEEDED",cid,"mount height exceeds maximum"))
 for r in protected:
  if r.fire_class is None: issues.append(Issue("CLASS_UNKNOWN",r.region_id,"fire class unknown"))
 mins=constraints.get("min_per_floor")
 if mins is not None and len(solution.selected)<mins: issues.append(Issue("PER_FLOOR_MINIMUM", "floor", "minimum positions not met"))
 return VerificationReport(not issues,tuple(issues),tuple(checked),solution.optimality)
