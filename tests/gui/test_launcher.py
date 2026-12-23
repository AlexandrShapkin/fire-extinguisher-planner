from pathlib import Path
from tempfile import mkdtemp
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from fastapi.testclient import TestClient
from fire_planner.local.launcher import ProjectState, _html_report, _source_svg, create_app


def test_gui_lifecycle_and_fail_closed():
    root = mkdtemp(prefix="fire-planner-test-")
    client = TestClient(create_app(Path(root)), base_url="http://127.0.0.1:8765")
    session = client.get('/api/session').json()
    assert session['runtime'] == 'source'
    h = {'x-gui-nonce': session['nonce']}
    page = client.get('/')
    assert page.status_code == 200
    assert '/assets/app.js' in page.text
    assert client.get('/assets/styles.css').status_code == 200
    assert client.get('/assets/app.js').status_code == 200
    assert client.post('/api/run', headers=h).json()['status'] == 'not_ready'
    import ezdxf
    from io import StringIO
    doc = ezdxf.new('R2010'); doc.modelspace().add_line((0, 0), (10, 10)); stream = StringIO(); doc.write(stream); dxf = stream.getvalue()
    source_response = client.post('/api/source', headers=h, json={'filename':'plan.dxf','content':dxf})
    assert source_response.status_code == 200
    assert (Path(root) / 'sources' / source_response.json()['source_sha256']).read_bytes() == dxf.encode()
    assert source_response.json()['preview']['status'] == 'rendered'
    failed = client.post('/api/source', headers=h, json={'filename':'bad.pdf','content_b64':'bm90IGEgcGRm'})
    assert failed.status_code == 422
    assert client.post('/api/run', headers=h).json()['status'] == 'not_ready'
    assert client.post('/api/scale', headers=h, json={'x1':0,'y1':0,'x2':10,'y2':0,'distance':2,'attested':False}).status_code == 422
    client.post('/api/scale', headers=h, json={'x1':0,'y1':0,'x2':10,'y2':0,'distance':2,'attested':True})
    client.post('/api/trace', headers=h, json={'confirmed':True,'digest':'manual-trace-v1'})
    client.post('/api/object', headers=h, json={'kind':'room','geometry':{'x':1,'y':1,'w':2,'h':2}})
    result = client.post('/api/run', headers=h).json()
    assert result['status'] == 'not_ready'
    for fmt in ('json', 'html', 'svg', 'docx', 'pdf'):
        assert client.get('/api/export/' + fmt).status_code == 409
    assert client.get('/api/export/unknown').status_code == 404


def test_write_requires_nonce():
    root = mkdtemp(prefix="fire-planner-test-")
    client = TestClient(create_app(Path(root)), base_url="http://127.0.0.1:8765")
    assert client.post('/api/project', json={'name':'x'}).status_code == 403


def test_originless_foreign_host_is_rejected_for_reads():
    root = mkdtemp(prefix="fire-planner-test-")
    client = TestClient(create_app(Path(root), host="127.0.0.1", port=9876))
    for path in ("/api/session", "/api/export/json"):
        for host in ("127.0.0.1:9877", "external.invalid", "localhost:9876"):
            assert client.get(path, headers={"host": host}).status_code == 400


def test_origin_must_match_bound_authority_even_with_nonce(tmp_path):
    base = "http://127.0.0.1:9876"
    client = TestClient(create_app(tmp_path, host="127.0.0.1", port=9876), base_url=base)
    headers = {"x-gui-nonce": client.get("/api/session").json()["nonce"]}
    for origin in ("http://127.0.0.1:9877", "http://localhost:9876", "https://127.0.0.1:9876", "null", ""):
            assert client.post("/api/project", json={}, headers={**headers, "origin": origin}).status_code == 403
    assert client.post("/api/project", json={}, headers={**headers, "origin": base}).status_code == 200


def test_html_report_uses_human_labels_without_machine_candidate_or_raw_parameters():
    source_sha = "a" * 64
    trace_sha = "d" * 64
    report_id = "b" * 64
    evidence_id = "c" * 64
    candidate_id = "candidate-550e8400-e29b-41d4-a716-446655440000"
    state = ProjectState(
        name="Проверка <плана>",
        source_sha256=source_sha,
        source_revision=3,
        source_preview={
            "format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
            "coordinate_system": "top-left-display", "width": 10, "height": 10,
            "region": {"x": 0, "y": 0, "w": 10, "h": 10},
            "primitives": [], "omissions": [], "truncated": False,
            "source_sha256": source_sha,
        },
        scale={"x1": 0, "y1": 0, "x2": 10, "y2": 0, "distance": 10,
               "attested": True, "coordinate_frame": "source-native"},
        rooms=[{
            "id": "1",
            "label": "Офис <А>",
            "attributes": {"category": "office", "purpose": "archive", "fire_class": "A"},
        }],
        trace_confirmation={"approval": {
            "source_sha256": source_sha, "trace_sha256": trace_sha,
            "reviewer": "Оператор", "date": "2026-12-16",
            "scope_attestation": "Один офис, синтетический тест",
            "decisions": {"room:1": "confirm"}, "revision": 3,
        }},
        settings_revision=1,
    )
    result = {
        "status": "verified", "fingerprint": "fingerprint", "report_id": report_id,
        "evidence_id": evidence_id,
        "verification": {"valid": True, "issues": [], "compliance_authorized": False},
    }
    witness = {
        "candidate_id": candidate_id,
        "selected_room_id": "room:1",
        "length_m": 2.0,
        "checked_segments": [[[0, 0], [2, 0], 2.0]],
    }
    report = {
        "report_id": report_id,
        "source": {"format": "pdf", "sha256": source_sha, "trace_sha256": trace_sha},
        "verification": {"valid": True, "issues": []},
        "sampled_coverage": True, "experimental_placement": True,
        "normative_compliance": False,
        "placement": {"selected": [{"candidate_id": candidate_id, "room_id": "room:1", "x": 1.25, "y": 2.5}], "uncovered": [], "objective": 1, "optimality": "exact"},
        "profile": {"profile_id": "experimental-A", "device_type": "extinguisher", "mode": "experimental"},
        "parameters": {"spacing": 2.0, "max_distance": 30.0},
        "rules": None,
        "routes": [{"selected": candidate_id, "region": "room:1:R", "room_id": "room:1",
                    "sample_id": "room:1:R:S0000", "length_m": 2.0, "checked_segments": [[[0, 0], [2, 0], 2.0]]}],
        "evidence": {
            "schema_version": "coverage-evidence-v1", "verification_valid": True,
            "evidence_id": evidence_id,
            "counts": {"regions": 1, "required_samples": 1, "covered_samples": 1,
                       "uncovered_samples": 0, "occupied_samples": 0,
                       "missing_regions": 0, "all_occupied_regions": 0},
            "limits": {"profile_id": "experimental-A", "profile_device_type": "extinguisher",
                       "profile_rank": "1A", "profile_provenance": "experimental",
                       "profile_fire_classes": ["A"], "profile_max_distance_m": 30.0,
                       "profile_max_mount_height_m": 1.5,
                       "effective_distance_limit_m": 30.0, "effective_max_mount_height_m": 1.5,
                       "sampled_coverage": True, "whole_area_proof": False,
                       "normative_compliance": False},
            "selected_devices": [{"candidate_id": candidate_id, "room_id": "room:1",
                                  "x": 1.25, "y": 2.5, "verified_eligible": True,
                                  "constraints": ["max_distance"], "mount_height_m": 1.1,
                                  "device_type": "extinguisher", "rank": "1A",
                                  "profile_id": "experimental-A", "provenance": "experimental",
                                  "effective_distance_limit_m": 30.0,
                                  "max_checked_qualifying_distance_m": 2.0}],
            "regions": [{
                "region_id": "room:1:R", "room_id": "room:1", "sampling_state": "sampled",
                "required_count": 1, "covered_count": 1, "uncovered_count": 0,
                "occupied_count": 0, "missing_evidence": False, "no_walkable_samples": False,
                "samples": [{"sample_id": "room:1:R:S0000", "region_id": "room:1:R",
                             "room_id": "room:1", "x": 1.0, "y": 1.0, "status": "covered",
                             "witness": witness, "uncovered_reason": None,
                             "closest_checked_length_m": None}],
                "occupied_samples": [],
            }],
            "critical_route": {"sample_id": "room:1:R:S0000", "region_id": "room:1:R",
                               "room_id": "room:1", "candidate_id": candidate_id,
                               "selected_room_id": "room:1", "length_m": 2.0,
                               "checked_segments": [[[0, 0], [2, 0], 2.0]]},
            "maximum_checked_qualifying_distance_m": 2.0,
        },
        "limitations": ["sampled coverage only"],
        "scale": {"metres_per_unit": 1.0, "state": "CONFIRMED"},
        "constraints": {"applied": [], "contributors": [], "verified": [], "experimental": [], "rejected": [], "deduplicated": []},
        "attributes_applied": 1,
    }
    state.result = result
    rendered = _html_report(state, result, report)

    assert "ОТ-1" in rendered
    assert "Офис &lt;А&gt;" in rendered
    assert "Помещение не подтверждено" not in rendered
    assert "огнетушитель" in rendered
    assert "Шаг размещения" in rendered and "2.000 м" in rendered
    assert candidate_id not in rendered
    assert "{&#x27;spacing&#x27;" not in rendered
    assert "суммарная длина проверенных сегментов маршрута" not in rendered
    assert "Максимальная проверенная квалифицирующая дистанция" in rendered
    assert "критический маршрут" in rendered.lower()


def test_source_svg_uses_verifier_evidence_routes_instead_of_legacy_routes():
    state = ProjectState(
        name="x",
        source_preview={"format": "dxf", "width": 10, "height": 10, "primitives": []},
        result={"fingerprint": "fp"},
    )
    report = {
        "source": {"bbox": [0, 0, 10, 10], "sha256": "a" * 64},
        "scale": {"metres_per_unit": 1.0},
        "placement": {"selected": []},
        "routes": [{"checked_segments": [[[1, 1], [9, 9], 9.0]]}],
        "evidence": {"regions": [{"region_id": "r", "room_id": "1", "samples": [{
            "sample_id": "r:S0000", "room_id": "1", "status": "covered",
            "witness": {"candidate_id": "c", "selected_room_id": "1", "length_m": 1.414,
                        "checked_segments": [[[1, 1], [2, 2], 1.414]]},
        }]}]},
    }
    svg = _source_svg(state, report)
    assert svg.count('class="checked-route"') == 1
    assert 'data-sample-id="r:S0000"' in svg
    assert 'y1="8"' not in svg


def test_adapter_requires_verified_complete_evidence(tmp_path, monkeypatch):
    import hashlib
    import json
    from fire_planner.local import adapter

    original = b"synthetic"
    source = tmp_path / hashlib.sha256(original).hexdigest()
    source.write_bytes(original)
    digest = source.name
    trace = "{}"
    trace_digest = hashlib.sha256(trace.encode()).hexdigest()
    confirmation = {
        "approval": {"source_sha256": digest, "trace_sha256": trace_digest},
        "trace": trace, "attributes": {}, "profile": {}, "draft_fingerprint": "fingerprint",
    }
    monkeypatch.setattr(adapter, "manual_available", lambda: True)
    base = {
        "status": "placement_valid",
        "verification": {"valid": True, "issues": [], "compliance_authorized": False},
        "report": {
            "verification": {"valid": True, "issues": []},
            "placement": {"selected": [{"candidate_id": "c"}], "uncovered": []},
            "sampled_coverage": True, "experimental_placement": True,
            "profile": {"profile_id": "experimental-A"}, "scale": {"state": "CONFIRMED"},
            "attributes_applied": 0, "normative_compliance": False,
            "source": {"sha256": digest, "trace_sha256": trace_digest},
        },
    }
    class Completed:
        returncode = 0
        stderr = ""
        def __init__(self, payload):
            self.stdout = json.dumps(payload)
    monkeypatch.setattr(adapter.subprocess, "run", lambda *a, **k: Completed(base))
    with pytest.raises(RuntimeError, match="PLACEMENT_UNVERIFIED"):
        adapter.execute(confirmation, source)

    invalid = json.loads(json.dumps(base))
    invalid["report"]["evidence"] = {
        "verification_valid": False,
        "counts": {"required_samples": 1, "covered_samples": 0, "uncovered_samples": 1},
    }
    monkeypatch.setattr(adapter.subprocess, "run", lambda *a, **k: Completed(invalid))
    with pytest.raises(RuntimeError, match="PLACEMENT_UNVERIFIED"):
        adapter.execute(confirmation, source)


@pytest.mark.parametrize("later", ["invalid_json", "invalid_preview", "project_switch", "reopen"])
def test_late_preview_cannot_commit_after_newer_admission(tmp_path, monkeypatch, later):
    entered, release = Event(), Event()

    def preview(data, *_):
        if data == b"B":
            raise ValueError("B отклонён")
        entered.set()
        assert release.wait(5)
        return {"format": "pdf"}

    monkeypatch.setattr("fire_planner.local.launcher.build_preview", preview)
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1:8765") as client, ThreadPoolExecutor(max_workers=1) as pool:
        h = {"x-gui-nonce": client.get("/api/session").json()["nonce"]}
        a = pool.submit(client.post, "/api/source", headers=h, json={"filename":"a.pdf","content":"A"})
        try:
            assert entered.wait(5)
            if later == "invalid_json":
                assert client.post("/api/source", headers=h, content=b"{").status_code == 422
            elif later == "invalid_preview":
                assert client.post("/api/source", headers=h, json={"filename":"b.pdf","content":"B"}).status_code == 422
            elif later == "project_switch":
                assert client.post("/api/project", headers=h, json={"name":"B"}).status_code == 200
            else:
                assert client.post("/api/project/reopen", headers=h).status_code == 200
            state = client.get("/api/session").json()["state"]
        finally:
            release.set()
        assert a.result(timeout=5).status_code == 409
        assert client.get("/api/session").json()["state"] == state
        assert state["source_sha256"] is None and state["result"] is None
        if later == "invalid_preview":
            assert state["source_error"] == "B отклонён"
        for fmt in ("json", "html", "svg", "docx", "pdf"):
            assert client.get("/api/export/" + fmt).status_code == 409
