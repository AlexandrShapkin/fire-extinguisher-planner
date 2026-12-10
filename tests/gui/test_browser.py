"""Real browser smoke test; run with pytest and installed Playwright Chromium."""
from __future__ import annotations

import os
import json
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
EVIDENCE = Path(os.environ.get("FIRE_PLANNER_EVIDENCE_DIR", "/tmp/opencode/v0.1.1-evidence"))


def assert_in_view(locator):
    assert locator.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.left >= 0 && r.top >= 0
            && r.right <= innerWidth && r.bottom <= innerHeight;
    }"""), f"Outside viewport: {locator}"


def assert_workbench(page):
    plan = page.locator("#plan")
    assert_in_view(plan)
    box = plan.bounding_box()
    assert box["width"] >= 600 and box["height"] >= 380, box
    assert page.evaluate("scrollX === 0 && scrollY === 0")
    assert_in_view(page.locator("#source"))
    assert_in_view(page.locator("#active-tool"))


def click_plan(page, x, y, *, demo=False):
    """Use screen coordinates, without scrolling or bypassing hit testing."""
    assert_workbench(page)
    xy = page.locator("#viewport").evaluate("""(g, [x, y, demo]) => {
        const [u,v] = [x,y];
        if (demo) {
            const b = g.querySelector('#source').getBBox();
            x = b.x + x / 6 * b.width;
            y = b.y + (4 - y) / 4 * b.height;
        }
        const p = new DOMPoint(x, y).matrixTransform(g.getScreenCTM());
        if (!g.ownerSVGElement.contains(document.elementFromPoint(p.x, p.y)))
            throw Error('Plan point is not clickable');
        // Mouse click events use integral CSS pixels. For a requested boundary
        // click choose the nearest pixel *inside* the displayed source.
        return [demo && u===0 ? Math.ceil(p.x) : demo && u===6 ? Math.floor(p.x) : p.x,
                demo && v===0 ? Math.floor(p.y) : demo && v===4 ? Math.ceil(p.y) : p.y];
    }""", [x, y, demo])
    page.mouse.click(*xy)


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
    doc = ezdxf.new("R2010"); model = doc.modelspace(); model.add_line((0, 0), (100, 50))
    model.add_hatch().paths.add_polyline_path([(0,2),(2,0),(5,3),(3,5)], is_closed=True)
    model.add_text("<label>", dxfattribs={"insert":(20,20),"height":2})
    text = StringIO(); doc.write(text); dxf_path.write_text(text.getvalue(), encoding="utf-8")
    proc = launch(root, data_root)
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except PlaywrightError as exc:
                pytest.skip(f"Chromium executable unavailable: {exc}")
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/")
            assert page.get_by_text("Планировщик огнетушителей").is_visible()
            page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(pdf_path))
            page.get_by_role("button", name="Загрузить план").click()
            page.wait_for_selector("svg .source-raster")
            assert "План загружен" in page.locator("#preview").inner_text()
            page.locator("#file").set_input_files(str(bad_path))
            with page.expect_response("**/api/source") as rejected:
                page.get_by_role("button", name="Загрузить план").click()
            assert rejected.value.status == 422
            page.locator("#import-progress").filter(has_text="Ошибка импорта").wait_for()
            with page.expect_response("**/api/readiness") as readiness:
                page.get_by_role("button", name="Проверить готовность").click()
            assert readiness.value.status == 422
            page.locator("#status").filter(has_text="Последняя замена исходника отклонена").wait_for()
            assert "Последняя замена исходника отклонена" in page.locator("#status").inner_text()
            page.locator("#file").set_input_files(str(dxf_path))
            page.get_by_role("button", name="Загрузить план").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            assert page.locator("svg .source-line").count() > 0
            assert page.locator("#source text").text_content() == "<label>"
            polygon = page.locator("#source polygon").evaluate("el => Array.from(el.points,p=>[p.x,p.y])")
            assert len(polygon) == 5 and polygon[0] == polygon[-1]
            assert polygon[0][0] != polygon[1][0] and polygon[0][1] != polygon[1][1]
            assert "План загружен" in page.locator("#preview").inner_text()
            page.get_by_role("button", name="Рисовать комнату").click()
            def point(x, y):
                click_plan(page, x, y)
            point(100,100); point(220,100); point(220,180); point(100,180)
            page.locator("#close-room").click()
            page.wait_for_selector("svg .room", state="attached")
            assert page.locator("svg .room").count() == 1
            page.get_by_role("button", name="Рисовать стену").click()
            point(250,220); point(400,220)
            page.locator("svg .wall").wait_for(state="attached")
            assert page.locator("svg .wall").count() == 1
            page.get_by_role("button", name="Добавить дверь").click()
            point(450,240); point(480,260)
            page.get_by_role("button", name="Добавить препятствие").click()
            point(500,260); point(540,300)
            with page.expect_response("**/api/project/save") as saved:
                page.get_by_role("button", name="Сохранить", exact=True).click()
            assert saved.value.ok
            page.locator("#status").filter(has_text="Сохранено атомарно").wait_for()
            assert "Сохранено" in page.locator("#status").inner_text()
            point(120,120)
            page.locator("#category").fill("А")
            page.locator("#purpose").fill("Офис")
            page.locator("#fire").fill("А"); page.get_by_role("button", name="Сохранить атрибуты").click()
            page.get_by_role("button", name="Масштаб").click()
            point(600,400); point(650,450)
            page.locator("#dist").fill("2"); page.get_by_role("button", name="Подтвердить две точки").click()
            page.get_by_role("button", name="Подтвердить текущий снимок").click()
            proc.terminate()
            proc.wait(timeout=10)
            proc = launch(root, data_root)
            wait_until_ready(proc)
            page.goto(BASE_URL + "/")
            page.locator("body[data-ready='true']").wait_for()
            with page.expect_response("**/api/session") as reopened:
                page.get_by_role("button", name="Открыть сохранённый").click()
            assert reopened.value.ok
            page.wait_for_selector("svg .room")
            assert page.locator("svg .room").count() == 1
            page.get_by_role("button", name="Проверить готовность").click()
            assert page.locator("#run").is_disabled()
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
    pdf = canvas.Canvas(str(pdf_path), pagesize=(200,120)); pdf.showPage()
    pdf.addLiteral("q 0 0 5 5 re W n 10 10 m 90 90 l S Q")
    pdf.save()
    replacement_path = tmp_path / 'replacement.pdf'
    replacement_path.write_bytes(pdf_path.read_bytes())
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            evidence = EVIDENCE
            evidence.mkdir(parents=True, exist_ok=True)
            page.goto(BASE_URL + '/'); page.locator("body[data-ready='true']").wait_for()
            page.locator('#file').set_input_files(str(pdf_path))
            page.locator("#page").fill("2")
            page.locator("#region-w").fill("100"); page.locator("#upload").click()
            page.locator("#status").filter(has_text="Введите все четыре").wait_for()
            for k,v in (("x","0"),("y","0"),("h","100")): page.locator("#region-"+k).fill(v)
            page.locator('#upload').click()
            page.wait_for_selector('.source-raster')
            assert_pdf_crop(page, 2)
            assert page.locator("#source line").count() == 0
            page.locator("#diagnostic-vectors").check()
            assert page.locator("#source line").count() == 1
            page.locator("#diagnostic-vectors").uncheck()
            page.screenshot(path=str(evidence / "01-import.png"), full_page=False)
            def point(x,y):
                click_plan(page, x, y)
            page.locator('[data-mode=room]').click(); point(250,160); point(650,160); point(650,360); point(250,360); page.locator("#close-room").click()
            page.locator('.room').wait_for(state="attached")
            page.locator('.room').click(); page.locator('#category').fill('office'); page.locator('#purpose').fill('office'); page.locator('#fire').fill('A')
            page.locator('#attrs-save').click(); page.locator('details').click(); page.locator('#details').filter(has_text='office').wait_for()
            page.screenshot(path=str(evidence / "02-geometry-attributes.png"), full_page=False)
            page.locator('[data-mode=calibrate]').click(); point(250,410); point(650,410)
            page.locator('#dist').fill('8'); page.locator('#scale').click(); page.locator('#status').filter(has_text='attested').wait_for()
            page.screenshot(path=str(evidence / "03-scale.png"), full_page=False)
            def settings():
                with page.expect_response('**/api/settings'): page.locator('#settings').click()
                page.locator('#status').filter(has_text='Профиль сохранён').wait_for()
            def approve():
                page.locator('#reviewer').fill('Synthetic reviewer'); page.locator('#scope').fill('Only the displayed room; experimental')
                page.locator('#checklist input').check()
                with page.expect_response('**/api/readiness') as ready: page.locator('#readiness').click()
                assert ready.value.json()['status']=='ready', ready.value.text()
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
            page.screenshot(path=str(evidence / "04-results.png"), full_page=False)
            for fmt in ('json','html','svg'):
                with page.expect_download() as downloaded: page.locator(f'a[href="/api/export/{fmt}"]').click()
                text=Path(downloaded.value.path()).read_text(encoding='utf-8')
                if fmt=='json':
                    assert json.loads(text)==result
                elif fmt=='html':
                    assert '<pre>' not in text and 'Исследовательский отчёт по размещению' in text
                    assert all(fragment in text for fragment in ('Помещения и атрибуты', 'experimental-A', 'Позиции:', 'Ограничения', 'Исходный план'))
                    assert result['fingerprint'] in text and report['source']['sha256'] in text
                    report_page = browser.new_page(viewport={"width": 1280, "height": 720})
                    report_page.set_content(text)
                    assert report_page.get_by_role('heading', name='Исследовательский отчёт по размещению').is_visible()
                    assert report_page.locator('table').is_visible() and report_page.locator('svg').is_visible()
                    assert report_page.locator('text=Позиции:').is_visible()
                    assert report_page.locator('svg image').count() == 1
                    assert report_page.locator('svg .source').count() == 0
                    report_page.close()
                else:
                    root_svg = ET.fromstring(text)
                    assert root_svg.attrib['data-fingerprint'] == result['fingerprint']
                    assert root_svg.attrib['data-source-sha256'] == report['source']['sha256']
                    assert root_svg.find('.//{http://www.w3.org/2000/svg}circle') is not None
                    assert root_svg.find('.//{http://www.w3.org/2000/svg}line') is not None
            settings(); stale(); approve(); assert calculate()['status']=='verified'
            page.locator('.room').click(); page.locator('#purpose').fill('archive'); page.locator('#attrs-save').click()
            page.locator('#details').filter(has_text='archive').wait_for(); stale(); approve(); assert calculate()['status']=='verified'
            page.locator("#file").set_input_files(str(replacement_path))
            page.locator("#region-h").fill("")
            with page.expect_response('**/api/source') as rejected:
                page.locator('#upload').click()
            assert rejected.value.status == 422
            assert "Введите все четыре координаты" in page.locator("#status").inner_text()
            assert page.locator("#result-overlay").locator("circle").count() == 0
            stale()
    finally:
        proc.terminate(); proc.wait(timeout=10)


@pytest.mark.parametrize("viewport", [(1280, 720), (1366, 768)])
def test_packaged_demo_dxf_is_visible_at_supported_viewports(tmp_path, viewport):
    """Use the public packaged demo, not a fabricated drawing, for viewport smoke."""
    root = Path(__file__).parents[2]
    source = root / "packaging/windows/demo/demo-building.dxf"
    assert source.is_file()
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": viewport[0], "height": viewport[1]})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            assert page.locator("svg .source-line").count() > 0
            plan = page.locator("#plan")
            box = plan.bounding_box()
            assert box and box["width"] > 0 and box["height"] > 0
            page.locator("#fit").click()
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            def snapshot(stage, control):
                assert_workbench(page)
                el = page.locator(control)
                assert_in_view(el)
                assert el.evaluate("""el => {
                    const r = el.getBoundingClientRect();
                    return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                }"""), control
                page.screenshot(path=str(EVIDENCE / f"demo-{viewport[0]}-{stage}.png"), full_page=False)
            snapshot("01-import", "#fit")
            page.locator("#zoom-out").click()
            source_before = page.locator("#source").bounding_box()
            cx = source_before["x"] + source_before["width"]/2
            cy = source_before["y"] + source_before["height"]/2
            page.mouse.move(cx, cy); page.mouse.down(button="middle")
            page.mouse.move(cx+25, cy+15); page.mouse.up(button="middle")
            source_after = page.locator("#source").bounding_box()
            assert source_after["x"]-source_before["x"] == pytest.approx(25, abs=1)
            page.get_by_role("button", name="Масштаб").click()
            # Device clicks derived from the displayed demo's four source lines.
            def point(x, y):
                click_plan(page, x, y, demo=True)
            def draw(kind, coords):
                page.locator(f'[data-mode={kind}]').click()
                for xy in coords: point(*xy)
                if kind=='room': page.locator('#close-room').click()
            def attrs(name):
                for field,value in [('room-name',name),('category','office'),('purpose','office'),('fire','A')]: page.locator('#'+field).fill(value)
                page.locator('#attrs-save').click()
                page.locator('#status').filter(has_text='Атрибуты помещения сохранены').wait_for()
            point(-.05,2); page.locator('#status').filter(has_text='за пределами').wait_for()
            point(0,0); point(6,0); page.locator('#dist').fill('6'); page.locator('#scale').click()
            page.locator('#status').filter(has_text='attested').wait_for()
            snapshot("02-scale", "#scale")
            page.locator("#zoom-in").click(); page.locator("#fit").click()
            page.locator('[data-mode=room]').click(); point(-.05,2)
            page.locator('#status').filter(has_text='за пределами').wait_for()
            draw('room',[(0,0),(3,4),(0,4),(3,0)])
            page.locator('#status').filter(has_text='самопересечение').wait_for(); page.locator('#cancel-drawing').click()
            draw('room',[(0,0),(3,0),(3,4),(1,4),(0,3)]); attrs('Офис')
            snapshot("03-attributes", "#attrs-save")
            room_id = page.locator(".room").get_attribute("data-id")
            page.locator("#redraw").click()
            for xy in [(0,0),(3,0),(3,4),(1,4),(0,2.8)]: point(*xy)
            page.locator("#close-room").click()
            page.locator("#status").filter(has_text="Сохранено:").wait_for()
            assert page.locator(".room").get_attribute("data-id") == room_id
            assert page.locator("#room-name").input_value() == "Офис"
            draw('room',[(3,0),(6,0),(6,4),(3,4)]); attrs('Архив')
            draw('door',[(1,1),(1,2)]); page.locator('#status').filter(has_text='общей границей').wait_for()
            snapshot("04-invalid-door", "#active-tool")
            draw('door',[(3,1),(4,2)]); page.locator('#status').filter(has_text='общей границей').wait_for()
            draw('wall',[(3,0),(3,4)]); page.locator('.wall').wait_for(state='attached')
            draw('door',[(3,1),(3,2)]); page.locator('#status').filter(has_text='перекрыта').wait_for()
            page.locator('#undo').click(); page.locator('.wall').wait_for(state='detached')
            draw('door',[(3,1),(3,2)]); page.locator('.door').wait_for(state='attached')
            assert not page.locator('#door-passability').is_checked()
            assert 0.96<float(page.locator('#door-width').input_value())<1.04
            page.locator('#settings').click(); page.locator('#status').filter(has_text='Профиль сохранён').wait_for()
            page.locator('#reviewer').fill('Оператор'); page.locator('#scope').fill('Два помещения и проём')
            def ready():
                for c in page.locator('#checklist input').all(): c.check()
                with page.expect_response('**/api/readiness') as res: page.locator('#readiness').click()
                return res.value.json()
            assert 'проходимость' in str(ready()); assert page.locator('#run').is_disabled()
            page.locator('#door-passability').check(); page.locator('#door-save').click()
            page.locator('#status').filter(has_text='Проходимость сохранена').wait_for()
            snapshot("05-door-review", "#door-save")
            draw('calibrate',[(0,0),(6,0)]); page.locator('#scale').click()
            page.locator('#status').filter(has_text='attested').wait_for()
            assert not page.locator('#door-passability').is_checked()
            page.locator('#door-save').click()
            page.locator('#status').filter(has_text='Проходимость сохранена').wait_for()
            assert 'проходимость' in str(ready()) and page.locator('#run').is_disabled()
            page.locator('#door-passability').check(); page.locator('#door-save').click()
            page.locator('#status').filter(has_text='Проходимость сохранена').wait_for()
            r=ready(); assert r['status']=='ready',r
            snapshot("06-readiness", "#readiness")
            assert len(r['portals'])==1 and r['portals'][0]['traversable'] and len(r['room_links'])==4
            page.locator('#trace').click(); page.locator('#status').filter(has_text='явно подтверждён').wait_for()
            snapshot("07-confirmation", "#trace")
            with page.expect_response('**/api/run') as res: page.locator('#run').click()
            assert res.value.json()['status']=='verified',res.value.text()
            page.locator('#result-overlay circle').first.wait_for()
            assert page.locator('#result-overlay line').count() > 0
            snapshot("08-calculation", "#run")
            with page.expect_download() as downloaded: page.locator('a[href="/api/export/html"]').click()
            snapshot("09-export", 'a[href="/api/export/html"]')
            report_page = browser.new_page(viewport=page.viewport_size)
            report_page.set_content(Path(downloaded.value.path()).read_text(encoding="utf-8"))
            assert_in_view(report_page.locator("svg"))
            assert_in_view(report_page.locator("svg circle.selected").first)
            assert report_page.locator("svg .source").count() and report_page.locator("svg .checked-route").count()
            assert report_page.get_by_role("cell", name="Архив").is_visible()
            report_page.screenshot(path=str(EVIDENCE / f"demo-{viewport[0]}-10-report.png"), full_page=False)
            report_page.close()
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(EVIDENCE / f'demo-dxf-{viewport[0]}.png'), full_page=False)
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def assert_pdf_crop(page, page_number):
    pv = json.loads(page.locator("#details").text_content())["source_preview"]
    assert pv["page"] == page_number and pv["region"] == {"x":0,"y":0,"w":100,"h":100}
    assert pv["width"] == pv["height"] == 100
    image = page.locator("#source image")
    assert float(image.get_attribute("width")) == float(image.get_attribute("height")) == 536


def test_private_pdf_import_acceptance(tmp_path):
    """Run only with an operator-supplied private PDF and expected digest."""
    import hashlib

    source_value = os.environ.get("FIRE_PLANNER_PRIVATE_PDF")
    expected = os.environ.get("FIRE_PLANNER_PRIVATE_PDF_SHA256")
    if not source_value:
        pytest.skip("BLOCKED: FIRE_PLANNER_PRIVATE_PDF is not supplied")
    if not expected:
        pytest.skip("BLOCKED: FIRE_PLANNER_PRIVATE_PDF_SHA256 is not supplied")
    source = Path(source_value).expanduser().resolve()
    if not source.is_file():
        pytest.skip("BLOCKED: private PDF input does not exist")
    actual = hashlib.sha256(source.read_bytes()).hexdigest()
    if actual != expected.lower():
        pytest.fail("BLOCKED: private PDF SHA-256 does not match the operator assertion")

    root = Path(__file__).parents[2]
    evidence = Path(os.environ.get(
        "FIRE_PLANNER_PRIVATE_EVIDENCE_DIR",
        str(Path.home() / "data/private/derived/usability-v0.1.1"),
    ))
    evidence.mkdir(parents=True, exist_ok=True)
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/")
            page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#page").fill("999")
            page.locator("#upload").click()
            page.locator("#import-progress").filter(has_text="Ошибка импорта").wait_for()
            assert "Ошибка импорта" in page.locator("#import-progress").inner_text()
            page.locator("#page").fill("1")
            page.locator("#region-x").fill("0")
            page.locator("#region-y").fill("0")
            page.locator("#region-w").fill("100")
            page.locator("#region-h").fill("100")
            page.locator("#upload").click()
            page.locator("#import-progress").filter(has_text="План загружен").wait_for()
            page.locator("svg #source image").wait_for(state="attached")
            assert_pdf_crop(page, 1)
            preview = page.locator("#preview").inner_text()
            assert "План загружен" in preview
            assert "ревизия" in preview and "PDF" in preview
            page.locator("#fit").click()
            assert_in_view(page.locator("#source"))
            page.screenshot(path=str(evidence / "private-pdf-import.png"), full_page=False)
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_private_dxf_import_acceptance(tmp_path):
    """Run when the operator supplies the expected private DXF artifact."""
    import hashlib

    source_value = os.environ.get("FIRE_PLANNER_PRIVATE_DXF")
    expected = os.environ.get("FIRE_PLANNER_PRIVATE_DXF_SHA256")
    if not source_value:
        pytest.skip("BLOCKED: FIRE_PLANNER_PRIVATE_DXF is not supplied")
    if not expected:
        pytest.skip("BLOCKED: FIRE_PLANNER_PRIVATE_DXF_SHA256 is not supplied")
    source = Path(source_value).expanduser().resolve()
    if not source.is_file():
        pytest.skip("BLOCKED: private DXF input does not exist")
    actual = hashlib.sha256(source.read_bytes()).hexdigest()
    if actual != expected.lower():
        pytest.fail("BLOCKED: private DXF SHA-256 does not match the operator assertion")

    root = Path(__file__).parents[2]
    evidence = Path(os.environ.get(
        "FIRE_PLANNER_PRIVATE_EVIDENCE_DIR",
        str(Path.home() / "data/private/derived/usability-v0.1.1"),
    ))
    evidence.mkdir(parents=True, exist_ok=True)
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/")
            page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("#import-progress").filter(has_text="План загружен").wait_for()
            page.locator("svg #source line").first.wait_for(state="attached")
            assert page.locator("#preview").inner_text().startswith("План загружен")
            page.locator("#fit").click()
            assert_in_view(page.locator("#source"))
            page.screenshot(path=str(evidence / "private-dxf-import.png"), full_page=False)
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)
