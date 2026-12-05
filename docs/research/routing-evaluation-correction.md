# Routing evaluation correction record

Status: registered READY as PATH-01-004.

Scope (disjoint, tracked): `src/fire_planner/routing/detour.py`,
`src/fire_planner/routing/graph.py`, `src/fire_planner/routing/routes.py`
and the corresponding unit tests `tests/unit/test_detour.py`,
`tests/unit/test_routing_graph.py`, `tests/unit/test_routes.py`.
The registry row is the contract for this correction.

## Confirmed defects

1. **Phantom tuple nodes in `visibility_graph`.**
   `graph.add_nodes_from(enumerate(vertices))` registers each `(index, point)`
   pair as a node, while `add_edge` registers plain integer indexes. Isolated
   vertices therefore exist only as tuple nodes, so the node set mixes tuple
   and integer identifiers. Nodes are now integer indexes
   `0 .. len(points) - 1`, including endpoints with no visible edge.

2. **Traversable portal without a graph-side connection.**
   Valid portal geometry/traversability is not identical to graph
   connectivity. When a portal is marked `traversable` but a room link is not
   established (the centre-to-midpoint segment fails
   `covers_segment`/`contains_segment`), the portal previously produced a
   half-linked or unlinked graph edge set with no diagnostic, and `route`
   then reported `NO_PATH` / "No traversable connection" — turning unverified
   geometry into verified unreachability. Now `build_graph` emits
   `PORTAL_GRAPH_LINK_MISSING` for that portal, and `route` returns the
   distinct reason `ROUTE_SEARCH_INCOMPLETE` (reachability not verified)
   instead of `NO_PATH`. `NO_PATH` is kept only when no traversable portal is
   missing a graph link, i.e. the search over the supplied graph is complete.

3. **Failed in-room leg detour appended an unvalidated straight shortcut.**
   When `_room_leg` produced no validated leg (or no single room covered both
   leg endpoints), `route` appended the straight segment anyway. A straight
   segment is now appended only when the existing per-room `_segment_valid`
   check accepts it (narrow robust alternative); otherwise the result is
   `reachable=False` with the typed diagnostic
   `ROUTE_LEG_DETOUR_UNAVAILABLE`. Portal adjacency checks, the final
   per-segment validation loop, and placement/other writers are unchanged.

Explicit non-claims: no global shortest-path guarantee is made or tested;
absence of a graph link is reported as an incomplete search, never as
confirmed unreachability caused by geometry alone.

## Atomic registry row

```json
{
  "id": "PATH-01-004",
  "parent": "PATH-01",
  "title": "Routing correction: integer nodes графа видимости, диагностика связей портала, типизированный отказ обхода",
  "depends_on": ["PATH-01-003"],
  "allowed_paths": [
    "src/fire_planner/routing/detour.py",
    "src/fire_planner/routing/graph.py",
    "src/fire_planner/routing/routes.py",
    "tests/unit/test_detour.py",
    "tests/unit/test_routing_graph.py",
    "tests/unit/test_routes.py",
    "docs/research/routing-evaluation-correction.md"
  ],
  "interface": "visibility_graph(...) -> networkx.Graph с целочисленными узлами 0..n-1; build_graph(...) -> RoutingGraph c PORTAL_GRAPH_LINK_MISSING; route(...) -> RouteResult с ROUTE_SEARCH_INCOMPLETE / ROUTE_LEG_DETOUR_UNAVAILABLE",
  "behavior": "Узлы графа видимости — только целочисленные индексы, включая изолированные конечные точки; портал с признаком traversable без установленного графового ребра получает PORTAL_GRAPH_LINK_MISSING, и route не выдаёт NO_PATH, а возвращает ROUTE_SEARCH_INCOMPLETE (поиск неполон, недостижимость не подтверждена); при неудачном обходе внутри помещения прямой сегмент добавляется только если он проходит существующую проверку _segment_valid, иначе reachable=False с ROUTE_LEG_DETOUR_UNAVAILABLE; проверки порталов и финальная посегментная валидация не изменяются.",
  "acceptance": "Тесты: множество узлов visibility_graph равно {0..n-1} при наличии изолированной конечной точки; отсутствие графового ребра у traversable-портала даёт ROUTE_SEARCH_INCOMPLETE, а завершённый связный/несвязный граф без пропусков даёт REACHABLE/NO_PATH; проваленный обход не добавляет непроверенный прямой сегмент и возвращает ROUTE_LEG_DETOUR_UNAVAILABLE; прежние portal/segment проверки остаются зелёными.",
  "non_goals": "Без глобальной гарантии кратчайшего пути, без изменения размещения и других писателей, без правки реестра в этом изменении.",
  "status": "DONE",
  "evidence": {
    "tests": ".venv/bin/python -m pytest tests/unit/test_detour.py tests/unit/test_routing_graph.py tests/unit/test_routes.py -q",
    "result": "PASS: 29 passed; check_docs.py and check_atomic_tasks.py passed"
  }
}
```

Verification commands (targeted, changed area only):

```bash
.venv/bin/python -m pytest tests/unit/test_detour.py tests/unit/test_routing_graph.py tests/unit/test_routes.py -q
python scripts/check_docs.py
python scripts/check_atomic_tasks.py
```
