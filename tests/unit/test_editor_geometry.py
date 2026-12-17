"""Deterministic editor geometry contracts independent of browser rendering."""
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fire_planner.local import launcher
from fire_planner.local.adapter import confirm
from fire_planner.local.launcher import (
    ProjectState, ProjectStore, TraceInput, _legacy_view_to_source,
    _migrate_legacy_state, create_app,
)


def _view_point(region, sx, sy):
    left, top, w, h = region
    k = min(936 / w, 536 / h)
    ox, oy = (1000 - w * k) / 2, (600 - h * k) / 2
    return [ox + (sx - left) * k, oy + (top + h - sy) * k]


def test_legacy_saved_project_migrates_to_source_native_geometry(tmp_path):
    region = (0.0, 0.0, 10.0, 4.0)
    sv = lambda sx, sy: _view_point(region, sx, sy)
    room_source = [[0, 0], [10, 0], [10, 4], [0, 4]]
    room_legacy = [sv(*point) for point in room_source]
    wall_legacy = [sv(5, 0), sv(5, 4)]
    obstacle_legacy_corners = [sv(1, 2), sv(3, 1)]
    ox, oy = obstacle_legacy_corners[0]
    X, Y = obstacle_legacy_corners[1]
    scale_legacy = [sv(0, 0), sv(10, 0)]
    legacy = ProjectState(
        name="legacy",
        source_sha256="a" * 64,
        source_revision=1,
        source_preview={"format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
                        "coordinate_system": "top-left-display", "width": 10, "height": 4,
                        "region": {"x": 0, "y": 0, "w": 10, "h": 4},
                        "primitives": [], "omissions": [], "truncated": False},
        scale={"x1": scale_legacy[0][0], "y1": scale_legacy[0][1],
               "x2": scale_legacy[1][0], "y2": scale_legacy[1][1],
               "distance": 10, "attested": True},
        rooms=[{"id": "r", "geometry": {"points": room_legacy, "holes": []}, "label": "R",
                "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}}],
        walls=[{"id": "w", "geometry": {"x1": wall_legacy[0][0], "y1": wall_legacy[0][1],
                                        "x2": wall_legacy[1][0], "y2": wall_legacy[1][1]}}],
        obstacles=[{"id": "o", "geometry": {"x": ox, "y": oy, "w": X - ox, "h": Y - oy}, "label": "O"}],
        settings_revision=1,
    )
    root = tmp_path / "project"
    (root / "projects").mkdir(parents=True)
    (root / "projects" / "current.json").write_text(legacy.model_dump_json(), encoding="utf-8")
    state = ProjectStore(root).state
    assert state.scale["coordinate_frame"] == "source-native"
    assert (state.scale["x1"], state.scale["y1"], state.scale["x2"], state.scale["y2"]) == pytest.approx(
        (0.0, 0.0, 10.0, 0.0), abs=1e-12)
    room = state.rooms[0]["geometry"]
    assert room["coordinate_frame"] == "source-native"
    for actual, expected in zip(room["points"], room_source):
        assert actual == pytest.approx(expected, abs=1e-12)
    wall = state.walls[0]["geometry"]
    assert wall["coordinate_frame"] == "source-native"
    assert (wall["x1"], wall["y1"], wall["x2"], wall["y2"]) == pytest.approx((5, 0, 5, 4), abs=1e-12)
    obstacle = state.obstacles[0]["geometry"]
    assert obstacle["coordinate_frame"] == "source-native"
    assert obstacle["shape"] == "rectangle"
    assert (obstacle["x"], obstacle["y"], obstacle["w"], obstacle["h"]) == pytest.approx((1, 1, 2, 1), abs=1e-12)


def test_source_native_adapter_preserves_exact_polygon_and_calibration(tmp_path):
    region = (0.0, 0.0, 10.0, 4.0)
    state = ProjectState(
        name="native", source_sha256="a" * 64, source_revision=1, settings_revision=1,
        source_preview={"format": "pdf", "page": 1, "source_frame": "pdf-page-y-up",
                        "coordinate_system": "top-left-display", "width": 10, "height": 4,
                        "region": {"x": 0, "y": 0, "w": 10, "h": 4}, "truncated": False},
        scale={"x1": 0.0, "y1": 0.0, "x2": 10.0, "y2": 0.0, "distance": 10.0,
               "attested": True, "coordinate_frame": "source-native"},
        rooms=[{"id": "left", "label": "Left",
                "geometry": {"points": [[0, 0], [5, 0], [5, 4], [0, 4]],
                             "coordinate_frame": "source-native"},
                "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}}],
        walls=[{"id": "divider", "geometry": {"x1": 5, "y1": 0, "x2": 5, "y2": 4,
                                               "coordinate_frame": "source-native"}}],
        doors=[{"id": "door", "label": "Door",
                "geometry": {"x1": 5, "y1": 1.5, "x2": 5, "y2": 2.5,
                             "coordinate_frame": "source-native"},
                "attributes": {"passability_attested": True}}],
        obstacles=[{"id": "poly", "label": "Poly",
                    "geometry": {"points": [[1, 1], [3, 1], [2, 2.5]],
                                 "shape": "polygon", "coordinate_frame": "source-native"}}],
    )
    request = TraceInput(reviewer="tester", scope="synthetic",
                         decisions={"room:left": "confirm", "wall:divider": "confirm",
                                    "door:door": "confirm", "obstacle:poly": "confirm"})
    trace = json.loads(confirm(state, request, "fp")["trace"])
    assert trace["scale"]["start"] == [0.0, 0.0]
    assert trace["scale"]["end"] == [10.0, 0.0]
    assert trace["rooms"][0]["shell"] == [[0.0, 0.0], [5.0, 0.0], [5.0, 4.0], [0.0, 4.0], [0.0, 0.0]]
    assert trace["walls"][0]["spans"] == [[[5.0, 0.0], [5.0, 4.0]]]
    assert trace["doors"][0]["gap_start"] == [5.0, 1.5] and trace["doors"][0]["gap_end"] == [5.0, 2.5]
    assert trace["doors"][0]["width"] == pytest.approx(1.0)
    assert trace["obstacles"][0]["shell"] == [[1.0, 1.0], [3.0, 1.0], [2.0, 2.5], [1.0, 1.0]]


def _preview_dxf():
    return {"format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
            "coordinate_system": "top-left-display", "width": 10, "height": 4,
            "region": {"x": 0, "y": 0, "w": 10, "h": 4},
            "primitives": [], "omissions": [], "truncated": False}


def test_server_source_native_validation_invalidation_and_polygon_obstacle(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "build_preview", lambda *args, **kwargs: _preview_dxf())
    client = TestClient(create_app(tmp_path), base_url="http://127.0.0.1:8765")
    nonce = client.get("/api/session").json()["nonce"]
    headers = {"x-gui-nonce": nonce}
    uploaded = client.post("/api/source", headers=headers,
                           json={"filename": "plan.dxf", "content": "synthetic"})
    assert uploaded.status_code == 200
    scale = client.post("/api/scale", headers=headers,
                        json={"x1": 0, "y1": 0, "x2": 10, "y2": 0, "distance": 10,
                              "attested": True, "coordinate_frame": "source-native"})
    assert scale.status_code == 200
    left = client.post("/api/object", headers=headers, json={
        "kind": "room", "label": "Left",
        "geometry": {"points": [[0, 0], [5, 0], [5, 4], [0, 4]],
                     "coordinate_frame": "source-native"},
        "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}})
    assert left.status_code == 200
    left_id = left.json()["rooms"][0]["id"]
    right = client.post("/api/object", headers=headers, json={
        "kind": "room", "label": "Right",
        "geometry": {"points": [[5, 0], [10, 0], [10, 4], [5, 4]],
                     "coordinate_frame": "source-native"},
        "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}})
    assert right.status_code == 200
    right_id = right.json()["rooms"][1]["id"]
    assert left.json()["rooms"][0]["geometry"]["points"] == [[0, 0], [5, 0], [5, 4], [0, 4]]
    door_payload = {"kind": "door", "label": "Door",
                    "geometry": {"x1": 5, "y1": 1.5, "x2": 5, "y2": 2.5,
                                 "coordinate_frame": "source-native"},
                    "attributes": {"passability_attested": False}}
    added = client.post("/api/object", headers=headers, json=door_payload)
    assert added.status_code == 200
    door = added.json()["doors"][0]
    assert door["attributes"]["width"] == pytest.approx(1.0)
    assert door["attributes"]["room_ids"] == [left_id, right_id]
    assert door["attributes"]["passability_attested"] is False
    attest = client.post("/api/object", headers=headers, json={
        **door_payload, "action": "update", "object_id": door["id"],
        "attributes": {"passability_attested": True}})
    assert attest.status_code == 200
    assert attest.json()["doors"][0]["attributes"]["passability_attested"] is True
    # Attribute-only update with identical geometry must not invalidate the door attestation.
    attribute_update = client.post("/api/object", headers=headers, json={
        "kind": "room", "action": "update", "object_id": left_id, "label": "Left renamed",
        "geometry": {"points": [[0, 0], [5, 0], [5, 4], [0, 4]],
                     "coordinate_frame": "source-native"},
        "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}})
    assert attribute_update.status_code == 200
    assert attribute_update.json()["doors"][0]["attributes"]["passability_attested"] is True
    # Changing shared geometry invalidates the affected door and clears stale result/readiness.
    geometry_update = client.post("/api/object", headers=headers, json={
        "kind": "room", "action": "update", "object_id": left_id, "label": "Left",
        "geometry": {"points": [[0, 0], [5, 0], [5, 4], [0, 3.5]],
                     "coordinate_frame": "source-native"},
        "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}})
    assert geometry_update.status_code == 200
    assert geometry_update.json()["doors"][0]["attributes"]["passability_attested"] is False
    assert geometry_update.json()["result"] is None
    assert geometry_update.json()["trace_confirmation"] is None
    assert geometry_update.json()["readiness"] is None
    # Re-attestation is explicit; new scale also clears attestation.
    assert client.post("/api/object", headers=headers, json={
        **door_payload, "action": "update", "object_id": door["id"],
        "attributes": {"passability_attested": True}}).json()["doors"][0]["attributes"]["passability_attested"] is True
    scaled = client.post("/api/scale", headers=headers,
                         json={"x1": 0, "y1": 0, "x2": 10, "y2": 0, "distance": 20,
                               "attested": True, "coordinate_frame": "source-native"})
    assert scaled.status_code == 200
    assert scaled.json()["doors"][0]["attributes"]["passability_attested"] is False
    assert scaled.json()["doors"][0]["attributes"]["width"] == pytest.approx(2.0)
    # Polygon obstacle stores exact source vertices; rectangle remains a rectangle.
    poly = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "label": "Poly",
        "geometry": {"points": [[1, 1], [3, 1], [2, 2.5]], "shape": "polygon",
                     "coordinate_frame": "source-native"}})
    assert poly.status_code == 200
    poly_state = poly.json()["obstacles"][0]
    assert poly_state["geometry"] == {"points": [[1, 1], [3, 1], [2, 2.5]], "holes": [],
                                      "shape": "polygon", "coordinate_frame": "source-native"}
    rect = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "label": "Rect",
        "geometry": {"x": 7, "y": 1, "w": 1, "h": 1, "shape": "rectangle",
                     "coordinate_frame": "source-native"}})
    assert rect.status_code == 200
    rect_state = rect.json()["obstacles"][1]
    assert rect_state["geometry"]["shape"] == "rectangle"
    assert (rect_state["geometry"]["x"], rect_state["geometry"]["y"]) == (7.0, 1.0)
    # Invalid/outside/self-intersecting polygons fail closed with HTTP 422.
    bad_room = client.post("/api/object", headers=headers, json={
        "kind": "room", "label": "Bad",
        "geometry": {"points": [[0, 0], [2, 2], [0, 2], [2, 0]],
                     "coordinate_frame": "source-native"}})
    assert bad_room.status_code == 422 and "самопересечение" in bad_room.json()["detail"]
    outside = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "label": "Outside",
        "geometry": {"points": [[-1, 1], [1, 1], [1, 2]], "shape": "polygon",
                     "coordinate_frame": "source-native"}})
    assert outside.status_code == 422
    bad_obstacle = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "label": "Bow",
        "geometry": {"points": [[1, 1], [3, 3], [1, 3], [3, 1]], "shape": "polygon",
                     "coordinate_frame": "source-native"}})
    assert bad_obstacle.status_code == 422
    # Obstacle polygon intersecting the door invalidates an explicit attestation.
    attest_again = client.post("/api/object", headers=headers, json={
        **door_payload, "action": "update", "object_id": door["id"],
        "attributes": {"passability_attested": True}})
    assert attest_again.json()["doors"][0]["attributes"]["passability_attested"] is True
    poly_crossing_door = client.post("/api/object", headers=headers, json={
        "kind": "obstacle", "action": "update", "object_id": poly_state["id"], "label": "Poly",
        "geometry": {"points": [[4, 2], [6, 2], [5, 1]], "shape": "polygon",
                     "coordinate_frame": "source-native"}})
    assert poly_crossing_door.status_code == 200
    assert poly_crossing_door.json()["doors"][0]["attributes"]["passability_attested"] is False
