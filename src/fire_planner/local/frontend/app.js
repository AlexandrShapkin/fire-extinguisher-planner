(() => {
  "use strict";
  let nonce = "", state = {}, mode = "", selected = null, points = [], view = {scale: 1, x: 0, y: 0};
  const SNAP_TOLERANCE_PX = 12;
  const $ = id => document.getElementById(id);
  const svgNS = "http://www.w3.org/2000/svg";
  const labels = {room: "комната", wall: "стена", door: "дверь", obstacle: "препятствие", calibrate: "масштаб"};
  const status = text => $("status").textContent = text;
  const list = kind => state[`${kind}s`] || [];
  let editing = null;
  const adjacentNames = door => (door.attributes?.room_ids || []).map(id =>
    list("room").find(room => room.id === id)?.label || "неизвестное помещение").join(" ↔ ");
  async function api(url, options = {}) {
    options.headers = {...(options.headers || {}), "x-gui-nonce": nonce, "content-type": "application/json"};
    const response = await fetch(url, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(body.detail || "Операция отклонена");
    return body;
  }
  async function load() {
    const body = await fetch("/api/session").then(response => response.json());
    const sameSource = state.source_sha256 === body.state.source_sha256 &&
      state.source_revision === body.state.source_revision && state.name === body.state.name;
    if (!sameSource || state.draft_fingerprint !== body.draft_fingerprint) resetTool();
    if (!sameSource) $("diagnostic-vectors").checked = false;
    nonce = body.nonce; state = body.state; state.draft_fingerprint = body.draft_fingerprint;
    const current = sameSource && selected && list(selected.kind).find(obj => obj.id === selected.id);
    selected = current ? {...current, kind:selected.kind} : null;
    render();
  }
  function sourceTransform() {
    const p = state.source_preview;
    if (!p || !p.width || !p.height) return {k: 1, x: 0, y: 0};
    const k = Math.min(936 / p.width, 536 / p.height);
    return {k, x: (1000 - p.width * k) / 2, y: (600 - p.height * k) / 2};
  }
  function sourcePoint(x, y) {
    const t = sourceTransform();
    return {x: x * t.k + t.x, y: y * t.k + t.y};
  }
  function addSvg(kind, attrs, parent, id) {
    const node = document.createElementNS(svgNS, kind);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
    if (id) { node.dataset.id = id; node.dataset.kind = id.split(":")[0]; }
    parent.append(node); return node;
  }
  function renderSource() {
    const group = $("source"); group.replaceChildren();
    $("diagnostic-control").hidden = state.source_preview?.format !== "pdf";
    const p = state.source_preview; if (!p) return;
    const t = sourceTransform();
    if (p.raster_data_uri) {
      addSvg("image", {href: p.raster_data_uri, x: t.x, y: t.y,
        width: p.width * t.k, height: p.height * t.k}, group).classList.add("source-raster");
    }
    if (p.format === "pdf" && !$("diagnostic-vectors").checked) return;
    const layer = p.format === "pdf" ? addSvg("g", {"aria-label":"Диагностические векторы PDF"}, group) : group;
    (p.primitives || []).forEach(item => {
      if (item.kind === "text") {
        addSvg("text", {x:item.x*t.k+t.x, y:item.y*t.k+t.y}, layer).textContent=item.text;
      } else if (item.kind === "rect") {
        addSvg("rect", {x: item.x * t.k + t.x, y: item.y * t.k + t.y, width: item.w * t.k, height: item.h * t.k}, layer).classList.add("source-rect");
      } else if (item.kind === "circle") {
        addSvg("circle", {cx: item.cx * t.k + t.x, cy: item.cy * t.k + t.y, r: item.r * t.k}, layer).classList.add("source-circle");
      } else if (item.kind === "polyline") {
        addSvg(item.closed ? "polygon" : "polyline", {fill:"none", points: item.points.map(point => `${point[0] * t.k + t.x},${point[1] * t.k + t.y}`).join(" ")}, layer).classList.add("source-polyline");
      } else {
        addSvg("line", {x1: item.x1 * t.k + t.x, y1: item.y1 * t.k + t.y, x2: item.x2 * t.k + t.x, y2: item.y2 * t.k + t.y}, layer).classList.add("source-line");
      }
    });
  }
  function renderDraft() {
    const old = $("draft-geometry"); if (old) old.remove();
    if (!points.length) return;
    const node = addSvg("polyline", {points: points.map(p => `${p.x},${p.y}`).join(" ")},
      $("objects"), "draft:drawing");
    node.id = "draft-geometry"; node.classList.add("draft-geometry");
  }
  function metricPoint(point, report) {
    const scale = Number(report?.scale?.metres_per_unit);
    const source = report?.source;
    const bbox = source?.bbox;
    if (!Number.isFinite(scale) || scale <= 0 || !Array.isArray(bbox) || bbox.length !== 4) return null;
    const [left, top, right, bottom] = bbox;
    const p = sourcePoint(Number(point.x) / scale - left, bottom - Number(point.y) / scale);
    return Number.isFinite(p.x) && Number.isFinite(p.y) ? p : null;
  }
  function renderResultOverlay() {
    const group = $("result-overlay"); group.replaceChildren();
    const report = state.result?.report;
    if (!report || state.result.status !== "verified") return;
    const placement = report.placement || {};
    for (const point of placement.selected || []) {
      const p = metricPoint(point, report); if (!p) continue;
      addSvg("circle", {cx:p.x, cy:p.y, r:9}, group, `result:extinguisher:${point.candidate_id}`);
      const label = addSvg("text", {x:p.x + 11, y:p.y - 11}, group);
      label.textContent = point.candidate_id || "огнетушитель";
    }
    for (const route of report.routes || []) for (const segment of route.checked_segments || []) {
      const a = metricPoint({x:segment[0][0], y:segment[0][1]}, report);
      const b = metricPoint({x:segment[1][0], y:segment[1][1]}, report);
      if (a && b) addSvg("line", {x1:a.x,y1:a.y,x2:b.x,y2:b.y}, group, "result:route");
    }
  }
  function objectNode(kind, object) {
    const q = object.geometry || {}, parent = $("objects");
    let node;
    if (kind === "door") {
      const dx=q.x2-q.x1, dy=q.y2-q.y1, r=Math.hypot(dx,dy);
      node = addSvg("path", {d:`M${q.x1} ${q.y1}L${q.x2} ${q.y2} A${r} ${r} 0 0 1 ${q.x1-dy} ${q.y1+dx} L${q.x1} ${q.y1}`,fill:"none"}, parent, `${kind}:${object.id}`);
    } else if (kind === "wall") node = addSvg("line", {x1:q.x1,y1:q.y1,x2:q.x2,y2:q.y2}, parent, `${kind}:${object.id}`);
    else if (kind === "room" && q.points) node = addSvg("path", {d:[q.points,...(q.holes||[])].map(ring=>"M"+ring.map(p=>p.join(" ")).join("L")+"Z").join(" "),"fill-rule":"evenodd"},parent,`${kind}:${object.id}`);
    else node = addSvg("rect", {x: q.x || 0, y: q.y || 0, width: q.w || 0, height: q.h || 0}, parent, `${kind}:${object.id}`);
    node.classList.add(kind); if (selected && selected.id === object.id && selected.kind === kind) node.classList.add("selected");
    node.addEventListener("click", event => { if (!mode) {event.stopPropagation(); select(object, kind);} });
  }
  function select(object, kind) {
    selected = {...object, kind}; render();
  }
  function renderChecklist() {
    const box = $("checklist"); box.replaceChildren();
    const approval = state.trace_confirmation?.approval;
    const currentApproval = state.trace_confirmation?.draft_fingerprint === state.draft_fingerprint;
    for (const kind of ["room", "wall", "door", "obstacle"]) for (const object of list(kind)) {
      const label = document.createElement("label"); label.className = "check-item";
      const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.value = `${kind}:${object.id}`;
      checkbox.checked = Boolean(currentApproval && approval?.decisions?.[checkbox.value] === "confirm");
      label.append(checkbox, document.createTextNode((object.label || labels[kind]) + (kind==="door" ? `: ${adjacentNames(object)}`:""))); box.append(label);
    }
  }
  function renderCalibration() {
    const scale = state.scale;
    if (!scale?.attested) {
      $("points").textContent = "Точки: не выбраны";
      $("calibration").textContent = "Для масштаба выберите две точки на границе исходного плана.";
      return;
    }
    const length = Number(scale.distance);
    $("points").textContent = "Точки масштаба: сохранены";
    $("calibration").textContent = `Масштаб подтверждён оператором: ${Number.isFinite(length) ? length.toFixed(2) : "—"} м; линия сохранена.`;
  }
  function updateSteps() {
    const complete = {import: !!state.source_preview && !state.source_error, scale: !!state.scale?.attested, geometry: list("room").length > 0, attributes: list("room").every(o => o.attributes?.category && o.attributes?.purpose && o.attributes?.fire_class), readiness: state.readiness?.status === "ready", calculation: state.result?.status === "verified", results: state.result?.status === "verified"};
    document.querySelectorAll("[data-step]").forEach(item => { item.classList.toggle("done", !!complete[item.dataset.step]); item.classList.toggle("active", !complete[item.dataset.step] && Object.keys(complete).find(key => !complete[key]) === item.dataset.step); });
  }
  function render() {
    renderSource(); $("objects").replaceChildren();
    for (const kind of ["room", "wall", "door", "obstacle"]) list(kind).forEach(object => objectNode(kind, object));
    renderDraft();
    renderResultOverlay();
    renderChecklist(); renderCalibration(); updateSteps();
    $("preview").textContent = state.source_sha256 ? `План загружен · ревизия ${state.source_revision} · ${state.source_preview?.format?.toUpperCase()}` : "План не загружен";
    $("details").textContent = JSON.stringify(state, null, 2);
    if (selected) {
      $("selection").textContent = `${labels[selected.kind]}: ${selected.label || selected.id}`;
       $("attrs").hidden = selected.kind !== "room"; $("door-editor").hidden = selected.kind !== "door";
      if (selected.kind === "room") {
        const attrs = selected.attributes || {};
        $("room-name").value = selected.label || "";
        $("category").value = attrs.category || "";
        $("purpose").value = attrs.purpose || "";
        $("fire").value = attrs.fire_class || "";
      }
      if (selected.kind === "door") {
        $("selection").textContent += `: ${adjacentNames(selected)}`;
        $("door-width").value = selected.attributes.width ? Number(selected.attributes.width).toFixed(2) : "";
        $("door-passability").checked = selected.attributes.passability_attested === true;
      }
    } else { $("selection").textContent = "Ничего не выбрано"; $("attrs").hidden = true; $("door-editor").hidden = true; }
    const result = state.result;
    $("results").className = `results ${result && result.status !== "verified" ? "bad" : ""}`;
    const readiness = state.readiness;
    $("run").disabled = !(state.trace_confirmation && readiness?.status === "ready");
    $("redraw").hidden = !selected || !["door","room"].includes(selected.kind);
    document.querySelectorAll(".exports a").forEach(a=>{
      if (!a.dataset.url) a.dataset.url=a.getAttribute("href");
      if(result?.status==="verified") a.setAttribute("href",a.dataset.url);
      else a.removeAttribute("href");
    });
    $("results").textContent = result ? (result.status === "verified" ? `Расчёт проверен экспериментально. Позиции: ${result.report?.placement?.selected?.length || 0}; непокрытые области: ${result.report?.placement?.uncovered?.length || 0}. Экспорт доступен.` : `Расчёт заблокирован: ${(result.reasons || []).join("; ")}`) :
      readiness ? `Готовность: ${readiness.status === "ready" ? "подтверждена" : "заблокирована"}${(readiness.issues || []).length ? "\n" + readiness.issues.map(issue => `${issue.code}: ${issue.message} (${(issue.objects || []).join(", ")})`).join("\n") : ""}` :
      "Результата для текущего снимка нет.";
  }
  async function mutate(payload) {
    const updated = await api("/api/object", {method: "POST", body: JSON.stringify({...payload, draft_version: state.draft_version})});
    const obj = payload.action === "delete" ? null : payload.object_id ?
      updated[`${payload.kind}s`].find(o=>o.id===payload.object_id) : updated[`${payload.kind}s`].at(-1);
    selected = obj ? {...obj,kind:payload.kind}:null; resetTool(); await load();
  }
  function pointFromEvent(event) {
    const point = $("plan").createSVGPoint(); point.x = event.clientX; point.y = event.clientY;
    // Invert the complete viewport CTM once.  Applying the SVG CTM twice
    // produces coordinates outside the viewBox at non-100% browser sizes.
    return point.matrixTransform($("viewport").getScreenCTM().inverse());
  }
  function resetTool() { points = []; mode = ""; editing=null; $("close-room").hidden=true; $("cancel-drawing").hidden=true; renderDraft(); $("points").textContent = "Точки: не выбраны"; $("active-tool").textContent = "Инструмент: выбор"; }
  function snap(p) {
    const pv=state.source_preview;
    if(!pv) throw Error("Сначала загрузите план");
    const lo=sourcePoint(0,0), hi=sourcePoint(pv.width,pv.height);
    // SVGPoint's float32 inverse transform can lose a few ulps in viewBox units.
    const epsilon=2**-23*Math.max(1,hi.x,hi.y)*2;
    if(p.x<lo.x-epsilon || p.x>hi.x+epsilon || p.y<lo.y-epsilon || p.y>hi.y+epsilon)
      throw Error("Точка за пределами выбранной области");
    const tol=SNAP_TOLERANCE_PX/$("viewport").getScreenCTM().a;
    const frame=[[lo.x,lo.y],[hi.x,lo.y],[hi.x,hi.y],[lo.x,hi.y]];
    const rings=[frame,...list("room").filter(o=>o.id!==editing?.id).map(o=>o.geometry.points||[])];
    let best=null, dist=Infinity;
    function consider(x,y) {const d=Math.hypot(x-p.x,y-p.y); if(d<=tol && d<dist){best={x,y};dist=d;}}
    for (const ring of rings) for(const [x,y] of ring) consider(x,y);
    if (!best) for (const ring of rings) ring.forEach(([x,y],i)=>{
      const [X,Y]=ring[(i+1)%ring.length], dx=X-x,dy=Y-y;
      // On an axis-aligned edge keep the original ordinate exactly. Rebuilding
      // it via t can give opposite ends of a shared wall different last bits.
      if (!dy) return consider(Math.max(Math.min(x,X),Math.min(p.x,Math.max(x,X))),y);
      if (!dx) return consider(x,Math.max(Math.min(y,Y),Math.min(p.y,Math.max(y,Y))));
      const t=Math.max(0,Math.min(1,((p.x-x)*dx+(p.y-y)*dy)/(dx*dx+dy*dy)));
      consider(x+t*dx,y+t*dy);
    });
    p=best||p;
    if(p.x<lo.x || p.x>hi.x || p.y<lo.y || p.y>hi.y) throw Error("Точка за пределами выбранной области");
    return p;
  }
  $("upload").onclick = async () => { try {
    const file = $("file").files[0]; if (!file) return status("Выберите PDF или DXF");
    const keys = ["x","y","w","h"], inputs = keys.map(k=>$(`region-${k}`));
     const region = inputs.every(el=>el.value==="" && !el.validity.badInput) ? null :
       Object.fromEntries(keys.map((k,i)=>[k,inputs[i].valueAsNumber]));
     const bytes = new Uint8Array(await file.arrayBuffer()); let binary = ""; bytes.forEach(byte => binary += String.fromCharCode(byte));
      $("import-progress").textContent = "Загрузка выполняется: проверяем план…";
     const payload = {filename: file.name, content_b64: btoa(binary), page: Number($("page").value), region, rotation: 0};
     const invalidRegion = region && (!Object.values(region).every(Number.isFinite) || region.w<=0 || region.h<=0 ||
       (/\.pdf$/i.test(file.name) && (region.x<0 || region.y<0)));
     if (invalidRegion) {
       try { await api("/api/source", {method: "POST", body: JSON.stringify(payload)}); } catch (_) {}
       throw Error("Введите все четыре координаты области: ширина и высота положительны, начало PDF неотрицательно");
     }
     const result = await api("/api/source", {method: "POST", body: JSON.stringify(payload)});
     selected = null; resetTool(); await load(); $("import-progress").textContent = "План загружен; исходник сохранён неизменяемым"; status(`Ревизия ${result.source_revision} загружена`);
  } catch (error) { await load(); $("import-progress").textContent = `Ошибка импорта: ${error.message}`; status(error.message); } };
  $("diagnostic-vectors").onchange = renderSource;
  $("new").onclick = async () => { state = await api("/api/project", {method: "POST", body: JSON.stringify({name: $("name").value})}); selected = null; resetTool(); render(); status("Новый черновик создан"); };
  $("reload").onclick = () => load().catch(error => status(error.message));
  $("save").onclick = () => api("/api/project/save", {method: "POST"}).then(() => status("Сохранено атомарно")).catch(error => status(error.message));
  function start(kind,object=null){resetTool();mode=kind;editing=object;$("active-tool").textContent=`Инструмент: ${labels[mode]||"выбор"}`;$("close-room").hidden=mode!=="room";$("cancel-drawing").hidden=!mode;status(mode==="room"?"Выберите вершины и замкните контур":"Выберите точки");}
  document.querySelectorAll("[data-mode]").forEach(button=>button.onclick=()=>start(button.dataset.mode));
  $("redraw").onclick=()=>selected && start(selected.kind,selected);
  $("cancel-drawing").onclick=()=>{resetTool();status("Ввод отменён");};
  async function finish(geometry){
    const kind=mode;
    try {await mutate({kind,geometry,label:editing?.label||`${labels[kind]} ${list(kind).length+1}`,
      ...(editing?{action:"update",object_id:editing.id,attributes:kind==="door"?{}:editing.attributes}:{})});
      status(`Сохранено: ${labels[kind]}`);
    }catch(error){status(error.message);}
  }
  $("close-room").onclick=()=>points.length<3?status("Нужно минимум три вершины"):finish({points:points.map(p=>[p.x,p.y]),holes:editing?.geometry.holes||[]});
  $("plan").addEventListener("click", async event => {
    if (!mode) { selected = null; render(); return; }
    let p;try {p=snap(pointFromEvent(event));}catch(error){return status(error.message);}
    if (mode === "calibrate") { if (points.length === 2) points = []; points.push(p); $("points").textContent = `Точки масштаба: ${points.length}/2`; return; }
    points.push(p); renderDraft(); if(mode==="room")return status(`Вершин: ${points.length}`);
    if (points.length < 2) return status("Выберите вторую точку");
    const a = points.shift(), b = points.shift();
    const geometry = ["wall", "door"].includes(mode) ? {x1: a.x, y1: a.y, x2: b.x, y2: b.y} : {x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(b.x - a.x), h: Math.abs(b.y - a.y)};
    await finish(geometry);
  });
  $("delete").onclick = () => selected && mutate({kind: selected.kind, object_id: selected.id, action: "delete", geometry: {}}).then(() => status("Объект удалён")).catch(error => status(error.message));
  $("undo").onclick = () => api("/api/undo", {method: "POST"}).then(async result => {const prior=selected && result[`${selected.kind}s`].find(o=>o.id===selected.id);selected=prior?{...prior,kind:selected.kind}:null;resetTool();await load();status("Отменено; подтверждение сброшено");}).catch(error => status(error.message));
  $("door-save").onclick=()=>selected && mutate({kind:"door",action:"update",object_id:selected.id,geometry:selected.geometry,label:selected.label,attributes:{passability_attested:$("door-passability").checked}}).then(()=>status("Проходимость сохранена")).catch(error=>status(error.message));
  $("attrs-save").onclick = () => selected && mutate({kind: "room", object_id: selected.id, action: "update", geometry: selected.geometry, label: $("room-name").value.trim(), attributes: {category: $("category").value.trim(), purpose: $("purpose").value.trim(), fire_class: $("fire").value.trim()}}).then(() => status("Атрибуты помещения сохранены")).catch(error => status(error.message));
  $("scale").onclick = async () => { const distance = Number($("dist").value); if (mode !== "calibrate" || points.length !== 2 || !distance) return status("Выберите две точки и введите расстояние"); try {
    await api("/api/scale", {method: "POST", body: JSON.stringify({x1: points[0].x, y1: points[0].y, x2: points[1].x, y2: points[1].y, distance, attested: true})}); resetTool(); await load(); status("Масштаб attested: подтверждён оператором");
  } catch (error) { status(error.message); } };
  $("settings").onclick = async () => { try { await api("/api/settings", {method: "POST", body: JSON.stringify({profile: $("profile").value})}); await load(); status("Профиль сохранён явно"); } catch (error) { status(error.message); } };
  function review(){
    const decisions = Object.fromEntries([...document.querySelectorAll("#checklist input:checked")].map(input => [input.value, "confirm"]));
    return {reviewer: $("reviewer").value, scope: $("scope").value, decisions, source_sha256: state.source_sha256, source_revision: state.source_revision, draft_fingerprint: state.draft_fingerprint || ""};
  }
  $("readiness").onclick=async()=>{try{state.readiness=await api("/api/readiness",{method:"POST",body:JSON.stringify(review())});
    $("results").textContent=state.readiness.status==="ready"?`Готовность подтверждена. Связанных проёмов: ${state.readiness.portals.length}`:state.readiness.issues.map(i=>`${i.code}: ${i.message}. ${i.fix}`).join("\n");
    status($("results").textContent);
  }catch(error){status(error.message);}};
  $("trace").onclick = async () => { try {
    await api("/api/trace", {method: "POST", body: JSON.stringify({confirmed: true,...review()})}); await load(); status("Текущий снимок явно подтверждён оператором");
  } catch (error) { status(error.message); } };
  $("run").onclick = async () => { try { const result = await api("/api/run", {method: "POST"}); await load(); status(result.status === "verified" ? "Размещение проверено (экспериментальное)" : `Расчёт BLOCKED: ${(result.reasons || []).join("; ")}`); } catch (error) { status(error.message); } };
  $("fit").onclick = () => { view = {scale: 1, x: 0, y: 0}; $("viewport").removeAttribute("transform"); };
  $("zoom-in").onclick = () => zoom(1.2); $("zoom-out").onclick = () => zoom(1 / 1.2);
  function applyView(){ $("viewport").setAttribute("transform", `translate(${view.x} ${view.y}) scale(${view.scale})`); }
  function zoom(factor) { view.scale *= factor; applyView(); }
  let pan = null;
  const plan = $("plan");
  function planPoint(e){return new DOMPoint(e.clientX,e.clientY).matrixTransform(plan.getScreenCTM().inverse());}
  plan.addEventListener("pointerdown", e => {
    if(e.button !== 1) return;
    e.preventDefault(); plan.setPointerCapture(e.pointerId);
    pan = {start:planPoint(e),x:view.x,y:view.y,id:e.pointerId};
  });
  plan.addEventListener("pointermove", e => {
    if(pan?.id !== e.pointerId) return;
    const p = planPoint(e);
    view.x = pan.x + p.x-pan.start.x; view.y = pan.y + p.y-pan.start.y; applyView();
  });
  plan.addEventListener("lostpointercapture", () => {pan=null;});
  load().then(() => document.body.dataset.ready = "true").catch(error => status(error.message));
})();
