"""Real browser smoke test; run with pytest and installed Playwright Chromium."""
from __future__ import annotations

import os
import socket
from io import BytesIO, StringIO
import subprocess
import sys
import time
import tempfile
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError, sync_playwright


PORT = int(os.environ.get("FIRE_PLANNER_BROWSER_PORT", "8877"))
BASE_URL = f"http://127.0.0.1:{PORT}"


def launch(root: Path, data_root: str):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith(("PYTHON", "VIRTUAL_ENV")):
            env.pop(key)
    env["FIRE_PLANNER_DATA_ROOT"] = data_root
    frozen = env.get("FIRE_PLANNER_FROZEN_EXE")
    if frozen:
        # The harness keeps Python; the frozen child does not inherit its
        # interpreter paths or a Python-bearing PATH.
        system_root = env.get("SystemRoot", r"C:\Windows")
        env["PATH"] = system_root + r"\System32;" + system_root
        command = [frozen, "--no-browser", "--port", str(PORT)]
    else:
        command = [sys.executable, "-m", "fire_planner.local.launcher", "--port", str(PORT)]
        env["PYTHONPATH"] = str(root / "src")
    return subprocess.Popen(command, cwd=root, env=env, stderr=subprocess.PIPE, text=True)


def wait_until_ready(proc):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"launcher exited before readiness: {proc.stderr.read() if proc.stderr else ''}")
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise AssertionError("launcher did not become ready within 10 seconds")


def test_project_editor_in_real_chromium():
    from reportlab.pdfgen import canvas
    import ezdxf
    root = Path(__file__).parents[2]
    data_root = tempfile.mkdtemp(prefix="fire-planner-browser-")
    pdf_path = Path(data_root) / "synthetic.pdf"
    pdf_stream = BytesIO(); pdf = canvas.Canvas(pdf_stream, pagesize=(200, 120)); pdf.rect(20, 20, 80, 50); pdf.save(); pdf_path.write_bytes(pdf_stream.getvalue())
    bad_path = Path(data_root) / "bad.pdf"; bad_path.write_bytes(b"not a pdf")
    dxf_path = Path(data_root) / "synthetic.dxf"
    doc = ezdxf.new("R2010"); doc.modelspace().add_line((0, 0), (100, 50)); text = StringIO(); doc.write(text); dxf_path.write_text(text.getvalue(), encoding="utf-8")
    proc = launch(root, data_root)
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except PlaywrightError as exc:
                pytest.skip(f"Chromium executable unavailable: {exc}")
            page = browser.new_page()
            page.goto(BASE_URL + "/")
            assert page.get_by_text("Планировщик огнетушителей").is_visible()
            page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(pdf_path))
            page.get_by_role("button", name="Импортировать preview").click()
            page.wait_for_selector("svg .source-rect")
            assert "pdf-page-top-left-points" in page.locator("#preview").inner_text()
            page.locator("#file").set_input_files(str(bad_path))
            page.get_by_role("button", name="Импортировать preview").click()
            page.get_by_role("button", name="Проверить готовность").click()
            assert "Последняя замена исходника отклонена" in page.locator("#status").inner_text()
            page.locator("#file").set_input_files(str(dxf_path))
            page.get_by_role("button", name="Импортировать preview").click()
            page.wait_for_selector("svg .source-line")
            assert "dxf-modelspace-native" in page.locator("#preview").inner_text()
            page.get_by_role("button", name="Рисовать комнату").click()
            page.locator("#plan").click(position={"x":100,"y":100})
            page.locator("#plan").click(position={"x":220,"y":180})
            page.wait_for_selector("svg .room")
            assert page.locator("svg .room").count() == 1
            page.get_by_role("button", name="Рисовать стену").click()
            page.locator("#plan").click(position={"x":250,"y":220})
            page.locator("#plan").click(position={"x":400,"y":220})
            assert page.locator("svg .wall").count() == 1
            page.get_by_role("button", name="Добавить дверь").click()
            page.locator("#plan").click(position={"x":450,"y":240})
            page.locator("#plan").click(position={"x":480,"y":260})
            page.get_by_role("button", name="Добавить препятствие").click()
            page.locator("#plan").click(position={"x":500,"y":260})
            page.locator("#plan").click(position={"x":540,"y":300})
            page.get_by_role("button", name="Сохранить", exact=True).click()
            assert "Сохранено" in page.locator("#status").inner_text()
            page.locator("#plan").click(position={"x":120,"y":120})
            page.locator("#category").fill("А")
            page.locator("#purpose").fill("Офис")
            page.locator("#fire").fill("А"); page.get_by_role("button", name="Сохранить атрибуты").click()
            page.locator("#plan").click(position={"x":600,"y":400}); page.locator("#plan").click(position={"x":650,"y":450})
            page.locator("#dist").fill("2"); page.get_by_role("button", name="Подтвердить две точки").click()
            page.get_by_role("button", name="Подтвердить текущий снимок").click()
            proc.terminate()
            proc.wait(timeout=10)
            proc = launch(root, data_root)
            wait_until_ready(proc)
            page.goto(BASE_URL + "/")
            page.locator("body[data-ready='true']").wait_for()
            page.get_by_role("button", name="Открыть сохранённый").click()
            page.wait_for_selector("svg .room")
            assert page.locator("svg .room").count() == 1
            page.get_by_role("button", name="Проверить готовность").click()
            assert "Расчёт BLOCKED" in page.locator("#status").inner_text()
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_exact_snapshot_placement(tmp_path):
    """Run unchanged against the application tree or the provisional staged-core overlay."""
    import hashlib
    import json
    import xml.etree.ElementTree as ET
    from html import unescape
    from reportlab.pdfgen import canvas

    root = Path(__file__).parents[2]
    manual_installed = (root / 'src/fire_planner/geometry/manual_trace.py').exists()
    pdf_path = tmp_path / 'synthetic.pdf'
    pdf = canvas.Canvas(str(pdf_path), pagesize=(200,120)); pdf.rect(20,30,120,70); pdf.save()
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(BASE_URL + '/'); page.locator("body[data-ready='true']").wait_for()
            page.locator('#file').set_input_files(str(pdf_path)); page.locator('#upload').click()
            page.wait_for_selector('.source-rect')
            plan = page.locator('#plan'); plan.scroll_into_view_if_needed(); box = plan.bounding_box()
            def point(x,y):
                plan.click(position={'x':x*box['width']/1000,'y':y*box['height']/600})
            page.locator('[data-mode=room]').click(); point(150,160); point(550,360)
            page.locator('.room').click(); page.locator('#category').fill('office'); page.locator('#purpose').fill('office'); page.locator('#fire').fill('A')
            page.locator('#attrs-save').click(); page.locator('#details').filter(has_text='office').wait_for()
            page.locator('[data-mode=calibrate]').click(); point(150,410); point(550,410)
            page.locator('#dist').fill('8'); page.locator('#scale').click(); page.locator('#status').filter(has_text='attested').wait_for()
            def settings():
                with page.expect_response('**/api/settings'): page.locator('#settings').click()
                page.locator('#status').filter(has_text='профиль сохранён').wait_for()
            def approve():
                page.locator('#reviewer').fill('Synthetic reviewer'); page.locator('#scope').fill('Only the displayed room; experimental')
                page.locator('#checklist input').check()
                with page.expect_response('**/api/trace') as resp: page.locator('#trace').click()
                assert resp.value.ok, resp.value.text()
            def calculate():
                with page.expect_response('**/api/run') as resp: page.locator('#run').click()
                return resp.value.json()
            def stale():
                for fmt in ('json','svg','html'): assert page.request.get(BASE_URL + '/api/export/'+fmt).status == 409
            settings()
            with page.expect_response('**/api/trace') as denied: page.locator('#trace').click()
            assert denied.value.status == 422
            approve(); result=calculate()
            if not manual_installed:
                if os.environ.get("FIRE_PLANNER_RELEASE_MODE") == "1":
                    pytest.fail("release browser acceptance requires the manual placement contract")
                assert result['status']=='blocked' and 'MANUAL_CLI_UNAVAILABLE' in str(result); stale(); return
            assert result['status']=='verified', result
            report=result['report']; assert result['verification']['valid'] and report['verification']['valid']
            assert result['verification']['issues']==[] and result['verification']['compliance_authorized'] is False
            assert report['routes'] and report['attributes_applied']==1 and report['scale']['state']=='CONFIRMED'
            assert report['source']['sha256']==hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            assert report['placement']['selected'] and not report['placement']['uncovered'] and not report['normative_compliance']
            for fmt in ('json','html','svg'):
                with page.expect_download() as downloaded: page.locator(f'a[href="/api/export/{fmt}"]').click()
                text=Path(downloaded.value.path()).read_text(encoding='utf-8')
                if fmt=='html': text=unescape(text.split('<pre>')[1].split('</pre>')[0])
                if fmt=='svg': text=ET.fromstring(text).find('{http://www.w3.org/2000/svg}metadata').text
                assert json.loads(text)==result
            settings(); stale(); approve(); assert calculate()['status']=='verified'
            page.locator('.room').click(); page.locator('#purpose').fill('archive'); page.locator('#attrs-save').click()
            page.locator('#details').filter(has_text='archive').wait_for(); stale(); approve(); assert calculate()['status']=='verified'
            with page.expect_response('**/api/source'): page.locator('#upload').click()
            stale()
    finally:
        proc.terminate(); proc.wait(timeout=10)
