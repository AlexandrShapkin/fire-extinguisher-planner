"""Focused v0.1.4 regressions: openings, walls, adaptive sampling, readiness."""
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from shapely import Point, Polygon, box

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.doors import DoorCandidate
from fire_planner.geometry.raw_types import ReviewState
from fire_planner.model.building import (
    BuildingModel, DoorModel, FloorModel, ObstacleModel, Readiness, RoomAttributes, RoomModel,
    WallModel,
)
from fire_planner.model.validation import validate_model
from fire_planner.placement import (
    SampleLimits, protected_regions, sample_candidates, verify_placement,
    DeviceProfile, PlacementConstraints, PlacementSolution,
)
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route
from test_routing_graph import metric_model


def _door(ref, a, b, *, from_room=None, to_room=None, kind="internal", traversable=True):
    args = (ref, a, b, ((b[0]-a[0])**2 + (b[1]-a[1])**2) ** 0.5,
            from_room, to_room, traversable, ReviewState.CONFIRMED)
    return DoorModel(*args, opening_kind=kind) if kind != "internal" else DoorModel(*args)


def _profile():
    from math import inf
    return DeviceProfile("p", "extinguisher", 30.0, 1.5, frozenset({"A"}), "1A")


def _model(polys, doors=(), obstacles=(), walls=(), attrs=True):
    model = metric_model(tuple(polys), tuple(doors), tuple(obstacles))
    if attrs:
        model = replace(model, rooms=tuple(
            replace(r, attributes=RoomAttributes(("A",), "office", "office")) for r in model.rooms))
    return replace(model, walls=tuple(walls))


def test_separated_contours_internal_opening_validates_and_routes():
    rooms = (box(0, 0, 4, 4), box(4.2, 0, 8.2, 4))
    m = _model(rooms, (_door("D", (4, 2), (4.2, 2), from_room="0", to_room="1"),))
    report = validate_model(m)
    assert not [i for i in report.issues if i.code == "DOOR_NOT_ADJACENT"]
    result = route(build_graph(m), domain_from_model(m), (1, 2), (7, 2))
    assert result.reachable, result.reason
    assert result.length_m == pytest.approx(6.0, abs=1e-6)


def test_opening_blocked_by_wall_is_not_traversable():
    rooms = (box(0, 0, 4, 4), box(4.2, 0, 8.2, 4))
    wall = WallModel("W", (4.05, 0), (4.05, 4), "line", ())
    m = _model(rooms, (_door("D", (4, 2), (4.2, 2), from_room="0", to_room="1"),), walls=(wall,))
    report = validate_model(m)
    assert not report.routing_ready or any(i.code in {"DOOR_BLOCKED", "DOOR_NOT_ADJACENT"} for i in report.issues)
    result = route(build_graph(m), domain_from_model(m), (1, 2), (7, 2))
    assert not result.reachable


def test_opening_blocked_by_obstacle_is_not_traversable():
    rooms = (box(0, 0, 4, 4), box(4.2, 0, 8.2, 4))
    obstacle = box(4.05, 1.5, 4.15, 2.5)
    m = _model(rooms, (_door("D", (4, 2), (4.2, 2), from_room="0", to_room="1"),),
               obstacles=(obstacle,))
    report = validate_model(m)
    assert "DOOR_BLOCKED" in {i.code for i in report.issues}
    assert not route(build_graph(m), domain_from_model(m), (1, 2), (7, 2)).reachable


def test_inconsistent_explicit_room_ids_are_rejected():
    rooms = (box(0, 0, 4, 4), box(4.2, 0, 8.2, 4))
    m = _model(rooms, (_door("D", (4, 2), (4.2, 2), from_room="0", to_room="0"),))
    assert "DOOR_NOT_ADJACENT" in {i.code for i in validate_model(m).issues}
    assert not build_graph(m).edges


def test_wall_blocks_traversal_through_room_geometry():
    m = _model((box(0, 0, 10, 10),), (), walls=(WallModel("W", (5, 0), (5, 10), "line", ()),))
    domain = domain_from_model(m)
    assert not domain.contains_segment((2, 5), (8, 5))


def test_external_exit_has_distinct_semantics_and_no_room_shortcut():
    rooms = (box(0, 0, 4, 4), box(4.2, 0, 8.2, 4))
    ext = _door("E", (8.2, 2), (8.6, 2), from_room="1", to_room=None, kind="external_exit")
    m = _model(rooms, (_door("D", (4, 2), (4.2, 2), from_room="0", to_room="1"), ext))
    report = validate_model(m)
    assert not [i for i in report.issues if i.code in {"DOOR_NOT_ADJACENT", "DOOR_BLOCKED"}]
    graph = build_graph(m)
    ext_portal = next(p for p in graph.portals if p.door_id == "E")
    assert ext_portal.opening_kind == "external_exit"
    assert ext_portal.room_from == "1" and ext_portal.room_to is None
    assert not [e for e in graph.edges if "E" in {e.from_id, e.to_id}]
    # Without the internal opening, the external exit must not connect the rooms.
    no_internal = _model(rooms, (ext,))
    assert not route(build_graph(no_internal), domain_from_model(no_internal), (1, 2), (7, 2)).reachable


def test_unconfirmed_or_missing_opening_does_not_create_connectivity():
    rooms = (box(0, 0,4,4), box(4.2,0,8.2,4))
    closed = _model(rooms, (_door("D", (4,2),(4.2,2), from_room="0", to_room="1", traversable=False),))
    assert not route(build_graph(closed), domain_from_model(closed), (1,2),(7,2)).reachable


def test_adaptive_sampling_small_and_narrow_rooms():
    for poly, spacing in [
        (box(0, 0, 2, 2), 2.0),
        (box(0, 0, 10, 0.4), 2.0),
        (Polygon([(0,0),(10,0),(10,1.5),(1.5,1.5),(1.5,10),(0,10)]), 2.0),
    ]:
        m = _model((poly,))
        regions = protected_regions(m, spacing_m=spacing)
        assert len(regions) == 1
        points = regions[0].points
        assert len(points) >= 2, (poly, points)
        assert all(poly.contains(Point(p)) for p in points)
        candidates = sample_candidates(m, spacing_m=spacing, margin_m=0.0)
        assert candidates and all(poly.covers(Point(c.point_m)) for c in candidates)
        assert len([c for c in candidates if c.admissible]) >= 2


def test_adaptive_sampling_concave_arms_are_both_sampled():
    poly = Polygon([(0,0),(10,0),(10,1.5),(1.5,1.5),(1.5,10),(0,10)])
    regions = protected_regions(_model((poly,)), spacing_m=2.0)
    pts = regions[0].points
    assert any(x < 1.5 and y > 5 for x, y in pts)
    assert any(x > 5 and y < 1.5 for x, y in pts)


def test_adaptive_sampling_partially_obstructed_keeps_required_and_occupied():
    poly = box(0, 0, 10, 10)
    obstacle = box(1.5, 1.5, 8.5, 8.5)
    m = _model((poly,), (), obstacles=(obstacle,))
    region, = protected_regions(m, spacing_m=2.0)
    assert region.required_points, region.sampling_state
    assert region.occupied_points
    assert region.sampling_state == "partial_occupied"
    assert all(not obstacle.covers(Point(p)) for p in region.required_points)
    assert all(obstacle.covers(Point(p)) for p in region.occupied_points)


def test_adaptive_sampling_respects_caps():
    m = _model((box(0, 0, 10, 0.4),))
    with pytest.raises(CadFailure) as err:
        protected_regions(m, spacing_m=2.0, limits=SampleLimits(max_samples=1))
    assert err.value.code == "SAMPLING_LIMIT"
    with pytest.raises(CadFailure) as err2:
        sample_candidates(m, spacing_m=2.0, margin_m=0.0, limits=SampleLimits(max_candidates=1))
    assert err2.value.code == "SAMPLING_LIMIT"


def _preview_dxf():
    return {"format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
            "coordinate_system": "top-left-display", "width": 20, "height": 10,
            "region": {"x": 0, "y": 0, "w": 20, "h": 10},
            "primitives": [], "omissions": [], "truncated": False}


def _upload_dxf(client, headers, tmp_path):
    import base64
    import ezdxf
    doc = ezdxf.new("R2010")
    doc.modelspace().add_line((0, 0), (20, 10))
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    response = client.post("/api/source", headers=headers, json={
        "filename": "plan.dxf", "content_b64": base64.b64encode(path.read_bytes()).decode()})
    assert response.status_code == 200, response.text


def _client(monkeypatch, tmp_path):
    from fire_planner.local import launcher
    monkeypatch.setattr(launcher, "build_preview", lambda *args, **kwargs: _preview_dxf())
    client = TestClient(launcher.create_app(tmp_path), base_url="http://127.0.0.1:8765")
    nonce = client.get("/api/session").json()["nonce"]
    headers = {"x-gui-nonce": nonce}
    _upload_dxf(client, headers, tmp_path)
    scale = client.post("/api/scale", headers=headers,
                        json={"x1": 0, "y1": 0, "x2": 10, "y2": 0, "distance": 10,
                              "attested": True, "coordinate_frame": "source-native"})
    assert scale.status_code == 200
    assert client.post("/api/settings", headers=headers, json={"profile": "experimental"}).status_code == 200
    return client, headers


def _room(client, headers, label, pts):
    r = client.post("/api/object", headers=headers, json={
        "kind": "room", "label": label,
        "geometry": {"points": pts, "coordinate_frame": "source-native"},
        "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}})
    assert r.status_code == 200, r.text
    return r.json()["rooms"][-1]["id"]


def _readiness(client, headers):
    state = client.get("/api/session").json()["state"]
    decisions = {f"{kind}:{obj['id']}": "confirm"
                 for kind in ("room", "wall", "door", "obstacle")
                 for obj in state[f"{kind}s"]}
    r = client.post("/api/readiness", headers=headers, json={
        "reviewer": "tester", "scope": "synthetic",
        "decisions": decisions, "source_sha256": state["source_sha256"],
        "source_revision": state["source_revision"],
        "draft_fingerprint": client.get("/api/session").json()["draft_fingerprint"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_editor_separated_contours_openings_and_external_exit(monkeypatch, tmp_path):
    client, headers = _client(monkeypatch, tmp_path)
    left = _room(client, headers, "Left", [[0,0],[5,0],[5,4],[0,4]])
    right = _room(client, headers, "Right", [[5.2,0],[10.2,0],[10.2,4],[5.2,4]])
    # Default internal opening must reject geometry with only one adjacent room.
    bad = client.post("/api/object", headers=headers, json={
        "kind": "door", "label": "Not internal",
        "geometry": {"x1": 10.2, "y1": 2, "x2": 10.5, "y2": 2,
                     "coordinate_frame": "source-native"},
        "attributes": {"passability_attested": False}})
    assert bad.status_code == 422
    internal = client.post("/api/object", headers=headers, json={
        "kind": "door", "label": "Internal",
        "geometry": {"x1": 5, "y1": 2, "x2": 5.2, "y2": 2,
                     "coordinate_frame": "source-native"},
        "attributes": {"passability_attested": False}})
    assert internal.status_code == 200, internal.text
    door = internal.json()["doors"][-1]
    assert set(door["attributes"]["room_ids"]) == {left, right}
    assert door["attributes"]["opening_kind"] == "internal"
    assert door["attributes"]["width"] == pytest.approx(0.2, abs=1e-9)
    external = client.post("/api/object", headers=headers, json={
        "kind": "door", "label": "Exit",
        "geometry": {"x1": 10.2, "y1": 2, "x2": 10.5, "y2": 2,
                     "coordinate_frame": "source-native"},
        "attributes": {"passability_attested": False, "opening_kind": "external_exit"}})
    assert external.status_code == 200, external.text
    ext = external.json()["doors"][-1]
    assert ext["attributes"]["room_ids"] == [right]
    assert ext["attributes"]["opening_kind"] == "external_exit"
    # An internal opening with ambiguous/extra endpoint rooms stays rejected.
    ambiguous = client.post("/api/object", headers=headers, json={
        "kind": "door", "label": "Ambiguous",
        "geometry": {"x1": 5.2, "y1": 2, "x2": 5.2, "y2": 2.2,
                     "coordinate_frame": "source-native"},
        "attributes": {"passability_attested": False}})
    assert ambiguous.status_code == 422


def test_readiness_surfaces_sampling_blockers_with_room_and_cause(monkeypatch, tmp_path):
    client, headers = _client(monkeypatch, tmp_path)
    _room(client, headers, "Tiny", [[0,0],[0.4,0],[0.4,0.2],[0,0.2]])
    result = _readiness(client, headers)
    assert result["status"] == "blocked"
    codes = {i["code"] for i in result["issues"]}
    assert "ROOM_NO_ADMISSIBLE_AREA" in codes, result
    tiny_issue = next(i for i in result["issues"] if i["code"] == "ROOM_NO_ADMISSIBLE_AREA")
    assert "Tiny" in tiny_issue["objects"] or "Tiny" in tiny_issue["message"]
    assert "масштаб" not in tiny_issue["message"].lower()
    assert "масштаб" not in tiny_issue["fix"].lower()


def test_readiness_surfaces_fully_occupied_room(monkeypatch, tmp_path):
    client, headers = _client(monkeypatch, tmp_path)
    _room(client, headers, "Blocked", [[0,0],[10,0],[10,10],[0,10]])
    obs = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "label": "Everything",
        "geometry": {"x": 0, "y": 0, "w": 10, "h": 10, "shape": "rectangle",
                     "coordinate_frame": "source-native"}})
    assert obs.status_code == 200
    result = _readiness(client, headers)
    assert result["status"] == "blocked"
    issue = next((i for i in result["issues"] if i["code"] == "NO_WALKABLE_SAMPLES"), None)
    assert issue is not None, result
    assert "Blocked" in issue["objects"] or "Blocked" in issue["message"]


def test_readiness_missing_calibration_is_not_reported_as_sampling(monkeypatch, tmp_path):
    from fire_planner.local import launcher
    monkeypatch.setattr(launcher, "build_preview", lambda *args, **kwargs: _preview_dxf())
    client = TestClient(launcher.create_app(tmp_path), base_url="http://127.0.0.1:8765")
    nonce = client.get("/api/session").json()["nonce"]
    headers = {"x-gui-nonce": nonce}
    _upload_dxf(client, headers, tmp_path)
    assert client.post("/api/settings", headers=headers, json={"profile": "experimental"}).status_code == 200
    _room(client, headers, "Room", [[0,0],[5,0],[5,4],[0,4]])
    result = _readiness(client, headers)
    assert result["status"] == "blocked"
    assert any(i["code"] == "SCALE_NOT_CONFIRMED" for i in result["issues"]), result
    assert not any(i["code"] in {"REGION_SAMPLING_MISSING", "ROOM_NO_ADMISSIBLE_AREA"} for i in result["issues"])
