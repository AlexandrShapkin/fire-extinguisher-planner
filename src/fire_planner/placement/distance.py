from dataclasses import dataclass
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route
from .candidates import CandidatePosition, ProtectedRegion
@dataclass(frozen=True)
class DistanceEntry:
    candidate_id: str
    region_id: str
    length_m: float | None
@dataclass(frozen=True)
class DistanceMatrix:
    entries: tuple[DistanceEntry,...]
    unreachable: tuple[tuple[str,str],...]

def build_distance_matrix(model,candidates,protected):
    graph=build_graph(model); domain=domain_from_model(model); entries=[]; unr=[]
    for c in sorted(candidates,key=lambda x:x.candidate_id):
      for r in sorted(protected,key=lambda x:x.region_id):
       for p in sorted(r.points):
        rr=route(graph,domain,c.point_m,p)
        # aggregate region as shortest reachable sampled point; preserve unreachable only if none
        entries.append((c.candidate_id,r.region_id,rr.length_m))
    grouped={}
    for cid,rid,length in entries:
      key=(cid,rid); grouped[key]=min([x for x in (grouped.get(key),length) if x is not None],default=None)
    out=tuple(DistanceEntry(c,r,l) for (c,r),l in sorted(grouped.items()))
    unr=tuple((entry.candidate_id, entry.region_id) for entry in out if entry.length_m is None)
    return DistanceMatrix(out,unr)
