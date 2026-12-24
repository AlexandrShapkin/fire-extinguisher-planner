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


def assert_points(actual, expected, *, abs_tol=1e-6):
    assert len(actual) == len(expected), (actual, expected)
    for point, target in zip(actual, expected):
        assert point == pytest.approx(target, abs=abs_tol), (actual, expected)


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
    cwd = str(Path(frozen).parent) if frozen else str(root)
    return subprocess.Popen(command, cwd=cwd, env=env, stderr=subprocess.PIPE, text=True)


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


def test_packaged_runtime_proof_uses_frozen_executable():
    root = Path(__file__).parents[2]
    frozen = os.environ.get("FIRE_PLANNER_FROZEN_EXE")
    required = (os.environ.get("FIRE_PLANNER_RELEASE_MODE") == "1" or
                os.environ.get("FIRE_PLANNER_REQUIRE_FROZEN") == "1")
    if not frozen:
        if required:
            pytest.fail("RELEASE_MODE/REQUIRE_FROZEN requires FIRE_PLANNER_FROZEN_EXE")
        pytest.skip("source-tree run: packaged frozen proof applies when FIRE_PLANNER_FROZEN_EXE is set")
    assert Path(frozen).is_file(), frozen
    data_root = tempfile.mkdtemp(prefix="fire-planner-frozen-proof-")
    proc = launch(root, data_root)
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/")
            page.locator("body[data-ready='true']").wait_for()
            session = page.evaluate("fetch('/api/session').then(r => r.json())")
            expected_version = "gui-v" + (root / "packaging/windows/VERSION.txt").read_text(encoding="utf-8").strip()
            assert session["runtime"] == "frozen"
            assert session["version"] == expected_version
            assert page.title() == "Планировщик огнетушителей"
            assert page.locator("#plan").is_visible() and page.locator("#upload").is_visible()
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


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
            with page.expect_response("**/api/object") as obstacle_saved:
                point(500,260); point(540,300)
            assert obstacle_saved.value.ok
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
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
                for fmt in ('json','svg','html','docx','pdf'): assert page.request.get(BASE_URL + '/api/export/'+fmt).status == 409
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
                    assert report_page.locator('table').first.is_visible() and report_page.locator('svg').is_visible()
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
                if kind=='room':
                    with page.expect_response("**/api/object") as saved_room:
                        page.locator('#close-room').click()
                    if saved_room.value.ok:
                        page.locator('#status').filter(has_text='Сохранено: комната').wait_for()
            def attrs(name):
                for field,value in [('room-name',name),('category','office'),('purpose','office'),('fire','A')]: page.locator('#'+field).fill(value)
                with page.expect_response("**/api/object") as saved_attrs:
                    page.locator('#attrs-save').click()
                assert saved_attrs.value.ok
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
            assert report_page.get_by_role("cell", name="Архив").first.is_visible()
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


def _write_editor_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 4)), ((10, 4), (0, 4)), ((0, 4), (0, 0)),
                 ((1, 1), (9, 3)), ((1, 3), (9, 1))]:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def _source_screen(page, sx, sy):
    return page.locator("#viewport").evaluate("""(g, [sx, sy]) => {
        const p = JSON.parse(document.getElementById('details').textContent).source_preview;
        const r = p.region;
        const k = Math.min(936 / r.w, 536 / r.h);
        const ox = (1000 - r.w * k) / 2, oy = (600 - r.h * k) / 2;
        const vx = ox + (sx - r.x) * k, vy = oy + (r.y + r.h - sy) * k;
        const q = new DOMPoint(vx, vy).matrixTransform(g.getScreenCTM());
        return [q.x, q.y];
    }""", [sx, sy])


def _click_source(page, sx, sy):
    page.mouse.click(*_source_screen(page, sx, sy))


def _drag_source(page, sx, sy, tx, ty):
    start = _source_screen(page, sx, sy)
    end = _source_screen(page, tx, ty)
    page.mouse.move(*start); page.mouse.down()
    page.mouse.move(*end, steps=5)
    page.mouse.up()


def test_source_native_editor_snapping_edits_metrics_and_controls(tmp_path):
    source = _write_editor_dxf(tmp_path / "editor.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            assert not page.locator("#pdf-controls").is_visible()
            assert not page.locator("#details").is_visible()
            assert "Единицы не подтверждены" in page.locator("#units-status").inner_text()
            assert page.locator("#snap-toggle").is_visible()
            assert page.locator("#ortho-toggle").is_visible()
            assert page.locator("#snap-source-toggle").is_visible()

            # Hover indicator and exact DXF intersection/edge snapping.
            page.locator('[data-mode=wall]').click()
            hover = _source_screen(page, 5.02, 2.02)
            page.mouse.move(*hover)
            page.locator(".snap-indicator").wait_for(state="attached")
            assert page.locator(".snap-indicator").get_attribute("data-snap-type") in {"intersection", "vertex"}
            assert "пересечение" in page.locator("#snap-status").inner_text() or "вершина" in page.locator("#snap-status").inner_text()
            _click_source(page, 5.03, 2.03)
            with page.expect_response("**/api/object") as wall_saved:
                _click_source(page, 8.0, 0.04)
            assert wall_saved.value.ok
            page.locator("#status").filter(has_text="Сохранено: стена").wait_for()
            state = json.loads(page.locator("#details").text_content())
            wall = state["walls"][0]["geometry"]
            assert wall["coordinate_frame"] == "source-native"
            assert (wall["x1"], wall["y1"]) == pytest.approx((5, 2), abs=1e-9)
            assert wall["y2"] == pytest.approx(0, abs=1e-9)
            assert wall["x2"] == pytest.approx(8, abs=0.03)

            # Snap toggle off + orthogonal drawing constrains the second point exactly.
            page.locator("#snap-toggle").uncheck()
            assert "выключена" in page.locator("#snap-status").inner_text()
            page.locator("#ortho-toggle").check()
            page.locator('[data-mode=wall]').click()
            _click_source(page, 1.2, 0.8)
            with page.expect_response("**/api/object") as ortho_saved:
                _click_source(page, 4.1, 1.05)
            assert ortho_saved.value.ok
            page.locator("#status").filter(has_text="Сохранено: стена").wait_for()
            wall = json.loads(page.locator("#details").text_content())["walls"][1]["geometry"]
            assert wall["y1"] == pytest.approx(wall["y2"], abs=1e-9)
            page.locator("#ortho-toggle").uncheck()
            page.locator("#snap-toggle").check()

            # Confirmed calibration endpoints/measurement/distance and metric units.
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.1, 0.1); _click_source(page, 9.9, 0.1)
            page.locator("#dist").fill("10")
            page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            state = json.loads(page.locator("#details").text_content())
            scale = state["scale"]
            assert scale["coordinate_frame"] == "source-native"
            assert (scale["x1"], scale["y1"], scale["x2"], scale["y2"]) == pytest.approx((0, 0, 10, 0), abs=1e-9)
            assert page.locator(".calibration-endpoint").count() == 2
            assert "10.000 м" in page.locator(".calibration-measure").text_content()
            assert "(0.000, 0.000)" in page.locator("#points").inner_text()
            assert "Масштаб подтверждён" in page.locator("#units-status").inner_text()

            # Room drawing via trustworthy snapped DXF vertices + metrics + handles.
            page.locator('[data-mode=room]').click()
            for xy in [(0.1, 0.1), (9.9, 0.1), (9.9, 3.9), (0.1, 3.9)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok
            page.locator(".room").click()
            assert page.locator(".vertex-handle").count() == 4
            assert "40.000 м²" in page.locator("#geometry-info").inner_text()
            assert "40.000 м²" in page.locator(".area-label").first.text_content()
            edge_texts = page.locator(".edge-length").all_text_contents()
            assert len(edge_texts) == 4 and all(text.endswith(" м") for text in edge_texts)
            assert "10.000 м" in edge_texts and "4.000 м" in edge_texts

            # Move individual vertex through its screen-space handle.
            handle = page.locator(".vertex-handle").nth(3)
            bbox = handle.bounding_box()
            assert bbox and bbox["width"] > 0 and bbox["height"] > 0
            tx, ty = _source_screen(page, 0, 3)
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down(); page.mouse.move(tx, ty, steps=5)
            with page.expect_response("**/api/object") as moved:
                page.mouse.up()
            assert moved.value.ok
            page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert room["geometry"]["coordinate_frame"] == "source-native"
            assert room["geometry"]["points"][3] == pytest.approx([0, 3], abs=1e-5)
            assert "35.000 м²" in page.locator("#geometry-info").inner_text()

            # Double-click inserts a vertex on the nearest edge; delete button removes it.
            page.locator(".room").click()
            tx, ty = _source_screen(page, 9.95, 2.0)
            with page.expect_response("**/api/object") as inserted:
                page.mouse.dblclick(tx, ty)
            assert inserted.value.ok
            page.locator("#status").filter(has_text="Вершина добавлена").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert len(room["geometry"]["points"]) == 5
            assert any(abs(point[0] - 10) < 1e-5 and abs(point[1] - 2) < 0.05
                       for point in room["geometry"]["points"])
            page.locator(".room").click()
            inserted_index = next(i for i, point in enumerate(room["geometry"]["points"])
                                  if abs(point[0] - 10) < 1e-5 and abs(point[1] - 2) < 0.05)
            page.locator(".vertex-handle").nth(inserted_index).click()
            with page.expect_response("**/api/object") as deleted:
                page.locator("#delete-vertex").click()
            assert deleted.value.ok
            page.locator("#status").filter(has_text="Вершина удалена").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert len(room["geometry"]["points"]) == 4
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_pdf_diagnostic_vectors_are_not_snap_targets(tmp_path):
    from reportlab.pdfgen import canvas
    pdf_path = tmp_path / "diagnostic.pdf"
    pdf = canvas.Canvas(str(pdf_path), pagesize=(200, 120)); pdf.line(10, 10, 190, 110); pdf.save()
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(pdf_path))
            assert page.locator("#pdf-controls").is_visible()
            page.locator("#upload").click()
            page.locator("svg .source-raster").wait_for(state="attached")
            assert page.locator("#pdf-controls").is_visible()
            page.locator("#diagnostic-vectors").check()
            page.locator("svg .source-line").first.wait_for(state="attached")
            assert "PDF-диагностика не привязывается" in page.locator("#snap-status").inner_text()
            page.locator('[data-mode=wall]').click()
            _click_source(page, 10.4, 10.3)
            with page.expect_response("**/api/object") as saved:
                _click_source(page, 150.4, 90.3)
            assert saved.value.ok
            wall = json.loads(page.locator("#details").text_content())["walls"][0]["geometry"]
            assert abs(wall["x1"] - 10) > 0.05 and abs(wall["y1"] - 10) > 0.05
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _write_polygon_obstacle_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 4)), ((10, 4), (0, 4)), ((0, 4), (0, 0)),
                 ((5, 0), (5, 4))]:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def test_two_rooms_door_polygon_obstacle_route_coverage_reopen_and_invalidation(tmp_path):
    source = _write_polygon_obstacle_dxf(tmp_path / "rooms.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            # Zoom/pan the transformed view; pointer clicks still land in source-native coordinates.
            page.mouse.move(*_source_screen(page, 5, 2))
            page.mouse.wheel(0, 180)
            page.wait_for_timeout(80)
            before_view = page.locator("#source").bounding_box()
            plan_box = page.locator("#plan").bounding_box()
            cx, cy = plan_box["x"] + plan_box["width"] / 2, plan_box["y"] + plan_box["height"] / 2
            page.mouse.move(cx, cy); page.mouse.down(button="middle")
            page.mouse.move(cx + 16, cy + 10, steps=3); page.mouse.up(button="middle")
            after_view = page.locator("#source").bounding_box()
            assert after_view["x"] - before_view["x"] > 3
            assert page.locator("#viewport").get_attribute("transform")
            # Calibrate exactly to the 10 m outer DXF edge.
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.1, 0.1); _click_source(page, 9.9, 0.1)
            page.locator("#dist").fill("10"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            def draw_room(coords, label):
                page.locator('[data-mode=room]').click()
                for xy in coords: _click_source(page, *xy)
                with page.expect_response("**/api/object") as resp:
                    page.locator("#close-room").click()
                assert resp.value.ok
                page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
                rooms = page.locator(".room")
                rooms.last.click()
                page.locator("#room-name").fill(label)
                page.locator("#category").fill("office")
                page.locator("#purpose").fill("office")
                page.locator("#fire").fill("A")
                with page.expect_response("**/api/object") as attrs:
                    page.locator("#attrs-save").click()
                assert attrs.value.ok
                page.locator("#status").filter(has_text="Атрибуты помещения сохранены").wait_for()
            draw_room([(0.1, 0.1), (4.9, 0.1), (4.9, 3.9), (0.1, 3.9)], "Левый офис")
            draw_room([(5.1, 0.1), (9.9, 0.1), (9.9, 3.9), (5.1, 3.9)], "Правый офис")
            rooms = json.loads(page.locator("#details").text_content())["rooms"]
            assert len(rooms) == 2
            for actual, expected in zip(rooms[0]["geometry"]["points"], [[0, 0], [5, 0], [5, 4], [0, 4]]):
                assert actual == pytest.approx(expected, abs=1e-5)
            for actual, expected in zip(rooms[1]["geometry"]["points"], [[5, 0], [10, 0], [10, 4], [5, 4]]):
                assert actual == pytest.approx(expected, abs=1e-5)
            # Door through the confirmed shared opening.
            page.locator('[data-mode=door]').click()
            _click_source(page, 5.0, 1.5)
            with page.expect_response("**/api/object") as door_added:
                _click_source(page, 5.0, 2.5)
            assert door_added.value.ok
            page.locator(".door").click()
            assert not page.locator("#door-passability").is_checked()
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as door_saved:
                page.locator("#door-save").click()
            assert door_saved.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()
            door = json.loads(page.locator("#details").text_content())["doors"][0]
            assert door["attributes"]["passability_attested"] is True
            assert door["attributes"]["width"] == pytest.approx(1.0, abs=0.05)
            # Polygonal obstacle (triangle) inside the left room, covering sample (2, 2).
            page.locator('[data-mode=obstacle-polygon]').click()
            for xy in [(1, 1), (3, 1), (2, 2.5)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as obstacle_saved:
                page.locator("#close-room").click()
            assert obstacle_saved.value.ok
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            page.locator(".obstacle").click()
            assert page.locator(".vertex-handle").count() == 3
            info = page.locator("#geometry-info").inner_text()
            assert "Площадь:" in info and "м²" in info
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][0]
            assert obstacle["geometry"]["shape"] == "polygon"
            assert obstacle["geometry"]["coordinate_frame"] == "source-native"
            assert len(obstacle["geometry"]["points"]) == 3
            # Edit the polygon obstacle by dragging a vertex handle.
            handle = page.locator(".vertex-handle").nth(0)
            bbox = handle.bounding_box()
            tx, ty = _source_screen(page, 1.2, 1.0)
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down(); page.mouse.move(tx, ty, steps=5)
            with page.expect_response("**/api/object") as polygon_edited:
                page.mouse.up()
            assert polygon_edited.value.ok
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][0]
            assert obstacle["geometry"]["points"][0] == pytest.approx([1.2, 1.0], abs=0.05)
            # Rectangle obstacle create/edit and keyboard object Delete.
            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 6, 1)
            with page.expect_response("**/api/object") as rect_saved:
                _click_source(page, 8, 3)
            assert rect_saved.value.ok, rect_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            rect = json.loads(page.locator("#details").text_content())["obstacles"][1]["geometry"]
            assert rect["shape"] == "rectangle" and rect["w"] > 1.5 and rect["h"] > 1.5
            page.locator("#redraw").click()
            _click_source(page, 6.4, 1.4)
            with page.expect_response("**/api/object") as rect_edited:
                _click_source(page, 8.4, 3.4)
            assert rect_edited.value.ok, rect_edited.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            rect = json.loads(page.locator("#details").text_content())["obstacles"][1]["geometry"]
            assert rect["w"] == pytest.approx(2, abs=0.15) and rect["h"] == pytest.approx(2, abs=0.15)
            with page.expect_response("**/api/object") as rect_deleted:
                page.keyboard.press("Delete")
            assert rect_deleted.value.ok
            page.locator("#status").filter(has_text="Объект удалён").wait_for()
            assert len(json.loads(page.locator("#details").text_content())["obstacles"]) == 1
            # Readiness, explicit trace confirmation, calculation and independent evidence.
            with page.expect_response("**/api/settings"):
                page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Два помещения, дверь и полигональное препятствие")
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            assert ready_resp.value.json()["status"] == "ready", ready_resp.value.text()
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok, trace_resp.value.text()
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            result = run_resp.value.json()
            assert result["status"] == "verified", result
            report = result["report"]
            assert report["evidence"]["counts"]["occupied_samples"] >= 1
            assert report["evidence"]["counts"]["uncovered_samples"] == 0
            assert any(region["occupied_count"] >= 1 for region in report["evidence"]["regions"])
            assert report["routes"] and all(route["checked_segments"] for route in report["routes"])
            assert "ОТ-1" in page.locator("#result-overlay text").first.text_content()
            # Actual browser downloads of the primary DOCX/PDF reports and preserved HTML/SVG/JSON.
            import io
            import zipfile
            import xml.etree.ElementTree as ET
            import pdfplumber
            for fmt in ("docx", "pdf", "html", "svg", "json"):
                with page.expect_download() as downloaded:
                    page.locator(f'a[href="/api/export/{fmt}"]').click()
                downloaded_path = Path(downloaded.value.path())
                if fmt == "json":
                    assert json.loads(downloaded_path.read_text(encoding="utf-8")) == result
                elif fmt == "docx":
                    docx_bytes = downloaded_path.read_bytes()
                    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
                        assert archive.testzip() is None
                        doc_xml = ET.fromstring(archive.read("word/document.xml"))
                        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                        text = "".join(t.text or "" for t in doc_xml.findall(".//w:t", ns))
                        assert doc_xml.findall(".//w:tbl", ns)
                        assert doc_xml.findall(".//w:drawing", ns)
                        assert archive.read("word/media/diagram.png").startswith(b"\x89PNG\r\n\x1a\n")
                    assert "ОТ-1" in text and "Левый офис" in text and "Правый офис" in text
                    assert "Нормативное соответствие не подтверждено" in text
                    assert "sampled_coverage" not in text
                elif fmt == "pdf":
                    pdf_bytes = downloaded_path.read_bytes()
                    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf_doc:
                        pdf_text = " ".join((p.extract_text() or "") for p in pdf_doc.pages)
                        assert len(pdf_doc.pages) >= 5
                        assert any(p.images for p in pdf_doc.pages)
                        assert all("Лист " in (p.extract_text() or "") for p in pdf_doc.pages)
                    assert "ОТ-1" in pdf_text and "Левый офис" in pdf_text and "Правый офис" in pdf_text
                    assert "Нормативное соответствие не подтверждено" in pdf_text
                elif fmt == "html":
                    html_text = downloaded_path.read_text(encoding="utf-8")
                    assert "Исследовательский отчёт по размещению" in html_text
                    assert "Левый офис" in html_text and "ОТ-1" in html_text
                else:
                    root_svg = ET.fromstring(downloaded_path.read_text(encoding="utf-8"))
                    assert root_svg.attrib["data-fingerprint"] == result["fingerprint"]
                    assert root_svg.attrib["data-source-sha256"] == report["source"]["sha256"]
                    assert root_svg.attrib["data-report-id"] == report["report_id"]
                    assert root_svg.attrib["data-evidence-id"] == report["evidence"]["evidence_id"]
            # Save and reopen preserves explicit source-native polygon obstacle and rooms.
            with page.expect_response("**/api/project/save"):
                page.locator("#save").click()
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            with page.expect_response("**/api/session"):
                page.locator("#reload").click()
            page.locator(".obstacle").wait_for(state="attached")
            state = json.loads(page.locator("#details").text_content())
            assert len(state["rooms"]) == 2 and len(state["doors"]) == 1
            assert state["obstacles"][0]["geometry"]["shape"] == "polygon"
            assert state["obstacles"][0]["geometry"]["coordinate_frame"] == "source-native"
            assert state["scale"]["coordinate_frame"] == "source-native"
            # Attribute-only update with identical geometry keeps door attestation.
            page.locator(".room").nth(1).click()
            page.locator("#purpose").fill("archive")
            with page.expect_response("**/api/object") as attr_only:
                page.locator("#attrs-save").click()
            assert attr_only.value.ok
            assert attr_only.value.json()["doors"][0]["attributes"]["passability_attested"] is True
            # Geometry change invalidates the affected door attestation and stale exports.
            page.locator(".room").nth(0).click()
            handle = page.locator(".vertex-handle").nth(0)
            bbox = handle.bounding_box()
            tx, ty = _source_screen(page, 0, 0.5)
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down(); page.mouse.move(tx, ty, steps=5)
            with page.expect_response("**/api/object") as changed:
                page.mouse.up()
            assert changed.value.ok
            changed_state = changed.value.json()
            assert changed_state["doors"][0]["attributes"]["passability_attested"] is False
            assert changed_state["result"] is None and changed_state["readiness"] is None
            assert changed_state["trace_confirmation"] is None
            for fmt in ("json", "svg", "html", "docx", "pdf"):
                assert page.request.get(BASE_URL + "/api/export/" + fmt).status == 409
            page.locator(".door").click()
            assert not page.locator("#door-passability").is_checked()
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _write_three_room_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    for a, b in [((0, 0), (12, 0)), ((12, 0), (12, 8)), ((12, 8), (0, 8)),
                 ((0, 8), (0, 0)), ((4, 0), (4, 8)), ((8, 0), (8, 8))]:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def _write_small_reference_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 5)), ((10, 5), (0, 5)),
                 ((0, 5), (0, 0)), ((1, 1), (3, 1)), ((3, 1), (3, 2)),
                 ((3, 2), (1, 2)), ((1, 2), (1, 1))]:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def test_measurement_overlays_hidden_during_door_drawing_and_panel_preserved(tmp_path):
    source = _write_editor_dxf(tmp_path / "overlay.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 9.95, 0.05)
            page.locator("#dist").fill("10"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            page.locator('[data-mode=room]').click()
            for xy in [(0.05, 0.05), (9.95, 0.05), (9.95, 3.95), (0.05, 3.95)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as saved:
                page.locator("#close-room").click()
            assert saved.value.ok
            page.locator(".room").click()
            page.locator("#room-name").fill("Офис")
            page.locator("#category").fill("office")
            page.locator("#purpose").fill("work")
            page.locator("#fire").fill("A")
            with page.expect_response("**/api/object") as attrs:
                page.locator("#attrs-save").click()
            assert attrs.value.ok
            page.locator(".room").click()
            assert page.locator(".measure-label").count() >= 2
            # Starting door drawing hides selected-object measurement overlays but
            # keeps the selected panel and its values intact.
            page.locator('[data-mode=door]').click()
            assert page.locator(".measure-label").count() == 0
            assert "Офис" in page.locator("#selection").inner_text()
            assert page.locator("#room-name").input_value() == "Офис"
            assert page.locator("#category").input_value() == "office"
            assert page.locator("#purpose").input_value() == "work"
            assert page.locator("#fire").input_value() == "A"
            page.locator("#cancel-drawing").click()
            assert page.locator(".measure-label").count() >= 2
            assert page.locator("#room-name").input_value() == "Офис"
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_rectangle_and_polygon_snapping_and_orthogonal_modes(tmp_path):
    source = _write_editor_dxf(tmp_path / "modes.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            assert page.locator("#snap-toggle").is_checked()
            assert page.locator("#ortho-toggle").is_checked() is False
            page.locator("#ortho-toggle").check()
            # Rectangle diagonal is never orthogonal-clamped; snapping reaches both DXF vertices.
            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 0.05, 0.05)
            with page.expect_response("**/api/object") as rect_saved:
                _click_source(page, 9.95, 3.95)
            assert rect_saved.value.ok, rect_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            state = json.loads(page.locator("#details").text_content())
            rect = state["obstacles"][0]["geometry"]
            assert rect["shape"] == "rectangle"
            assert rect["x"] == pytest.approx(0, abs=1e-6)
            assert rect["y"] == pytest.approx(0, abs=1e-6)
            assert rect["w"] == pytest.approx(10, abs=1e-6)
            assert rect["h"] == pytest.approx(4, abs=1e-6)
            # Redraw/edit of the rectangle also preserves the diagonal under ortho.
            page.locator("#redraw").click()
            _click_source(page, 1.05, 1.05)
            with page.expect_response("**/api/object") as rect_edited:
                _click_source(page, 9.05, 3.05)
            assert rect_edited.value.ok, rect_edited.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            rect = json.loads(page.locator("#details").text_content())["obstacles"][0]["geometry"]
            assert (rect["x"], rect["y"], rect["w"], rect["h"]) == pytest.approx((1, 1, 8, 2), abs=1e-6)
            # Polygon with snapping on and orthogonal off keeps the snapped diagonal vertices.
            page.locator("#ortho-toggle").uncheck()
            page.locator('[data-mode=obstacle-polygon]').click()
            for xy in [(0.05, 0.05), (9.95, 0.05), (9.95, 3.95)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as polygon_saved:
                page.locator("#close-room").click()
            assert polygon_saved.value.ok, polygon_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][1]["geometry"]
            assert obstacle["shape"] == "polygon"
            assert_points(obstacle["points"], [[0, 0], [10, 0], [10, 4]])
            # Polygon with snapping off and orthogonal on clamps only the active axis.
            page.locator("#snap-toggle").uncheck()
            assert "выключена" in page.locator("#snap-status").inner_text()
            page.locator("#ortho-toggle").check()
            page.locator('[data-mode=obstacle-polygon]').click()
            for xy in [(2, 1), (6, 1.6), (6.2, 3.5)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as ortho_saved:
                page.locator("#close-room").click()
            assert ortho_saved.value.ok, ortho_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            points = json.loads(page.locator("#details").text_content())["obstacles"][2]["geometry"]["points"]
            assert len(points) == 3
            assert points[1][1] == pytest.approx(points[0][1], abs=0.03)
            assert points[2][0] == pytest.approx(points[1][0], abs=0.03)
            assert abs(points[1][0] - points[0][0]) > 1
            assert abs(points[2][1] - points[1][1]) > 1
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_keyboard_delete_selected_object_vertex_priority_and_ignored_contexts(tmp_path):
    source = _write_editor_dxf(tmp_path / "delete.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")

            def draw_room():
                page.locator('[data-mode=room]').click()
                for xy in [(0.05, 0.05), (9.95, 0.05), (9.95, 3.95), (0.05, 3.95)]:
                    _click_source(page, *xy)
                with page.expect_response("**/api/object") as resp:
                    page.locator("#close-room").click()
                assert resp.value.ok
                page.locator("#status").filter(has_text="Сохранено: комната").wait_for()

            draw_room()
            page.locator(".room").click()
            with page.expect_response("**/api/object") as deleted:
                page.keyboard.press("Delete")
            assert deleted.value.ok
            page.locator("#status").filter(has_text="Объект удалён").wait_for()
            assert page.locator(".room").count() == 0

            draw_room()
            page.locator(".room").click()
            page.locator(".vertex-handle").nth(1).click()
            assert page.locator(".active-vertex").count() == 1
            with page.expect_response("**/api/object") as vertex_deleted:
                page.keyboard.press("Delete")
            assert vertex_deleted.value.ok
            page.locator("#status").filter(has_text="Вершина удалена").wait_for()
            state = json.loads(page.locator("#details").text_content())
            assert len(state["rooms"]) == 1 and len(state["rooms"][0]["geometry"]["points"]) == 3
            # With the vertex cleared, Delete removes the selected object.
            with page.expect_response("**/api/object") as room_deleted:
                page.keyboard.press("Delete")
            assert room_deleted.value.ok
            page.locator("#status").filter(has_text="Объект удалён").wait_for()
            assert page.locator(".room").count() == 0

            page.locator('[data-mode=wall]').click()
            _click_source(page, 0.05, 0.05)
            with page.expect_response("**/api/object") as wall_saved:
                _click_source(page, 9.95, 0.05)
            assert wall_saved.value.ok
            page.locator("#status").filter(has_text="Сохранено: стена").wait_for()
            assert page.locator(".wall").count() == 1
            # Delete is ignored while a drawing tool is active.
            page.locator('[data-mode=room]').click()
            page.keyboard.press("Delete")
            page.wait_for_timeout(150)
            assert page.locator(".wall").count() == 1
            assert len(json.loads(page.locator("#details").text_content())["walls"]) == 1
            page.locator("#cancel-drawing").click()
            # Delete in a form field edits text, never the selected wall.
            page.locator("#reviewer").fill("abc")
            page.locator("#reviewer").focus()
            page.keyboard.press("Home")
            page.keyboard.press("Delete")
            assert page.locator("#reviewer").input_value() == "bc"
            page.locator("#profile").focus()
            page.keyboard.press("Delete")
            assert page.locator(".wall").count() == 1
            page.mouse.click(*_source_screen(page, 5, 0))
            assert page.locator(".wall.selected").count() == 1
            with page.expect_response("**/api/object") as wall_deleted:
                page.keyboard.press("Delete")
            assert wall_deleted.value.ok
            page.locator("#status").filter(has_text="Объект удалён").wait_for()
            assert page.locator(".wall").count() == 0
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_wheel_pointer_anchored_zoom_preserves_draft_snap_pan_controls_and_fit(tmp_path):
    source = _write_editor_dxf(tmp_path / "zoom.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=room]').click()
            _click_source(page, 0.05, 0.05)
            assert page.locator("#draft-geometry").count() == 1
            anchor_source = (5, 2)
            anchor = _source_screen(page, *anchor_source)
            page.mouse.move(*anchor)
            page.locator(".snap-indicator").wait_for(state="attached")
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(100)
            after = _source_screen(page, *anchor_source)
            assert after[0] == pytest.approx(anchor[0], abs=0.8)
            assert after[1] == pytest.approx(anchor[1], abs=0.8)
            transform = page.locator("#viewport").get_attribute("transform")
            assert transform and "scale(" in transform
            scale = float(transform.split("scale(")[1].split(")")[0])
            assert scale < 0.9
            page.mouse.wheel(0, -150)
            page.wait_for_timeout(100)
            after = _source_screen(page, *anchor_source)
            assert after[0] == pytest.approx(anchor[0], abs=0.8)
            assert after[1] == pytest.approx(anchor[1], abs=0.8)
            transform = page.locator("#viewport").get_attribute("transform")
            scale2 = float(transform.split("scale(")[1].split(")")[0])
            assert scale2 > scale and scale2 < 1.05
            assert page.locator("#draft-geometry").count() == 1
            assert "комната" in page.locator("#active-tool").inner_text()
            assert page.locator("#close-room").is_visible()
            assert page.locator(".snap-indicator").count() == 1
            for xy in [(9.95, 0.05), (9.95, 3.95), (0.05, 3.95)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok, room_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert_points(room["geometry"]["points"], [[0, 0], [10, 0], [10, 4], [0, 4]])

            before = page.locator("#source").bounding_box()
            plan_box = page.locator("#plan").bounding_box()
            cx, cy = plan_box["x"] + plan_box["width"] / 2, plan_box["y"] + plan_box["height"] / 2
            page.mouse.move(cx, cy)
            page.mouse.down(button="middle")
            page.mouse.move(cx + 30, cy + 20, steps=4)
            page.mouse.up(button="middle")
            moved = page.locator("#source").bounding_box()
            assert moved["x"] - before["x"] > 5
            assert moved["y"] - before["y"] > 5
            # Snapping still works after zoom and pan.
            page.locator('[data-mode=wall]').click()
            page.mouse.move(*_source_screen(page, 5, 2))
            page.locator(".snap-indicator").wait_for(state="attached")
            page.locator("#zoom-in").click()
            zoomed = page.locator("#viewport").get_attribute("transform")
            assert zoomed and float(zoomed.split("scale(")[1].split(")")[0]) > scale2
            page.locator("#fit").click()
            assert page.locator("#viewport").get_attribute("transform") is None
            assert page.locator("#source").is_visible()
            assert page.locator("#fit").is_visible() and page.locator("#zoom-out").is_visible()
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_realistic_cad_zoom_snap_isolates_input_topology_and_portal_causes(tmp_path):
    source = _write_three_room_dxf(tmp_path / "three-rooms.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            # Zoom and pan, then calibrate against the known 12 m reference edge.
            page.mouse.move(*_source_screen(page, 6, 4))
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(80)
            plan_box = page.locator("#plan").bounding_box()
            cx, cy = plan_box["x"] + plan_box["width"] / 2, plan_box["y"] + plan_box["height"] / 2
            page.mouse.move(cx, cy); page.mouse.down(button="middle")
            page.mouse.move(cx + 18, cy + 10, steps=3); page.mouse.up(button="middle")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 11.95, 0.05)
            page.locator("#dist").fill("12"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            scale = json.loads(page.locator("#details").text_content())["scale"]
            assert (scale["x1"], scale["y1"], scale["x2"], scale["y2"]) == pytest.approx((0, 0, 12, 0), abs=1e-6)
            assert page.locator("#units-status").inner_text().startswith("Масштаб подтверждён")

            def draw_room(coords, label):
                page.locator('[data-mode=room]').click()
                for xy in coords:
                    _click_source(page, *xy)
                with page.expect_response("**/api/object") as resp:
                    page.locator("#close-room").click()
                assert resp.value.ok, resp.value.text()
                page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
                page.locator(".room").last.click()
                page.locator("#room-name").fill(label)
                page.locator("#category").fill("office")
                page.locator("#purpose").fill("office")
                page.locator("#fire").fill("A")
                with page.expect_response("**/api/object") as attrs:
                    page.locator("#attrs-save").click()
                assert attrs.value.ok
                page.locator("#status").filter(has_text="Атрибуты помещения сохранены").wait_for()

            draw_room([(0.05, 0.05), (3.95, 0.05), (3.95, 7.95), (0.05, 7.95)], "Левый")
            draw_room([(4.05, 0.05), (7.95, 0.05), (7.95, 7.95), (4.05, 7.95)], "Средний")
            draw_room([(8.05, 0.05), (11.95, 0.05), (11.95, 7.95), (8.05, 7.95)], "Правый")
            rooms = json.loads(page.locator("#details").text_content())["rooms"]
            assert len(rooms) == 3
            assert_points(rooms[0]["geometry"]["points"], [[0, 0], [4, 0], [4, 8], [0, 8]])
            assert_points(rooms[1]["geometry"]["points"], [[4, 0], [8, 0], [8, 8], [4, 8]])
            assert_points(rooms[2]["geometry"]["points"], [[8, 0], [12, 0], [12, 8], [8, 8]])

            # Input cause: endpoints inside a room are not on a shared boundary.
            page.locator('[data-mode=door]').click()
            _click_source(page, 2, 2)
            with page.expect_response("**/api/object") as rejected_input:
                _click_source(page, 2, 4)
            assert rejected_input.value.status == 422
            page.locator("#status").filter(has_text="общей границей").wait_for()
            assert "привязк" in page.locator("#status").inner_text()
            assert json.loads(page.locator("#details").text_content())["doors"] == []
            # Snap cause: without snapping a near-boundary click misses the boundary.
            page.locator("#snap-toggle").uncheck()
            page.locator('[data-mode=door]').click()
            _click_source(page, 4.2, 2)
            with page.expect_response("**/api/object") as rejected_snap:
                _click_source(page, 4.2, 4)
            assert rejected_snap.value.status == 422
            page.locator("#status").filter(has_text="общей границей").wait_for()
            page.locator("#snap-toggle").check()
            page.locator('[data-mode=door]').click()
            _click_source(page, 4.05, 2)
            with page.expect_response("**/api/object") as door_saved:
                _click_source(page, 4.05, 4)
            assert door_saved.value.ok, door_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: дверь").wait_for()
            door = json.loads(page.locator("#details").text_content())["doors"][0]
            assert (door["geometry"]["x1"], door["geometry"]["x2"]) == pytest.approx((4, 4), abs=1e-6)
            assert door["geometry"]["y1"] == pytest.approx(2, abs=0.05)
            assert door["geometry"]["y2"] == pytest.approx(4, abs=0.05)
            assert door["geometry"]["y2"] - door["geometry"]["y1"] == pytest.approx(2, abs=0.08)
            assert door["attributes"]["width"] == pytest.approx(2, abs=0.08)
            assert door["attributes"]["passability_attested"] is False
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Три помещения, двери")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()

            def readiness():
                for checkbox in page.locator("#checklist input").all():
                    checkbox.check()
                with page.expect_response("**/api/readiness") as response:
                    page.locator("#readiness").click()
                return response.value.json()

            # Portal + topology causes are distinct and never fabricate traversability.
            blocked = readiness()
            assert blocked["status"] == "blocked"
            codes = {issue["code"] for issue in blocked["issues"]}
            assert codes == {"PORTAL_NOT_TRAVERSABLE"}
            assert blocked["portals"] and all(not portal["traversable"] for portal in blocked["portals"])
            portal_issue = next(i for i in blocked["issues"] if i["code"] == "PORTAL_NOT_TRAVERSABLE")
            assert "проходимост" in portal_issue["fix"].lower()
            results_text = page.locator("#results").inner_text()
            assert "PORTAL_NOT_TRAVERSABLE" in results_text
            assert portal_issue["fix"] in results_text
            assert page.locator("#run").is_disabled()

            page.locator(".door").click()
            assert not page.locator("#door-passability").is_checked()
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as door_attested:
                page.locator("#door-save").click()
            assert door_attested.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()
            blocked = readiness()
            assert blocked["status"] == "blocked"
            assert [issue["code"] for issue in blocked["issues"]] == ["ROOMS_DISCONNECTED"]
            assert "добавьте дверь" in blocked["issues"][0]["fix"].lower()

            # Second door through snapping closes the remaining topology gap.
            page.locator('[data-mode=door]').click()
            _click_source(page, 8.05, 4)
            with page.expect_response("**/api/object") as second_door:
                _click_source(page, 8.05, 6)
            assert second_door.value.ok, second_door.value.text()
            page.locator("#status").filter(has_text="Сохранено: дверь").wait_for()
            page.locator(".door").last.click()
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as second_attested:
                page.locator("#door-save").click()
            assert second_attested.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()
            ready = readiness()
            assert ready["status"] == "ready", ready
            assert len(ready["portals"]) == 2 and all(portal["traversable"] for portal in ready["portals"])
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok
            page.locator("#status").filter(has_text="явно подтверждён").wait_for()
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            assert run_resp.value.json()["status"] == "verified"
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_known_reference_calibration_small_area_and_explicit_small_region_block(tmp_path):
    source = _write_small_reference_dxf(tmp_path / "small-reference.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=room]').click()
            for xy in [(1.02, 1.02), (2.98, 1.02), (2.98, 1.98), (1.02, 1.98)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok
            page.locator(".room").click()
            assert "0.080" not in page.locator("#geometry-info").inner_text()
            assert "2.000 ед.²" in page.locator("#geometry-info").inner_text()
            assert "масштаб не подтверждён" in page.locator("#geometry-info").inner_text()
            assert "Единицы не подтверждены" in page.locator("#units-status").inner_text()
            # Calibrate after zoom/pan against a known 10-unit = 2 m reference.
            page.mouse.move(*_source_screen(page, 2, 1.5))
            page.mouse.wheel(0, 220)
            page.wait_for_timeout(80)
            plan_box = page.locator("#plan").bounding_box()
            cx, cy = plan_box["x"] + plan_box["width"] / 2, plan_box["y"] + plan_box["height"] / 2
            page.mouse.move(cx, cy); page.mouse.down(button="middle")
            page.mouse.move(cx - 15, cy + 8, steps=3); page.mouse.up(button="middle")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.02, 0.02); _click_source(page, 9.98, 0.02)
            page.locator("#dist").fill("2"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            scale = json.loads(page.locator("#details").text_content())["scale"]
            assert (scale["x1"], scale["y1"], scale["x2"], scale["y2"]) == pytest.approx((0, 0, 10, 0), abs=1e-6)
            assert scale["distance"] == 2 and scale["attested"] is True
            assert "1 ед. = 0.200000 м" in page.locator("#calibration").inner_text()
            assert "1 ед. = 0.200000 м" in page.locator("#units-status").inner_text()
            page.locator(".room").click()
            info = page.locator("#geometry-info").inner_text()
            assert "Площадь: 0.080 м²" in info
            assert "0.400" in info and "0.200" in info
            assert "0.080 м²" in page.locator(".area-label").first.text_content()
            edge_texts = page.locator(".edge-length").all_text_contents()
            assert "0.400 м" in edge_texts and "0.200 м" in edge_texts
            # Small area is investigated honestly: readiness is explicit, but the
            # sampled placement verifier refuses it rather than guessing or faking.
            page.locator("#room-name").fill("Малый")
            page.locator("#category").fill("office")
            page.locator("#purpose").fill("office")
            page.locator("#fire").fill("A")
            with page.expect_response("**/api/object") as attrs:
                page.locator("#attrs-save").click()
            assert attrs.value.ok
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Малый контрольный контур")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            blocked = ready_resp.value.json()
            assert blocked["status"] == "blocked", blocked
            issue = next(i for i in blocked["issues"] if i["code"] == "ROOM_NO_ADMISSIBLE_AREA")
            assert "Малый" in issue["objects"] or "Малый" in issue["message"]
            # Calibration was proven by a known reference; sampling/candidate
            # blockers must not blame it without evidence.
            assert "масштаб" not in issue["message"].lower()
            assert "масштаб" not in (issue["fix"] or "").lower()
            assert "ROOM_NO_ADMISSIBLE_AREA" in page.locator("#results").inner_text()
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.status == 422
            assert json.loads(page.locator("#details").text_content())["trace_confirmation"] is None
            assert page.locator("#run").is_disabled()
            assert page.locator("#result-overlay circle").count() == 0
            for fmt in ("json", "svg", "html", "docx", "pdf"):
                assert page.locator(f'a[href="/api/export/{fmt}"]').count() == 0
                assert page.request.get(BASE_URL + "/api/export/" + fmt).status == 409
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _polygon_area(points):
    return abs(sum(
        points[i][0] * points[(i + 1) % len(points)][1]
        - points[(i + 1) % len(points)][0] * points[i][1]
        for i in range(len(points))
    )) / 2


def test_complete_synthetic_pdf_workflow_exports_reopen_numeric_and_stale(tmp_path):
    import hashlib
    import io
    import zipfile
    import xml.etree.ElementTree as ET
    from reportlab.pdfgen import canvas
    import pdfplumber

    pdf_path = tmp_path / "workflow.pdf"
    pdf = canvas.Canvas(str(pdf_path), pagesize=(200, 120))
    pdf.rect(2, 2, 196, 116)
    pdf.line(100, 2, 100, 118)
    pdf.save()
    root = Path(__file__).parents[2]
    proc = launch(root, str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(pdf_path))
            assert page.locator("#pdf-controls").is_visible()
            page.locator("#upload").click()
            page.locator("svg .source-raster").wait_for(state="attached")
            assert "План загружен" in page.locator("#preview").inner_text()
            assert "PDF" in page.locator("#preview").inner_text()
            # Zoom, pan and fit work on the PDF preview too.
            page.mouse.move(*_source_screen(page, 100, 60))
            page.mouse.wheel(0, 220)
            page.wait_for_timeout(80)
            plan_box = page.locator("#plan").bounding_box()
            cx, cy = plan_box["x"] + plan_box["width"] / 2, plan_box["y"] + plan_box["height"] / 2
            page.mouse.move(cx, cy); page.mouse.down(button="middle")
            page.mouse.move(cx + 18, cy - 10, steps=3); page.mouse.up(button="middle")
            page.locator("#fit").click()
            page.locator("#zoom-out").click()
            assert page.locator("#viewport").get_attribute("transform")

            # Confirm scale against the known 200-unit = 20 m reference border.
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.5, 0.5); _click_source(page, 199.5, 0.5)
            page.locator("#dist").fill("20"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            assert "Масштаб подтверждён" in page.locator("#units-status").inner_text()
            scale = json.loads(page.locator("#details").text_content())["scale"]
            assert scale["attested"] is True and scale["distance"] == 20
            assert scale["x1"] == pytest.approx(0.5, abs=1.0)
            assert scale["x2"] == pytest.approx(199.5, abs=1.0)
            assert page.locator("#points").inner_text().startswith("Точки масштаба: (")

            # Room 1 create, attribute edit, vertex drag, insert and keyboard delete.
            def draw_room(points, label):
                page.locator('[data-mode=room]').click()
                for xy in points:
                    _click_source(page, *xy)
                with page.expect_response("**/api/object") as resp:
                    page.locator("#close-room").click()
                assert resp.value.ok, resp.value.text()
                page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
                page.locator(".room").last.click()
                page.locator("#room-name").fill(label)
                page.locator("#category").fill("office")
                page.locator("#purpose").fill("office")
                page.locator("#fire").fill("A")
                with page.expect_response("**/api/object") as attrs:
                    page.locator("#attrs-save").click()
                assert attrs.value.ok
                page.locator("#status").filter(has_text="Атрибуты помещения сохранены").wait_for()

            draw_room([(20, 20), (90, 20), (90, 80), (20, 80)], "PDF левый")
            page.locator(".room").click()
            state = json.loads(page.locator("#details").text_content())
            assert len(state["rooms"]) == 1
            assert "м²" in page.locator("#geometry-info").inner_text()
            assert page.locator(".vertex-handle").count() == 4
            # Drag the fourth vertex.
            handle = page.locator(".vertex-handle").nth(3)
            bbox = handle.bounding_box()
            tx, ty = _source_screen(page, 20, 75)
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down(); page.mouse.move(tx, ty, steps=5)
            with page.expect_response("**/api/object") as moved:
                page.mouse.up()
            assert moved.value.ok
            page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert room["geometry"]["points"][3] == pytest.approx([20, 75], abs=0.6)
            # Double-click inserts a vertex on the shared edge; Delete key removes it.
            page.locator(".room").click()
            tx, ty = _source_screen(page, 90, 50)
            with page.expect_response("**/api/object") as inserted:
                page.mouse.dblclick(tx, ty)
            assert inserted.value.ok
            page.locator("#status").filter(has_text="Вершина добавлена").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert len(room["geometry"]["points"]) == 5
            inserted_index = next(i for i, point in enumerate(room["geometry"]["points"])
                                  if abs(point[0] - 90) < 0.6 and abs(point[1] - 50) < 0.6)
            page.locator(".room").click()
            page.locator(".vertex-handle").nth(inserted_index).click()
            assert page.locator(".active-vertex").count() == 1
            with page.expect_response("**/api/object") as vertex_deleted:
                page.keyboard.press("Delete")
            assert vertex_deleted.value.ok
            page.locator("#status").filter(has_text="Вершина удалена").wait_for()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert len(room["geometry"]["points"]) == 4

            # Room 2 snaps to room 1's shared boundary vertices.
            draw_room([(89, 21), (160, 20), (160, 80), (91, 79)], "PDF правый")
            rooms = json.loads(page.locator("#details").text_content())["rooms"]
            assert len(rooms) == 2
            shared_first, shared_last = rooms[0]["geometry"]["points"][1], rooms[0]["geometry"]["points"][2]
            assert_points(rooms[1]["geometry"]["points"][:1], [shared_first])
            assert_points(rooms[1]["geometry"]["points"][3:], [shared_last])

            # Door through the snapped shared boundary.
            page.locator('[data-mode=door]').click()
            page.mouse.move(*_source_screen(page, 90, 35))
            page.locator(".snap-indicator").wait_for(state="attached")
            _click_source(page, 90, 35)
            with page.expect_response("**/api/object") as door_saved:
                _click_source(page, 90, 65)
            assert door_saved.value.ok, door_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: дверь").wait_for()
            door = json.loads(page.locator("#details").text_content())["doors"][0]
            assert door["attributes"]["passability_attested"] is False
            assert door["attributes"]["width"] > 2.5
            # Rectangle obstacle create/edit then keyboard object Delete.
            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 30, 35)
            with page.expect_response("**/api/object") as rect_saved:
                _click_source(page, 40, 45)
            assert rect_saved.value.ok, rect_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            assert json.loads(page.locator("#details").text_content())["obstacles"][0]["geometry"]["shape"] == "rectangle"
            page.locator("#redraw").click()
            _click_source(page, 32, 35)
            with page.expect_response("**/api/object") as rect_edited:
                _click_source(page, 42, 45)
            assert rect_edited.value.ok, rect_edited.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            rect = json.loads(page.locator("#details").text_content())["obstacles"][0]["geometry"]
            assert rect["w"] == pytest.approx(10, abs=1.0) and rect["h"] == pytest.approx(10, abs=1.0)
            with page.expect_response("**/api/object") as rect_deleted:
                page.keyboard.press("Delete")
            assert rect_deleted.value.ok
            page.locator("#status").filter(has_text="Объект удалён").wait_for()
            assert json.loads(page.locator("#details").text_content())["obstacles"] == []
            # Polygon obstacle create and vertex edit.
            page.locator('[data-mode=obstacle-polygon]').click()
            for xy in [(110, 32), (125, 30), (118, 42)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as polygon_saved:
                page.locator("#close-room").click()
            assert polygon_saved.value.ok, polygon_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            page.locator(".obstacle").click()
            assert page.locator(".vertex-handle").count() == 3
            handle = page.locator(".vertex-handle").nth(0)
            bbox = handle.bounding_box()
            tx, ty = _source_screen(page, 112, 32)
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down(); page.mouse.move(tx, ty, steps=5)
            with page.expect_response("**/api/object") as polygon_edited:
                page.mouse.up()
            assert polygon_edited.value.ok
            page.locator("#status").filter(has_text="Сохранено: препятствие").wait_for()
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][0]
            assert obstacle["geometry"]["shape"] == "polygon"
            assert obstacle["geometry"]["points"][0] == pytest.approx([112, 32], abs=0.7)

            # Readiness blocks the unconfirmed portal, then calculation verifies.
            with page.expect_response("**/api/settings"):
                page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            page.locator("#reviewer").fill("Оператор PDF")
            page.locator("#scope").fill("Два помещения PDF, дверь и препятствие")

            def readiness():
                for checkbox in page.locator("#checklist input").all():
                    checkbox.check()
                with page.expect_response("**/api/readiness") as response:
                    page.locator("#readiness").click()
                return response.value.json()

            blocked = readiness()
            assert blocked["status"] == "blocked"
            assert "PORTAL_NOT_TRAVERSABLE" in {issue["code"] for issue in blocked["issues"]}
            assert all(not portal["traversable"] for portal in blocked["portals"])
            assert page.locator("#run").is_disabled()
            page.locator(".door").click()
            assert not page.locator("#door-passability").is_checked()
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as door_attested:
                page.locator("#door-save").click()
            assert door_attested.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()
            ready = readiness()
            assert ready["status"] == "ready", ready
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok
            page.locator("#status").filter(has_text="явно подтверждён").wait_for()
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            result = run_resp.value.json()
            assert result["status"] == "verified", result
            page.locator("#status").filter(has_text="Размещение проверено").wait_for()
            page.locator("#result-overlay circle").first.wait_for()
            assert page.locator("#result-overlay line").count() > 0
            report = result["report"]
            persisted = json.loads(page.locator("#details").text_content())
            mpu = report["scale"]["metres_per_unit"]
            assert report["scale"]["state"] == "CONFIRMED"
            assert result["verification"]["valid"] and report["verification"]["valid"]
            assert result["verification"]["issues"] == []
            assert result["verification"]["compliance_authorized"] is False
            assert report["normative_compliance"] is False
            assert report["placement"]["selected"] and report["placement"]["uncovered"] == []
            assert report["source"]["sha256"] == hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            assert report["attributes_applied"] == len(persisted["rooms"]) == 2
            expected_areas = [f"{_polygon_area(room['geometry']['points']) * mpu * mpu:.3f}"
                              for room in persisted["rooms"]]
            labels = [room["label"] for room in persisted["rooms"]]
            max_distance = report["evidence"]["maximum_checked_qualifying_distance_m"]
            assert max_distance is not None and max_distance > 0
            numeric_texts = [*labels, *expected_areas, "ОТ-1", f"{max_distance:.3f}"]
            report_id = report["report_id"]
            evidence_id = report["evidence"]["evidence_id"]
            identifiers = [report_id, evidence_id, result["fingerprint"]]

            # Download, open and verify every export; numbers and IDs must agree.
            for fmt in ("docx", "pdf", "html", "svg", "json"):
                with page.expect_download() as downloaded:
                    page.locator(f'a[href="/api/export/{fmt}"]').click()
                downloaded_path = Path(downloaded.value.path())
                if fmt == "json":
                    assert json.loads(downloaded_path.read_text(encoding="utf-8")) == result
                elif fmt == "html":
                    html_text = downloaded_path.read_text(encoding="utf-8")
                    for value in (*numeric_texts, *identifiers, report["source"]["sha256"]):
                        assert value in html_text, value
                    assert "Исследовательский отчёт по размещению" in html_text
                    report_page = browser.new_page(viewport={"width": 1280, "height": 720})
                    report_page.set_content(html_text)
                    assert report_page.get_by_role("heading", name="Исследовательский отчёт по размещению").is_visible()
                    assert report_page.locator("table").first.is_visible()
                    assert report_page.locator("svg").first.is_visible()
                    report_page.close()
                elif fmt == "svg":
                    root_svg = ET.fromstring(downloaded_path.read_text(encoding="utf-8"))
                    assert root_svg.attrib["data-fingerprint"] == result["fingerprint"]
                    assert root_svg.attrib["data-source-sha256"] == report["source"]["sha256"]
                    assert root_svg.attrib["data-report-id"] == report_id
                    assert root_svg.attrib["data-evidence-id"] == evidence_id
                    assert root_svg.find(".//{http://www.w3.org/2000/svg}circle") is not None
                    assert root_svg.find(".//{http://www.w3.org/2000/svg}line") is not None
                elif fmt == "docx":
                    with zipfile.ZipFile(io.BytesIO(downloaded_path.read_bytes())) as archive:
                        assert archive.testzip() is None
                        doc_xml = ET.fromstring(archive.read("word/document.xml"))
                        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                        text = "".join(node.text or "" for node in doc_xml.findall(".//w:t", ns))
                        assert doc_xml.findall(".//w:tbl", ns) and doc_xml.findall(".//w:drawing", ns)
                        assert archive.read("word/media/diagram.png").startswith(b"\x89PNG\r\n\x1a\n")
                    for value in (*numeric_texts, *identifiers, report["source"]["sha256"]):
                        assert value in text, value
                    assert "Нормативное соответствие не подтверждено" in text
                else:
                    pdf_bytes = downloaded_path.read_bytes()
                    assert pdf_bytes.startswith(b"%PDF-")
                    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf_doc:
                        pages = len(pdf_doc.pages)
                        assert pages >= 5
                        page_texts = [p.extract_text() or "" for p in pdf_doc.pages]
                        assert any(p.images for p in pdf_doc.pages)
                        assert all("Лист " in text for text in page_texts)
                    full_text = " ".join(" ".join(text.split()) for text in page_texts)
                    no_ws = "".join(page_texts)
                    for value in (*numeric_texts, report["source"]["sha256"]):
                        assert value in full_text or value in no_ws, value
                    for value in identifiers:
                        assert value[:12] in no_ws, value
                    assert "Нормативное соответствие не подтверждено" in full_text

            # Save, open the saved project and verify persisted result/exports.
            with page.expect_response("**/api/project/save") as saved:
                page.locator("#save").click()
            assert saved.value.ok
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator(".room").first.wait_for(state="attached")
            with page.expect_response("**/api/session"):
                page.locator("#reload").click()
            page.locator(".room").first.wait_for(state="attached")
            assert page.locator(".room").count() == 2
            assert page.locator(".door").count() == 1
            assert page.locator(".obstacle").count() == 1
            assert page.locator("#result-overlay circle").count() > 0
            for fmt in ("json", "svg", "html", "docx", "pdf"):
                assert page.locator(f'a[href="/api/export/{fmt}"]').count() == 1

            # Attribute-only edit invalidates the verified result and all exports.
            page.locator(".room").first.click()
            page.locator("#purpose").fill("archive")
            with page.expect_response("**/api/object") as attr_changed:
                page.locator("#attrs-save").click()
            assert attr_changed.value.ok
            changed = attr_changed.value.json()
            assert changed["result"] is None and changed["readiness"] is None
            assert changed["trace_confirmation"] is None
            assert changed["doors"][0]["attributes"]["passability_attested"] is True
            page.locator("#status").filter(has_text="Атрибуты помещения сохранены").wait_for()
            assert page.locator("#result-overlay circle").count() == 0
            for fmt in ("json", "svg", "html", "docx", "pdf"):
                assert page.locator(f'a[href="/api/export/{fmt}"]').count() == 0
                assert page.request.get(BASE_URL + "/api/export/" + fmt).status == 409
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _write_separated_contours_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    lines = [
        ((0, 0), (12, 0)), ((12, 0), (12, 8)), ((12, 8), (0, 8)), ((0, 8), (0, 0)),
        ((1, 1), (5, 1)), ((5, 1), (5, 7)), ((5, 7), (1, 7)), ((1, 7), (1, 1)),
        ((5.2, 1), (9.2, 1)), ((9.2, 1), (9.2, 7)), ((9.2, 7), (5.2, 7)), ((5.2, 7), (5.2, 1)),
    ]
    for a, b in lines:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def test_separated_contour_snap_narrow_door_edges_and_readiness(tmp_path):
    source = _write_separated_contours_dxf(tmp_path / "separated.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 11.95, 0.05)
            page.locator("#dist").fill("12"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()

            def draw_room(coords, label):
                page.locator('[data-mode=room]').click()
                for xy in coords:
                    _click_source(page, *xy)
                with page.expect_response("**/api/object") as resp:
                    page.locator("#close-room").click()
                assert resp.value.ok, resp.value.text()
                page.locator("#status").filter(has_text="Сохранено: комната").wait_for()
                page.locator(".room").last.click()
                page.locator("#room-name").fill(label)
                page.locator("#category").fill("office")
                page.locator("#purpose").fill("office")
                page.locator("#fire").fill("A")
                with page.expect_response("**/api/object") as attrs:
                    page.locator("#attrs-save").click()
                assert attrs.value.ok

            draw_room([(1.05, 1.05), (4.95, 1.05), (4.95, 6.95), (1.05, 6.95)], "Left")
            draw_room([(5.25, 1.05), (9.15, 1.05), (9.15, 6.95), (5.25, 6.95)], "Right")
            rooms = json.loads(page.locator("#details").text_content())["rooms"]
            assert_points(rooms[0]["geometry"]["points"], [[1, 1], [5, 1], [5, 7], [1, 7]])
            assert_points(rooms[1]["geometry"]["points"], [[5.2, 1], [9.2, 1], [9.2, 7], [5.2, 7]])

            # A farther polygon vertex near the door edge must not beat the closer edge.
            page.locator("#snap-toggle").uncheck()
            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 5.10, 4.15)
            with page.expect_response("**/api/object") as obstacle_saved:
                _click_source(page, 5.18, 4.25)
            assert obstacle_saved.value.ok
            page.locator("#snap-toggle").check()
            page.locator('[data-mode=door]').click()
            _click_source(page, 5.0, 4.0)
            with page.expect_response("**/api/object") as door_saved:
                _click_source(page, 5.2, 4.0)
            assert door_saved.value.ok, door_saved.value.text()
            page.locator("#status").filter(has_text="Сохранено: дверь").wait_for()
            door = json.loads(page.locator("#details").text_content())["doors"][0]
            assert door["geometry"]["x1"] == pytest.approx(5, abs=1e-6)
            assert door["geometry"]["x2"] == pytest.approx(5.2, abs=1e-6)
            assert door["geometry"]["y1"] == pytest.approx(4, abs=0.05)
            assert door["geometry"]["y2"] == pytest.approx(4, abs=0.05)
            assert door["attributes"]["width"] == pytest.approx(0.2, abs=0.02)
            assert set(door["attributes"]["room_ids"]) == {rooms[0]["id"], rooms[1]["id"]}
            assert door["attributes"]["opening_kind"] == "internal"

            page.locator(".door").click()
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as attested:
                page.locator("#door-save").click()
            assert attested.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()

            # Explicit external exit has distinct semantics and no room link.
            page.locator('[data-mode=door]').click()
            page.locator("#door-kind").select_option("external_exit")
            _click_source(page, 9.2, 4.0)
            with page.expect_response("**/api/object") as exit_saved:
                _click_source(page, 10.2, 4.0)
            assert exit_saved.value.ok, exit_saved.value.text()
            state_after_exit = json.loads(page.locator("#details").text_content())
            exit_door = state_after_exit["doors"][-1]
            assert exit_door["attributes"]["opening_kind"] == "external_exit"
            assert exit_door["attributes"]["room_ids"] == [rooms[1]["id"]]
            assert page.locator("#door-kind").input_value() == "external_exit"
            page.locator("#door-passability").check()
            with page.expect_response("**/api/object") as exit_attested:
                page.locator("#door-save").click()
            assert exit_attested.value.ok
            page.locator("#status").filter(has_text="Проходимость сохранена").wait_for()
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Разделённые контуры")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            ready = ready_resp.value.json()
            assert ready["status"] == "ready", ready
            assert len(ready["portals"]) == 2
            trace_exit_id = f"door:{exit_door['id']}"
            exit_portal = next(p for p in ready["portals"] if p["door_id"] == trace_exit_id)
            assert exit_portal["opening_kind"] == "external_exit"
            assert exit_portal["room_from"] == f"room:{rooms[1]['id']}" and exit_portal["room_to"] is None
            assert exit_portal["traversable"] is True
            assert trace_exit_id not in {link["from_id"] for link in ready["room_links"]}
            assert trace_exit_id not in {link["to_id"] for link in ready["room_links"]}
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            result = run_resp.value.json()
            assert result["status"] == "verified", result
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _write_concave_obstructed_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    lines = [
        ((0, 0), (12, 0)), ((12, 0), (12, 8)), ((12, 8), (0, 8)), ((0, 8), (0, 0)),
        ((1, 1), (7, 1)), ((7, 1), (7, 2.6)), ((7, 2.6), (2.6, 2.6)),
        ((2.6, 2.6), (2.6, 7)), ((2.6, 7), (1, 7)), ((1, 7), (1, 1)),
        ((4, 1.2), (6, 1.2)), ((6, 1.2), (6, 2.4)), ((6, 2.4), (4, 2.4)), ((4, 2.4), (4, 1.2)),
    ]
    for a, b in lines:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def test_concave_partially_occupied_adaptive_sampling_browser_workflow(tmp_path):
    source = _write_concave_obstructed_dxf(tmp_path / "concave-obstructed.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 11.95, 0.05)
            page.locator("#dist").fill("12"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()

            page.locator('[data-mode=room]').click()
            for xy in [(1.05, 1.05), (6.95, 1.05), (6.95, 2.55), (2.65, 2.55),
                       (2.65, 6.95), (1.05, 6.95)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok, room_saved.value.text()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert_points(room["geometry"]["points"],
                          [[1, 1], [7, 1], [7, 2.6], [2.6, 2.6], [2.6, 7], [1, 7]])
            assert "Сложное" not in page.locator("#room-name").input_value()
            page.locator("#room-name").fill("Сложное")
            page.locator("#category").fill("office")
            page.locator("#purpose").fill("office")
            page.locator("#fire").fill("A")
            with page.expect_response("**/api/object") as attrs:
                page.locator("#attrs-save").click()
            assert attrs.value.ok

            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 4.05, 1.25)
            with page.expect_response("**/api/object") as obstacle_saved:
                _click_source(page, 5.95, 2.35)
            assert obstacle_saved.value.ok, obstacle_saved.value.text()
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][0]
            assert obstacle["geometry"]["x"] == pytest.approx(4, abs=1e-6)
            assert obstacle["geometry"]["x"] + obstacle["geometry"]["w"] == pytest.approx(6, abs=1e-6)
            assert obstacle["geometry"]["y"] == pytest.approx(1.2, abs=1e-6)
            assert obstacle["geometry"]["y"] + obstacle["geometry"]["h"] == pytest.approx(2.4, abs=1e-6)

            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Вогнутое помещение с препятствием")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            ready = ready_resp.value.json()
            assert ready["status"] == "ready", ready
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            result = run_resp.value.json()
            assert result["status"] == "verified", result
            evidence = result["report"]["evidence"]
            region = evidence["regions"][0]
            assert evidence["verification_valid"] is True
            assert evidence["limits"]["sampled_coverage"] is True
            assert evidence["limits"]["whole_area_proof"] is False
            assert region["sampling_state"] == "partial_occupied"
            assert region["required_count"] > 0 and region["occupied_count"] > 0
            assert region["uncovered_count"] == 0
            required_points = [(s["x"], s["y"]) for s in region["samples"]]
            assert any(x > 4.5 and y < 2.5 for x, y in required_points)
            assert any(x < 2.6 and y > 3.5 for x, y in required_points)
            exported = page.request.get(BASE_URL + "/api/export/json")
            assert exported.ok
            payload = exported.json()
            assert payload["status"] == "verified"
            exported_evidence = payload["report"]["evidence"]
            assert exported_evidence["counts"]["occupied_samples"] == region["occupied_count"]
            assert exported_evidence["counts"]["required_samples"] == region["required_count"]
            assert page.request.get(BASE_URL + "/api/export/html").ok
            assert page.request.get(BASE_URL + "/api/export/docx").ok
            assert page.request.get(BASE_URL + "/api/export/pdf").ok
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def test_fully_occupied_room_blocks_readiness_before_snapshot(tmp_path):
    source = _write_editor_dxf(tmp_path / "occupied.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 9.95, 0.05)
            page.locator("#dist").fill("10"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            page.locator('[data-mode=room]').click()
            for xy in [(0.05, 0.05), (9.95, 0.05), (9.95, 3.95), (0.05, 3.95)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok, room_saved.value.text()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert_points(room["geometry"]["points"], [[0, 0], [10, 0], [10, 4], [0, 4]])
            page.locator(".room").click()
            page.locator("#room-name").fill("Занятое")
            page.locator("#category").fill("office")
            page.locator("#purpose").fill("office")
            page.locator("#fire").fill("A")
            with page.expect_response("**/api/object") as attrs:
                page.locator("#attrs-save").click()
            assert attrs.value.ok
            page.locator('[data-mode=obstacle]').click()
            _click_source(page, 0.05, 0.05)
            with page.expect_response("**/api/object") as obstacle_saved:
                _click_source(page, 9.95, 3.95)
            assert obstacle_saved.value.ok
            obstacle = json.loads(page.locator("#details").text_content())["obstacles"][0]
            assert obstacle["geometry"]["x"] == pytest.approx(0, abs=1e-6)
            assert obstacle["geometry"]["y"] == pytest.approx(0, abs=1e-6)
            assert obstacle["geometry"]["w"] == pytest.approx(10, abs=1e-6)
            assert obstacle["geometry"]["h"] == pytest.approx(4, abs=1e-6)
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Полностью занятое помещение")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            blocked = ready_resp.value.json()
            assert blocked["status"] == "blocked", blocked
            issue = next((i for i in blocked["issues"] if i["code"] == "NO_WALKABLE_SAMPLES"), None)
            assert issue is not None, blocked
            assert "Занятое" in issue["objects"] or "Занятое" in issue["message"]
            assert "масштаб" not in issue["message"].lower()
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.status == 422
            assert page.locator("#run").is_disabled()
            assert json.loads(page.locator("#details").text_content())["trace_confirmation"] is None
            for fmt in ("json", "svg", "html", "docx", "pdf"):
                assert page.request.get(BASE_URL + "/api/export/" + fmt).status == 409
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


def _write_narrow_room_dxf(path: Path) -> Path:
    import ezdxf
    doc = ezdxf.new("R2010")
    space = doc.modelspace()
    for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 4)), ((10, 4), (0, 4)), ((0, 4), (0, 0)),
                 ((1, 1), (7, 1)), ((7, 1), (7, 1.8)), ((7, 1.8), (1, 1.8)), ((1, 1.8), (1, 1))]:
        space.add_line(a, b)
    doc.saveas(path)
    return path


def test_narrow_room_adaptive_sampling_browser_calculation(tmp_path):
    source = _write_narrow_room_dxf(tmp_path / "narrow.dxf")
    proc = launch(Path(__file__).parents[2], str(tmp_path))
    try:
        wait_until_ready(proc)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(BASE_URL + "/"); page.locator("body[data-ready='true']").wait_for()
            page.locator("#file").set_input_files(str(source))
            page.locator("#upload").click()
            page.locator("svg .source-line").first.wait_for(state="attached")
            page.locator('[data-mode=calibrate]').click()
            _click_source(page, 0.05, 0.05); _click_source(page, 9.95, 0.05)
            page.locator("#dist").fill("10"); page.locator("#scale").click()
            page.locator("#status").filter(has_text="attested").wait_for()
            page.locator('[data-mode=room]').click()
            for xy in [(1.05, 1.05), (6.95, 1.05), (6.95, 1.75), (1.05, 1.75)]:
                _click_source(page, *xy)
            with page.expect_response("**/api/object") as room_saved:
                page.locator("#close-room").click()
            assert room_saved.value.ok, room_saved.value.text()
            room = json.loads(page.locator("#details").text_content())["rooms"][0]
            assert_points(room["geometry"]["points"], [[1, 1], [7, 1], [7, 1.8], [1, 1.8]])
            page.locator(".room").click()
            page.locator("#room-name").fill("Узкое")
            page.locator("#category").fill("office")
            page.locator("#purpose").fill("office")
            page.locator("#fire").fill("A")
            with page.expect_response("**/api/object") as attrs:
                page.locator("#attrs-save").click()
            assert attrs.value.ok
            page.locator("#reviewer").fill("Оператор")
            page.locator("#scope").fill("Узкое помещение")
            page.locator("#settings").click()
            page.locator("#status").filter(has_text="Профиль сохранён").wait_for()
            for checkbox in page.locator("#checklist input").all():
                checkbox.check()
            with page.expect_response("**/api/readiness") as ready_resp:
                page.locator("#readiness").click()
            ready = ready_resp.value.json()
            assert ready["status"] == "ready", ready
            with page.expect_response("**/api/trace") as trace_resp:
                page.locator("#trace").click()
            assert trace_resp.value.ok
            with page.expect_response("**/api/run") as run_resp:
                page.locator("#run").click()
            result = run_resp.value.json()
            assert result["status"] == "verified", result
            region = result["report"]["evidence"]["regions"][0]
            assert region["sampled"] is True and region["sampling_state"] == "sampled"
            assert region["required_count"] >= 2 and region["uncovered_count"] == 0
            assert all(1 <= s["x"] <= 7 and 1 <= s["y"] <= 1.8 for s in region["samples"])
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)
