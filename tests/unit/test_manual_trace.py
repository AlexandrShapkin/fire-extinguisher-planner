import hashlib, json
from pathlib import Path
import pytest
import subprocess
import sys
import os
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.manual_trace import apply_manual_trace
from fixtures.pdf_factory import write_pdf

def make(tmp_path, unresolved=False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / "source.pdf"
    write_pdf(source, ("vector",))
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    trace = {"schema":"manual-trace-v1","source":{"sha256":source_sha,"format":"pdf","page":1,"layout":None,"coordinate_frame":"pdf-page-y-up","region_id":"left","bbox":[0,0,20,10],"revision":3},"rooms":[{"id":"room:left","shell":[[0,0],[10,0],[10,10],[0,10],[0,0]]},{"id":"room:right","shell":[[10,0],[20,0],[20,10],[10,10],[10,0]]}],"walls":[{"id":"wall:divider","spans":[[[10,0],[10,4]],[[10,6],[10,10]]]}],"doors":[{"id":"door:opening","gap_start":[10,4],"gap_end":[10,6],"width":2}],"obstacles":[{"id":"obstacle:box","bbox":[2,2,3,3]}],"unresolved_loops": [[[0,0],[1,0],[1,1],[0,0]]] if unresolved else [],"scale":{"start":[0,0],"end":[10,0],"true_length_m":10,"uniform_scale_attested":True}}
    tp=tmp_path/'trace.json'; tp.write_text(json.dumps(trace,separators=(',',':')))
    ids=['room:left','room:right','wall:divider','door:opening','obstacle:box']
    ap={"schema":"manual-trace-approval-v1","trace_sha256":hashlib.sha256(tp.read_bytes()).hexdigest(),"source_sha256":source_sha,"page":1,"layout":None,"coordinate_frame":"pdf-page-y-up","region_id":"left","bbox":[0,0,20,10],"revision":3,"reviewer":"pilot","date":"2026-12-06","scope_attestation":"experimental only","decisions":{i:'confirm' for i in ids}}
    apath=tmp_path/'approval.json'; apath.write_text(json.dumps(ap)); return tp,apath,source

def test_import_preserves_ids_and_scale(tmp_path):
    reviewed, scale, meta=apply_manual_trace(*make(tmp_path)[:2])
    assert tuple(reviewed.candidate_ids[0]) == ('room:left','room:right')
    assert reviewed.revision == 4 and scale.metres_per_unit == 1
    assert reviewed.confirmed_obstacle_ids == ('obstacle:box',)

def test_unresolved_remains_present(tmp_path):
    reviewed, _, _=apply_manual_trace(*make(tmp_path, True)[:2])
    assert reviewed.unresolved_loops

def test_binding_fails_closed(tmp_path):
    tp, ap, _ = make(tmp_path); data=json.loads(ap.read_text()); data['page']=2; ap.write_text(json.dumps(data))
    with pytest.raises(CadFailure) as err: apply_manual_trace(tp, ap)
    assert err.value.code == 'MANUAL_BINDING_MISMATCH'


def test_actual_source_identity_is_required_for_model_binding(tmp_path):
    trace, approval, source = make(tmp_path)
    other = tmp_path / "other.pdf"
    write_pdf(other, ("vector",))
    with pytest.raises(CadFailure) as err:
        from fire_planner.geometry.manual_trace import apply_manual_trace
        apply_manual_trace(trace, approval, source_path=other)
    assert err.value.code == "MANUAL_SOURCE_MISMATCH"


def test_source_sheet_and_metadata_are_verified(tmp_path):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    data["source"]["page"] = 999
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["page"] = 999
    approval.write_text(json.dumps(approval_data))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_SOURCE_SHEET_INVALID"
    trace, approval, source = make(tmp_path / "missing-frame")
    data = json.loads(trace.read_text())
    del data["source"]["coordinate_frame"]
    trace.write_text(json.dumps(data, separators=(",", ":")))
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval)
    assert err.value.code == "MANUAL_TRACE_INVALID"
    for page, layout in ((1, "Model"), (None, None)):
        trace, approval, _ = make(tmp_path / f"selector-{page}")
        data = json.loads(trace.read_text())
        data["source"]["page"] = page
        data["source"]["layout"] = layout
        trace.write_text(json.dumps(data, separators=(",", ":")))
        approval_data = json.loads(approval.read_text())
        approval_data["page"] = page
        approval_data["layout"] = layout
        approval.write_text(json.dumps(approval_data))
        _refresh_approval(trace, approval)
        with pytest.raises(CadFailure) as err:
            apply_manual_trace(trace, approval)
        assert err.value.code == "MANUAL_TRACE_INVALID"


def test_header_only_pdf_is_not_a_valid_source_sheet(tmp_path):
    trace, approval, source = make(tmp_path)
    source.write_bytes(b"%PDF-1.4\n")
    data = json.loads(trace.read_text())
    data["source"]["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["source_sha256"] = data["source"]["sha256"]
    approval_data["trace_sha256"] = hashlib.sha256(trace.read_bytes()).hexdigest()
    approval.write_text(json.dumps(approval_data))
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_SOURCE_INVALID"


def test_source_format_mismatch_and_single_trace_read(tmp_path, monkeypatch):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    data["source"]["format"] = "dxf"
    data["source"]["page"] = None
    data["source"]["layout"] = "Model"
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["page"] = None
    approval_data["layout"] = "Model"
    approval.write_text(json.dumps(approval_data))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_SOURCE_MISMATCH"
    trace, approval, source = make(tmp_path / "read-once")
    original = Path.read_bytes
    calls, opened = [], []
    def read_once(path):
        if path == trace:
            calls.append(path)
        value = original(path)
        return value
    monkeypatch.setattr(Path, "read_bytes", read_once)
    import fire_planner.geometry.manual_trace as importer
    original_open = importer.os.open
    def open_once(path, flags, *args, **kwargs):
        descriptor = original_open(path, flags, *args, **kwargs)
        if Path(path) == source:
            opened.append(path)
            if os.name != "nt":  # Windows cannot replace an open CRT file.
                replacement = source.with_name("replacement.pdf")
                write_pdf(replacement, ("vector",))
                os.replace(replacement, source)
            else:
                assert flags & os.O_BINARY
        return descriptor
    monkeypatch.setattr(importer.os, "open", open_once)
    apply_manual_trace(trace, approval, source_path=source)
    assert calls == [trace]
    assert opened == [source]


def test_continuous_wall_and_zero_gap_door_are_rejected(tmp_path):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    data["walls"][0]["spans"] = [[[10, 0], [10, 10]]]
    trace.write_text(json.dumps(data, separators=(",", ":")))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_DOOR_BLOCKED"
    trace, approval, source = make(tmp_path / "zero-gap")
    data = json.loads(trace.read_text())
    data["doors"][0]["gap_end"] = data["doors"][0]["gap_start"]
    trace.write_text(json.dumps(data, separators=(",", ":")))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_TRACE_INVALID"


def test_internal_wall_crossing_walkable_room_is_rejected(tmp_path):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    data["walls"].append({"id": "wall:internal", "spans": [[[5, 1], [5, 9]]]})
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["decisions"]["wall:internal"] = "confirm"
    approval.write_text(json.dumps(approval_data))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_WALL_INTERIOR_BLOCKING"


def test_tiny_source_wall_is_not_lost_to_source_tolerance(tmp_path):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    data["walls"].append({"id": "wall:tiny", "spans": [[[5, 5], [5 + 8e-10, 5]]]})
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["decisions"]["wall:tiny"] = "confirm"
    approval.write_text(json.dumps(approval_data))
    _refresh_approval(trace, approval)
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=source)
    assert err.value.code == "MANUAL_WALL_INTERIOR_BLOCKING"


def test_nonregular_source_fails_without_blocking(tmp_path):
    trace, approval, _ = make(tmp_path)
    fifo = tmp_path / "source.fifo"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo)
    else:
        fifo.mkdir()
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval, source_path=fifo)
    assert err.value.code == "MANUAL_SOURCE_INVALID"


def test_source_probe_receives_closed_binary_snapshot(tmp_path, monkeypatch):
    import fire_planner.geometry.manual_trace as importer
    trace, approval, source = make(tmp_path)
    original_probe = importer.probe
    original_bytes = source.read_bytes()
    snapshots = []

    def reopen(path):
        snapshots.append(path)
        assert path != source
        # A delete-on-close/open snapshot cannot be moved this way on Windows.
        moved = path.with_suffix(".moved")
        path.rename(moved)
        assert moved.read_bytes() == original_bytes
        moved.rename(path)
        return original_probe(path)

    monkeypatch.setattr(importer, "probe", reopen)
    apply_manual_trace(trace, approval, source_path=source)
    assert len(snapshots) == 1 and not snapshots[0].parent.exists()


@pytest.mark.parametrize("attestation,length,code", [
    (False, 10, "SCALE_NOT_CONFIRMED"),
    ("false", 10, "SCALE_NOT_CONFIRMED"),
    (True, True, "SCALE_NOT_CONFIRMED"),
    (True, 0, "SCALE_NOT_CONFIRMED"),
])
def test_scale_and_polygon_fail_closed(tmp_path, attestation, length, code):
    trace, approval, _ = make(tmp_path)
    data = json.loads(trace.read_text())
    data["scale"]["uniform_scale_attested"] = attestation
    data["scale"]["true_length_m"] = length
    trace.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval.read_text())
    approval_data["trace_sha256"] = hashlib.sha256(trace.read_bytes()).hexdigest()
    approval.write_text(json.dumps(approval_data))
    with pytest.raises(CadFailure) as err:
        apply_manual_trace(trace, approval)
    assert err.value.code == code


def _attrs(tmp_path):
    path = tmp_path / "attrs.json"
    path.write_text(json.dumps({
        "room:left": {"fire_classes": ["A"], "category": "office", "purpose": "office"},
        "room:right": {"fire_classes": ["A"], "category": "office", "purpose": "office"},
    }))
    return path


def _model(tmp_path, trace, approval, source):
    return subprocess.run(
        [sys.executable, "-m", "fire_planner", "model", str(source),
         "--trace", str(trace), "--trace-review", str(approval),
         "--attributes-json", str(_attrs(tmp_path))],
        capture_output=True, text=True, env={"PYTHONPATH": "src"}, check=False,
    )


def test_model_route_outside_domain_is_not_ready(tmp_path):
    trace, approval, source = make(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "model", str(source),
         "--trace", str(trace), "--trace-review", str(approval),
         "--attributes-json", str(_attrs(tmp_path)),
         "--route-from", "5,5", "--route-to", "25,5"],
        capture_output=True, text=True, env={"PYTHONPATH": "src"}, check=False,
    )
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == "model_partial"
    assert data["readiness"]["routing"] is False
    assert data["route"]["reachable"] is False


def test_standalone_validates_same_import_snapshot(tmp_path, monkeypatch, capsys):
    trace, approval, source = make(tmp_path)
    import fire_planner.cli.manual_trace_command as command
    original = command.apply_manual_trace
    calls = []
    def once(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(command, "apply_manual_trace", once)
    assert command.run_manual_trace(trace, approval, source) == 0
    output = json.loads(capsys.readouterr().out)
    assert len(calls) == 1
    assert output["readiness"]["geometry"] is True
    assert output["trace_sha256"]
    assert output["candidate_ids"][0] == ["room:left", "room:right"]


def _refresh_approval(trace, approval):
    data = json.loads(approval.read_text())
    data["trace_sha256"] = hashlib.sha256(trace.read_bytes()).hexdigest()
    approval.write_text(json.dumps(data))


def test_model_rejects_missing_source_and_unresolved_trace(tmp_path):
    trace, approval, source = make(tmp_path, True)
    result = _model(tmp_path, trace, approval, source)
    assert result.returncode == 2
    assert json.loads(result.stdout)["readiness"]["geometry"] is False
    missing = _model(tmp_path, trace, approval, tmp_path / "missing.pdf")
    assert missing.returncode == 1
    assert json.loads(missing.stderr)["code"] == "MANUAL_SOURCE_INVALID"


@pytest.mark.parametrize("mutation", ["polygon", "door"])
def test_model_rejects_invalid_polygon_or_mislocated_door(tmp_path, mutation):
    trace, approval, source = make(tmp_path)
    data = json.loads(trace.read_text())
    if mutation == "polygon":
        data["rooms"][0]["shell"] = [[0, 0], [10, 10], [10, 0], [0, 10], [0, 0]]
    else:
        data["doors"][0]["gap_start"] = [30, 4]
    trace.write_text(json.dumps(data, separators=(",", ":")))
    _refresh_approval(trace, approval)
    result = _model(tmp_path, trace, approval, source)
    assert result.returncode != 0
    if result.returncode == 2:
        assert json.loads(result.stdout)["readiness"]["geometry"] is False or \
            json.loads(result.stdout)["readiness"]["routing"] is False
    else:
        assert json.loads(result.stderr)["code"] == "MANUAL_TRACE_INVALID"


def test_existing_model_and_place_commands_use_trace(tmp_path):
    trace, approval, source = make(tmp_path)
    attrs = tmp_path / "attrs.json"
    attrs.write_text(json.dumps({
        "room:left": {"fire_classes": ["A"], "category": "office", "purpose": "office"},
        "room:right": {"fire_classes": ["A"], "category": "office", "purpose": "office"},
    }))
    env = {"PYTHONPATH": "src"}
    model = subprocess.run(
         [sys.executable, "-m", "fire_planner", "model", str(source),
         "--trace", str(trace), "--trace-review", str(approval),
         "--attributes-json", str(attrs)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert model.returncode == 0, model.stderr
    assert json.loads(model.stdout)["readiness"]["geometry"] is True
    place = subprocess.run(
         [sys.executable, "-m", "fire_planner", "place", str(source),
         "--trace", str(trace), "--trace-review", str(approval),
         "--attributes-json", str(attrs), "--spacing-m", "2"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert place.returncode == 0, place.stderr
    result = json.loads(place.stdout)
    assert result["report"]["normative_compliance"] is False
    assert result["report"]["source"]["trace_sha256"]


def _set_polygon_obstacle(trace_path, approval_path, source):
    data = json.loads(trace_path.read_text())
    data["obstacles"] = [{"id": "obstacle:poly", "shell": [[2, 2], [4, 2], [3, 4]]}]
    trace_path.write_text(json.dumps(data, separators=(",", ":")))
    approval_data = json.loads(approval_path.read_text())
    approval_data["decisions"] = {
        "room:left": "confirm", "room:right": "confirm",
        "wall:divider": "confirm", "door:opening": "confirm",
        "obstacle:poly": "confirm",
    }
    approval_path.write_text(json.dumps(approval_data))
    _refresh_approval(trace_path, approval_path)


def test_polygonal_obstacle_import_model_route_and_independent_verifier(tmp_path):
    from fire_planner.model.building import RoomAttributes, build_building_model
    from fire_planner.routing.graph import build_graph, domain_from_model
    from fire_planner.routing.routes import route
    from fire_planner.placement import (
        CandidatePosition, DeviceProfile, PlacementConstraints, PlacementSolution,
        ProtectedRegion, verify_placement,
    )
    trace, approval, source = make(tmp_path)
    _set_polygon_obstacle(trace, approval, source)
    reviewed, scale, metadata = apply_manual_trace(trace, approval, source_path=source)
    assert reviewed.confirmed_obstacle_ids == ("obstacle:poly",)
    model = build_building_model(
        reviewed, scale=scale, source_sha256=metadata["source"]["sha256"],
        attributes={"room:left": RoomAttributes(("A",), "office", "office"),
                    "room:right": RoomAttributes(("A",), "office", "office")})
    obstacle, = model.obstacles
    assert obstacle.loop_m == ((2, 2), (4, 2), (3, 4), (2, 2))
    assert obstacle.area_m2 == pytest.approx(2.0)
    graph, domain = build_graph(model), domain_from_model(model)
    direct = route(graph, domain, (1, 3), (5, 3))
    assert direct.reachable and direct.length_m > 4.0
    from shapely.geometry import LineString as SLineString, Polygon as SPolygon
    obstacle_poly = SPolygon(obstacle.loop_m)
    for a, b, _ in direct.checked_segments:
        interior = SLineString((a, b)).intersection(obstacle_poly).difference(obstacle_poly.boundary)
        assert interior.is_empty or interior.length <= 1e-9

    candidate = CandidatePosition("c", (1, 3), "room:left", True)
    region = ProtectedRegion("r", "room:left", ((5, 3),), True, "A")
    profile = DeviceProfile("p", "extinguisher", 5.0, 1.5, frozenset({"A"}), "1A")
    valid = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=model, profile=profile,
        candidates=(candidate,), protected=(region,),
        constraints=PlacementConstraints(max_mount_height_m=2.0))
    assert valid.valid
    witness = valid.evidence["regions"][0]["samples"][0]["witness"]
    assert witness["length_m"] == pytest.approx(direct.length_m)
    assert witness["length_m"] > 4.0
    assert witness["checked_segments"]
    tight = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=model,
        profile=DeviceProfile("p", "extinguisher", 4.0, 1.5, frozenset({"A"}), "1A"),
        candidates=(candidate,), protected=(region,),
        constraints=PlacementConstraints(max_mount_height_m=2.0))
    assert not tight.valid
    sample = tight.evidence["regions"][0]["samples"][0]
    assert sample["uncovered_reason"] == "OVER_LIMIT"
    assert sample["witness"] is None


def test_invalid_polygon_obstacle_is_rejected(tmp_path):
    for shell in ([[0, 0], [1, 1], [0, 1], [1, 0]], [[0, 0], [1, 0], [1, 0]]):
        trace, approval, source = make(tmp_path / f"bad-{len(shell)}")
        data = json.loads(trace.read_text())
        data["obstacles"] = [{"id": "obstacle:bad", "shell": shell}]
        trace.write_text(json.dumps(data, separators=(",", ":")))
        approval_data = json.loads(approval.read_text())
        approval_data["decisions"] = {
            "room:left": "confirm", "room:right": "confirm",
            "wall:divider": "confirm", "door:opening": "confirm",
            "obstacle:bad": "confirm",
        }
        approval.write_text(json.dumps(approval_data))
        _refresh_approval(trace, approval)
        with pytest.raises(CadFailure) as err:
            apply_manual_trace(trace, approval, source_path=source)
        assert err.value.code == "MANUAL_TRACE_INVALID"
