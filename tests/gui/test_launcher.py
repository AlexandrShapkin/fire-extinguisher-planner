from pathlib import Path
from tempfile import mkdtemp
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from fastapi.testclient import TestClient
from fire_planner.local.launcher import ProjectState, _html_report, create_app


def test_gui_lifecycle_and_fail_closed():
    root = mkdtemp(prefix="fire-planner-test-")
    client = TestClient(create_app(Path(root)), base_url="http://127.0.0.1:8765")
    session = client.get('/api/session').json()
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
    assert client.get('/api/export/json').status_code == 409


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
    state = ProjectState(
        name="Проверка <плана>",
        source_sha256="a" * 64,
        source_revision=3,
        rooms=[{
            "id": "room:1",
            "label": "Офис <А>",
            "attributes": {"category": "office", "purpose": "archive", "fire_class": "A"},
        }],
        result={"fingerprint": "fingerprint"},
    )
    candidate_id = "candidate-550e8400-e29b-41d4-a716-446655440000"
    report = {
        "source": {"format": "pdf"},
        "placement": {"selected": [{"candidate_id": candidate_id, "room_id": "room:1", "x": 1.25, "y": 2.5}], "uncovered": []},
        "profile": {"profile_id": "experimental-A", "device_type": "extinguisher"},
        "parameters": {"spacing": 2.0, "max_distance": 30.0},
        "routes": [{"checked_segments": [[[0, 0], [1, 1], 2.0]]}],
        "limitations": ["sampled coverage only"],
        "scale": {"metres_per_unit": 1.0},
    }

    rendered = _html_report(state, {"fingerprint": "fingerprint"}, report)

    assert "ОТ-1" in rendered
    assert "Офис &lt;А&gt;" in rendered
    assert "огнетушитель" in rendered
    assert "Шаг размещения" in rendered and "2.000 м" in rendered
    assert candidate_id not in rendered
    assert "{&#x27;spacing&#x27;" not in rendered
    assert "суммарная длина проверенных сегментов маршрута" in rendered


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
        for fmt in ("json", "html", "svg"):
            assert client.get("/api/export/" + fmt).status_code == 409
