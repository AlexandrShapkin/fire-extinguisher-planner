from dataclasses import dataclass
from .candidates import CandidatePosition, ProtectedRegion
from .distance import DistanceMatrix
from fire_planner.rules.catalogue import parse_rank
@dataclass(frozen=True)
class DeviceProfile:
 profile_id:str; device_type:str; max_distance_m:float; max_mount_height_m:float; fire_classes:frozenset[str]; rank:str
 provenance: str = "certified"
 def __post_init__(self):
  if self.max_distance_m<=0 or self.max_mount_height_m<=0: raise ValueError("profile limits must be positive")
  parse_rank(self.rank)
@dataclass(frozen=True)
class Coverage:
 values: tuple[tuple[str,str,bool],...]
 def covers(self,candidate_id,region_id): return (candidate_id,region_id,True) in self.values

def coverage_matrix(matrix,protected,profile):
 vals=[]; regions={r.region_id:r for r in protected}
 for e in matrix.entries:
  r=regions[e.region_id]; cls=r.fire_class or "CLASS_UNKNOWN"
  ok=e.length_m is not None and e.length_m<=profile.max_distance_m and cls in profile.fire_classes and profile.max_mount_height_m>=1.0
  vals.append((e.candidate_id,e.region_id,ok))
 return Coverage(tuple(sorted(vals)))
