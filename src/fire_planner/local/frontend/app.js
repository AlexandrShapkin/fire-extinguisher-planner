(() => {
  "use strict";
  let nonce = "", state = {}, mode = "", selected = null, points = [], view = {scale: 1, x: 0, y: 0};
  let editing = null, activeVertex = null, drag = null, suppressClick = false;
  let sourceRenderKey = "", snapState = {key: "", source: null, user: null, combined: null};
  let shiftDown = false;
  const SNAP_TOLERANCE_PX = 12;
  const HANDLE_RADIUS_PX = 6;
  const MAX_SOURCE_SNAP_SEGMENTS = 1200;
  const MAX_SOURCE_SNAP_VERTICES = 3000;
  const MAX_INTERSECTION_SEGMENTS = 260;
  const MAX_SNAP_INTERSECTIONS = 3000;
  const MAX_EDGE_LABELS = 64;
  const $ = id => document.getElementById(id);
  const svgNS = "http://www.w3.org/2000/svg";
  const labels = {room: "комната", wall: "стена", door: "дверь", obstacle: "препятствие",
                  "obstacle-polygon": "препятствие (полигон)", calibrate: "масштаб"};
  const status = text => $("status").textContent = text;
  const list = kind => state[`${kind}s`] || [];
  const clone = value => JSON.parse(JSON.stringify(value));
  const adjacentNames = door => {
    const names = (door.attributes?.room_ids || []).map(id =>
      list("room").find(room => room.id === id)?.label || "неизвестное помещение").join(" ↔ ");
    return (door.attributes?.opening_kind || "internal") === "external_exit"
      ? `${names || "неизвестное помещение"} → наружу` : names;
  };
  const SOURCE_NATIVE = "source-native";

  async function api(url, options = {}) {
    options.headers = {...(options.headers || {}), "x-gui-nonce": nonce, "content-type": "application/json"};
    const response = await fetch(url, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(body.detail || "Операция отклонена");
    return body;
  }

  function previewRegion() {
    const p = state.source_preview;
    const r = p?.region;
    if (!p || !r || !Number.isFinite(Number(p.width)) || !Number.isFinite(Number(p.height))) return null;
    const region = {x: Number(r.x), y: Number(r.y), w: Number(r.w), h: Number(r.h)};
    if (!(region.w > 0 && region.h > 0)) return null;
    return region;
  }

  function viewTransform() {
    const region = previewRegion();
    if (!region) return {k: 1, ox: 0, oy: 0, region: null};
    const k = Math.min(936 / region.w, 536 / region.h);
    return {k, ox: (1000 - region.w * k) / 2, oy: (600 - region.h * k) / 2, region};
  }

  function sourceToView(sx, sy) {
    const t = viewTransform();
    if (!t.region) return {x: Number(sx), y: Number(sy)};
    return {x: t.ox + (Number(sx) - t.region.x) * t.k,
            y: t.oy + (t.region.y + t.region.h - Number(sy)) * t.k};
  }

  function viewToSource(vx, vy) {
    const t = viewTransform();
    if (!t.region) return {x: Number(vx), y: Number(vy)};
    return {x: t.region.x + (Number(vx) - t.ox) / t.k,
            y: t.region.y + t.region.h - (Number(vy) - t.oy) / t.k};
  }

  function displayPoint(x, y) {
    const t = viewTransform();
    return {x: t.ox + x * t.k, y: t.oy + y * t.k};
  }

  function pointFromEvent(event) {
    const point = $("plan").createSVGPoint(); point.x = event.clientX; point.y = event.clientY;
    return point.matrixTransform($("viewport").getScreenCTM().inverse());
  }

  function eventToSource(event) {
    const p = pointFromEvent(event);
    return viewToSource(p.x, p.y);
  }

  function insideSource(p) {
    const region = previewRegion();
    if (!region) throw Error("Сначала загрузите план");
    if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) throw Error("Точка за пределами выбранной области");
    // Picking tolerance absorbs SVG/pixel rounding only; stored geometry is
    // still exact source-native and never projected or rounded to pixels.
    const t = viewTransform();
    const ctmScale = $("viewport")?.getScreenCTM()?.a || 1;
    const epsilon = 1.0 / Math.max(1e-9, t.k * Math.abs(ctmScale));
    if (p.x < region.x - epsilon || p.x > region.x + region.w + epsilon ||
        p.y < region.y - epsilon || p.y > region.y + region.h + epsilon) {
      throw Error("Точка за пределами выбранной области");
    }
    return {
      x: Math.min(region.x + region.w, Math.max(region.x, p.x)),
      y: Math.min(region.y + region.h, Math.max(region.y, p.y)),
    };
  }

  function addSvg(kind, attrs, parent, id) {
    const node = document.createElementNS(svgNS, kind);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
    if (id) { node.dataset.id = id; node.dataset.kind = id.split(":")[0]; }
    parent.append(node); return node;
  }

  function syncPdfControls() {
    const pv = state.source_preview;
    const file = $("file")?.files?.[0];
    const isPdf = pv?.format === "pdf" || (!pv && file ? /\.pdf$/i.test(file.name) : false);
    const wrap = $("pdf-controls");
    if (wrap) wrap.hidden = !isPdf;
    if ($("diagnostic-control")) $("diagnostic-control").hidden = pv ? pv.format !== "pdf" : !isPdf;
  }

  function currentSourceKey() {
    const p = state.source_preview;
    if (!p) return "";
    const r = p.region || {};
    return [state.source_sha256, p.format, p.page, r.x, r.y, r.w, r.h, p.width, p.height,
            $("diagnostic-vectors")?.checked ? "1" : "0"].join("|");
  }

  function clearSnapCache() {
    snapState = {key: "", source: null, user: null, combined: null};
  }

  function renderSource(force = false) {
    const group = $("source");
    const key = currentSourceKey();
    const p = state.source_preview;
    syncPdfControls();
    if (!p) { group.replaceChildren(); sourceRenderKey = ""; return; }
    if (!force && key === sourceRenderKey && group.childNodes.length) return;
    sourceRenderKey = key;
    clearSnapCache();
    group.replaceChildren();
    const t = viewTransform();
    if (!t.region) return;
    if (p.raster_data_uri) {
      addSvg("image", {href: p.raster_data_uri, x: t.ox, y: t.oy,
        width: p.width * t.k, height: p.height * t.k}, group).classList.add("source-raster");
    }
    if (p.format === "pdf" && !$("diagnostic-vectors").checked) return;
    const layer = p.format === "pdf" ? addSvg("g", {"aria-label": "Диагностические векторы PDF"}, group) : group;
    (p.primitives || []).forEach(item => {
      if (item.kind === "text") {
        addSvg("text", {x: t.ox + item.x * t.k, y: t.oy + item.y * t.k}, layer).textContent = item.text;
      } else if (item.kind === "rect") {
        addSvg("rect", {x: t.ox + item.x * t.k, y: t.oy + item.y * t.k,
                        width: item.w * t.k, height: item.h * t.k}, layer).classList.add("source-rect");
      } else if (item.kind === "circle") {
        addSvg("circle", {cx: t.ox + item.cx * t.k, cy: t.oy + item.cy * t.k,
                          r: item.r * t.k}, layer).classList.add("source-circle");
      } else if (item.kind === "polyline") {
        addSvg(item.closed ? "polygon" : "polyline", {
          fill: "none",
          points: item.points.map(point => `${t.ox + point[0] * t.k},${t.oy + point[1] * t.k}`).join(" ")
        }, layer).classList.add("source-polyline");
      } else if (item.kind === "line") {
        addSvg("line", {x1: t.ox + item.x1 * t.k, y1: t.oy + item.y1 * t.k,
                        x2: t.ox + item.x2 * t.k, y2: t.oy + item.y2 * t.k}, layer).classList.add("source-line");
      }
    });
  }

  function regionPoint(geometry, x, y) {
    // Geometry is canonical source-native; triple conversion keeps legacy
    // un-migrated objects viewable only when a frame marker is absent.
    if (geometry?.coordinate_frame === SOURCE_NATIVE) return sourceToView(x, y);
    return {x: Number(x), y: Number(y)};
  }

  function sourcePolygon(geometry) {
    if (!geometry) return [];
    if (Array.isArray(geometry.points)) return geometry.points;
    if (Array.isArray(geometry.shell)) return geometry.shell;
    return [];
  }

  function rectanglePolygon(geometry) {
    const x = Number(geometry.x), y = Number(geometry.y);
    const w = Number(geometry.w), h = Number(geometry.h);
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
  }

  function geometryPoints(kind, geometry) {
    if (!geometry) return [];
    if (kind === "room" || kind === "obstacle") {
      const pts = sourcePolygon(geometry);
      if (pts.length) return pts;
      if (allKeys(geometry, ["x", "y", "w", "h"])) return rectanglePolygon(geometry);
    }
    return [];
  }

  function allKeys(value, keys) {
    return keys.every(key => value[key] !== undefined && value[key] !== null);
  }

  function geometryPathD(geometry, kind) {
    const rings = [];
    if (kind === "room" || (kind === "obstacle" && sourcePolygon(geometry).length)) {
      const shell = geometryPoints(kind, geometry);
      if (shell.length >= 3) rings.push(shell);
      if (kind === "room") for (const hole of geometry.holes || []) if (hole.length >= 3) rings.push(hole);
    }
    return rings.map(ring => "M" + ring.map(point => {
      const p = regionPoint(geometry, point[0], point[1]);
      return `${p.x} ${p.y}`;
    }).join("L") + "Z").join(" ");
  }

  function objectNode(kind, object) {
    const q = object.geometry || {}, parent = $("objects");
    let node;
    if (kind === "door") {
      const a = regionPoint(q, q.x1, q.y1), b = regionPoint(q, q.x2, q.y2);
      const dx = b.x - a.x, dy = b.y - a.y, r = Math.hypot(dx, dy);
      node = addSvg("path", {d: `M${a.x} ${a.y}L${b.x} ${b.y} A${r} ${r} 0 0 1 ${a.x - dy} ${a.y + dx} L${a.x} ${a.y}`, fill: "transparent"}, parent, `${kind}:${object.id}`);
    } else if (kind === "wall") {
      const a = regionPoint(q, q.x1, q.y1), b = regionPoint(q, q.x2, q.y2);
      node = addSvg("line", {x1: a.x, y1: a.y, x2: b.x, y2: b.y}, parent, `${kind}:${object.id}`);
    } else if (sourcePolygon(q).length) {
      node = addSvg("path", {d: geometryPathD(q, kind), "fill-rule": "evenodd"}, parent, `${kind}:${object.id}`);
      node.addEventListener("dblclick", event => insertVertexFromEvent(event, object, kind));
    } else if (allKeys(q, ["x", "y", "w", "h"])) {
      const a = regionPoint(q, q.x, q.y), b = regionPoint(q, q.x + q.w, q.y + q.h);
      node = addSvg("rect", {x: Math.min(a.x, b.x), y: Math.min(a.y, b.y),
                             width: Math.abs(b.x - a.x), height: Math.abs(b.y - a.y)}, parent, `${kind}:${object.id}`);
    } else {
      node = addSvg("path", {d: ""}, parent, `${kind}:${object.id}`);
    }
    node.classList.add(kind);
    if (selected && selected.id === object.id && selected.kind === kind) node.classList.add("selected");
    node.addEventListener("click", event => {
      if (!mode && !suppressClick) {
        event.stopPropagation();
        if (!selected || selected.id !== object.id || selected.kind !== kind) select(object, kind);
      }
    });
    return node;
  }

  function select(object, kind) {
    selected = {...clone(object), kind}; activeVertex = null; render();
  }

  function renderChecklist() {
    const box = $("checklist"); box.replaceChildren();
    const approval = state.trace_confirmation?.approval;
    const currentApproval = state.trace_confirmation?.draft_fingerprint === state.draft_fingerprint;
    for (const kind of ["room", "wall", "door", "obstacle"]) for (const object of list(kind)) {
      const label = document.createElement("label"); label.className = "check-item";
      const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.value = `${kind}:${object.id}`;
      checkbox.checked = Boolean(currentApproval && approval?.decisions?.[checkbox.value] === "confirm");
      label.append(checkbox, document.createTextNode((object.label || labels[kind]) + (kind === "door" ? `: ${adjacentNames(object)}` : "")));
      box.append(label);
    }
  }

  function scaleFactor() {
    const scale = state.scale;
    if (!scale?.attested || scale.coordinate_frame !== SOURCE_NATIVE) return null;
    const length = Math.hypot(Number(scale.x2) - Number(scale.x1), Number(scale.y2) - Number(scale.y1));
    const distance = Number(scale.distance);
    if (!(Number.isFinite(length) && length > 0 && Number.isFinite(distance) && distance > 0)) return null;
    return distance / length;
  }

  function unitsStatus() {
    const factor = scaleFactor();
    return factor === null ? "Единицы не подтверждены: размеры показаны в единицах плана (ед.)."
      : `Масштаб подтверждён: 1 ед. = ${factor.toPrecision(6)} м; длины и площади в метрах.`;
  }

  function polygonAreaSource(points) {
    let total = 0;
    for (let i = 0; i < points.length; i++) {
      const a = points[i], b = points[(i + 1) % points.length];
      total += Number(a[0]) * Number(b[1]) - Number(b[0]) * Number(a[1]);
    }
    return Math.abs(total) / 2;
  }

  function polygonCentroidSource(points) {
    let area = 0, cx = 0, cy = 0;
    for (let i = 0; i < points.length; i++) {
      const a = points[i], b = points[(i + 1) % points.length];
      const cross = Number(a[0]) * Number(b[1]) - Number(b[0]) * Number(a[1]);
      area += cross; cx += (Number(a[0]) + Number(b[0])) * cross; cy += (Number(a[1]) + Number(b[1])) * cross;
    }
    if (Math.abs(area) < 1e-18) {
      return points.reduce((p, q) => [p[0] + Number(q[0]) / points.length, p[1] + Number(q[1]) / points.length], [0, 0]);
    }
    return [cx / (3 * area), cy / (3 * area)];
  }

  function edgeList(points) {
    const edges = [];
    for (let i = 0; i < points.length; i++) {
      const a = points[i], b = points[(i + 1) % points.length];
      edges.push({a, b, length: Math.hypot(Number(b[0]) - Number(a[0]), Number(b[1]) - Number(a[1])),
                  mid: [(Number(a[0]) + Number(b[0])) / 2, (Number(a[1]) + Number(b[1])) / 2]});
    }
    return edges;
  }

  function measurementSummary(kind, object) {
    const factor = scaleFactor();
    if (kind === "wall" || kind === "door") {
      const g = object.geometry || {};
      const lengthSource = Math.hypot(Number(g.x2) - Number(g.x1), Number(g.y2) - Number(g.y1));
      return {type: kind, lengthSource, factor,
              text: factor === null ? `Длина: ${lengthSource.toFixed(3)} ед. (масштаб не подтверждён)`
                : `Длина: ${(lengthSource * factor).toFixed(3)} м`};
    }
    if (kind === "room" || kind === "obstacle") {
      const points = geometryPoints(kind, object.geometry || {});
      if (points.length < 3) return {type: kind, text: "Недостаточно вершин"};
      let area = polygonAreaSource(points);
      if (kind === "room") for (const hole of object.geometry?.holes || []) area -= polygonAreaSource(hole);
      area = Math.max(0, area);
      const edges = edgeList(points);
      if (factor === null) {
        return {type: kind, areaSource: area, edges, factor,
                text: `Площадь: ${area.toFixed(3)} ед.² (масштаб не подтверждён); сторон: ${edges.length}`};
      }
      const areaM2 = area * factor * factor;
      const lengths = edges.slice(0, 16).map(edge => (edge.length * factor).toFixed(3)).join(", ") + (edges.length > 16 ? ", …" : "");
      return {type: kind, areaM2, edges, factor,
              text: `Площадь: ${areaM2.toFixed(3)} м²; длины сторон: ${lengths} м`};
    }
    return {type: kind, text: ""};
  }

  function handleRadiusView() {
    const scale = $("viewport").getScreenCTM()?.a || 1;
    return HANDLE_RADIUS_PX / Math.max(0.01, Math.abs(scale));
  }

  function renderSnapOverlay() {
    const group = $("snap-overlay"); group.replaceChildren();
    if (!snapState.active || !snapState.active.point || !previewRegion()) return;
    const p = sourceToView(snapState.active.point.x, snapState.active.point.y);
    const r = handleRadiusView();
    addSvg("circle", {cx: p.x, cy: p.y, r, class: "snap-indicator",
                      "data-snap-type": snapState.active.type}, group);
    addSvg("line", {x1: p.x - r * 1.5, y1: p.y, x2: p.x + r * 1.5, y2: p.y, class: "snap-cross"}, group);
    addSvg("line", {x1: p.x, y1: p.y - r * 1.5, x2: p.x, y2: p.y + r * 1.5, class: "snap-cross"}, group);
  }

  function renderDraft() {
    const overlay = $("editor-overlay"); if (!overlay) return;
    const old = overlay.querySelector("#draft-geometry"); if (old) old.remove();
    if (!points.length) return;
    const viewPoints = points.map(point => sourceToView(point.x, point.y));
    const closed = mode === "room" || mode === "obstacle-polygon";
    const node = addSvg("polyline", {points: viewPoints.map(p => `${p.x},${p.y}`).join(" ")},
      overlay, "draft:drawing");
    node.id = "draft-geometry"; node.classList.add("draft-geometry");
    if (closed && viewPoints.length >= 3) node.setAttribute("points", viewPoints.concat([viewPoints[0]]).map(p => `${p.x},${p.y}`).join(" "));
    const radius = handleRadiusView() * 0.75;
    for (const p of viewPoints) addSvg("circle", {cx: p.x, cy: p.y, r: radius, class: "draft-point"}, overlay);
  }

  function renderCalibrationOverlay(overlay) {
    const scale = state.scale;
    if (scale?.attested && scale.coordinate_frame === SOURCE_NATIVE && previewRegion()) {
      const a = sourceToView(scale.x1, scale.y1), b = sourceToView(scale.x2, scale.y2);
      addSvg("line", {x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: "calibration-line"}, overlay);
      for (const [index, p] of [[1, a], [2, b]]) {
        addSvg("circle", {cx: p.x, cy: p.y, r: handleRadiusView(), class: "calibration-endpoint",
                          "data-endpoint": String(index)}, overlay);
      }
      const mid = {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2};
      const label = addSvg("text", {x: mid.x + 8, y: mid.y - 8, class: "calibration-measure"}, overlay);
      label.textContent = `${Number(scale.distance).toFixed(3)} м`;
    }
    if (mode === "calibrate" && points.length) {
      const vp = points.map(p => sourceToView(p.x, p.y));
      if (vp.length === 2) addSvg("line", {x1: vp[0].x, y1: vp[0].y, x2: vp[1].x, y2: vp[1].y, class: "calibration-draft"}, overlay);
      for (const p of vp) addSvg("circle", {cx: p.x, cy: p.y, r: handleRadiusView() * 0.85, class: "calibration-draft-point"}, overlay);
    }
  }

  function renderMeasurements(overlay) {
    if (mode || !selected || !previewRegion()) return;
    const kind = selected.kind === "obstacle-polygon" ? "obstacle" : selected.kind;
    const info = measurementSummary(kind, selected);
    const factor = info.factor;
    if ((kind === "room" || kind === "obstacle") && Array.isArray(info.edges)) {
      const sourcePoints = geometryPoints(kind, selected.geometry || {});
      if (sourcePoints.length >= 3) {
        const centroid = polygonCentroidSource(sourcePoints);
        const cp = sourceToView(centroid[0], centroid[1]);
        const areaLabel = addSvg("text", {x: cp.x, y: cp.y, class: "measure-label area-label"}, overlay);
        const area = factor === null ? info.areaSource : info.areaM2;
        areaLabel.textContent = factor === null ? `${area.toFixed(3)} ед.²` : `${area.toFixed(3)} м²`;
        if (sourcePoints.length <= MAX_EDGE_LABELS) {
          for (const edge of info.edges) {
            const mp = sourceToView(edge.mid[0], edge.mid[1]);
            const edgeLabel = addSvg("text", {x: mp.x, y: mp.y - 4, class: "measure-label edge-length"}, overlay);
            edgeLabel.textContent = factor === null ? `${edge.length.toFixed(3)} ед.` : `${(edge.length * factor).toFixed(3)} м`;
          }
        }
      }
    } else if ((kind === "wall" || kind === "door") && factor !== null) {
      const g = selected.geometry || {};
      const a = sourceToView(g.x1, g.y1), b = sourceToView(g.x2, g.y2);
      const label = addSvg("text", {x: (a.x + b.x) / 2 + 6, y: (a.y + b.y) / 2 - 6, class: "measure-label edge-length"}, overlay);
      label.textContent = `${(Number(info.lengthSource) * factor).toFixed(3)} м`;
    }
  }

  function renderEditorOverlay() {
    const overlay = $("editor-overlay");
    if (!overlay) return;
    overlay.replaceChildren();
    renderCalibrationOverlay(overlay);
    renderDraft();
    renderMeasurements(overlay);
    if (!selected) return;
    const kind = selected.kind === "obstacle-polygon" ? "obstacle" : selected.kind;
    if (!mode && (kind === "room" || (kind === "obstacle" && sourcePolygon(selected.geometry || {}).length))) {
      const geometry = drag && drag.id === selected.id && drag.kind === kind
        ? {...selected.geometry, points: drag.points} : (selected.geometry || {});
      const pointsView = geometryPoints(kind, geometry).map((point, index) => {
        const viewPoint = sourceToView(point[0], point[1]);
        return {viewPoint, index};
      });
      const radius = handleRadiusView();
      if (drag && drag.id === selected.id && drag.kind === kind) {
        const ghost = addSvg("path", {d: geometryPathD(geometry, kind), class: "drag-ghost"}, overlay);
        ghost.dataset.id = `${kind}:${selected.id}`;
      }
      for (const {viewPoint, index} of pointsView) {
        const handle = addSvg("circle", {cx: viewPoint.x, cy: viewPoint.y, r: radius, class: "vertex-handle"}, overlay);
        handle.dataset.vertexIndex = String(index);
        if (activeVertex && activeVertex.id === selected.id && activeVertex.kind === kind && activeVertex.index === index) {
          handle.classList.add("active-vertex");
        }
        handle.addEventListener("pointerdown", event => startVertexDrag(event, kind, selected, index));
        handle.addEventListener("click", event => { event.stopPropagation(); activeVertex = {kind, id: selected.id, index}; render(); });
      }
    }
  }

  function renderCalibration() {
    const scale = state.scale;
    if (!scale?.attested) {
      $("points").textContent = mode === "calibrate" && points.length ? `Точки масштаба: ${points.length}/2` : "Точки: не выбраны";
      $("calibration").textContent = "Для масштаба выберите две точки на границе исходного плана.";
      return;
    }
    if (scale.coordinate_frame !== SOURCE_NATIVE) {
      $("points").textContent = "Точки масштаба: требуется миграция";
      $("calibration").textContent = "Масштаб подтверждён, но координаты не в исходном frame.";
      return;
    }
    const factor = scaleFactor();
    $("points").textContent = `Точки масштаба: (${Number(scale.x1).toFixed(3)}, ${Number(scale.y1).toFixed(3)}) → (${Number(scale.x2).toFixed(3)}, ${Number(scale.y2).toFixed(3)})`;
    $("calibration").textContent = `Масштаб подтверждён оператором (attested): ${Number(scale.distance).toFixed(3)} м; 1 ед. = ${factor === null ? "—" : factor.toPrecision(6)} м;`;
  }

  function updateSteps() {
    const complete = {
      import: !!state.source_preview && !state.source_error,
      scale: !!state.scale?.attested,
      geometry: list("room").length > 0,
      attributes: list("room").every(o => o.attributes?.category && o.attributes?.purpose && o.attributes?.fire_class),
      readiness: state.readiness?.status === "ready",
      calculation: state.result?.status === "verified",
      results: state.result?.status === "verified"
    };
    document.querySelectorAll("[data-step]").forEach(item => {
      item.classList.toggle("done", !!complete[item.dataset.step]);
      item.classList.toggle("active", !complete[item.dataset.step] && Object.keys(complete).find(key => !complete[key]) === item.dataset.step);
    });
  }

  function renderSnapStatus() {
    const pv = state.source_preview;
    const enabled = $("snap-toggle")?.checked !== false;
    if (!enabled) { $("snap-status").textContent = "Привязка: выключена"; return; }
    const sourceOn = pv?.format === "dxf" && $("snap-source-toggle")?.checked !== false;
    const interOn = $("snap-intersections-toggle")?.checked !== false;
    const parts = [];
    if (sourceOn) parts.push("DXF вершины/рёбра");
    if (interOn) parts.push("пересечения");
    parts.push("разметка");
    const active = snapState.active?.point ? `; захват: ${snapState.active.label}` : "";
    let truncated = Boolean(snapState.combined?.truncated);
    if (!truncated && sourceOn) truncated = Boolean(sourceSnapData().truncated);
    const limitText = truncated ? "; привязка ограничена для крупного плана" : "";
    $("snap-status").textContent = `Привязка: ${parts.join(", ")}${pv?.format === "pdf" ? " (PDF-диагностика не привязывается)" : ""}${limitText}${active}`;
  }

  function render() {
    renderSource();
    $("objects").replaceChildren();
    for (const kind of ["room", "wall", "door", "obstacle"]) list(kind).forEach(object => objectNode(kind, object));
    renderEditorOverlay();
    renderResultOverlay();
    renderChecklist(); renderCalibration(); updateSteps();
    renderSnapOverlay(); renderSnapStatus();
    $("units-status").textContent = unitsStatus();
    $("preview").textContent = state.source_sha256 ? `План загружен · ревизия ${state.source_revision} · ${state.source_preview?.format?.toUpperCase()}` : "План не загружен";
    const diagnosticState = {...state, source_preview: state.source_preview ? {
      ...state.source_preview,
      primitives: Array.isArray(state.source_preview.primitives) ? `[${state.source_preview.primitives.length} primitives]` : [],
      raster_data_uri: state.source_preview.raster_data_uri ? "[raster]" : undefined
    } : null};
    $("details").textContent = JSON.stringify(diagnosticState, null, 2);
    if (selected) {
      $("selection").textContent = `${labels[selected.kind] || labels[selected.kind === "obstacle" ? "obstacle" : "room"]}: ${selected.label || selected.id}`;
      $("attrs").hidden = selected.kind !== "room";
      $("door-editor").hidden = !(selected.kind === "door" || mode === "door");
      if (selected.kind === "room") {
        const attrs = selected.attributes || {};
        $("room-name").value = selected.label || "";
        $("category").value = attrs.category || "";
        $("purpose").value = attrs.purpose || "";
        $("fire").value = attrs.fire_class || "";
      }
      if (selected.kind === "door") {
        $("selection").textContent += `: ${adjacentNames(selected)}`;
        $("door-kind").value = selected.attributes.opening_kind || "internal";
        $("door-width").value = selected.attributes.width ? Number(selected.attributes.width).toFixed(2) : "";
        $("door-passability").checked = selected.attributes.passability_attested === true;
      }
      const info = measurementSummary(selected.kind === "obstacle-polygon" ? "obstacle" : selected.kind, selected);
      $("geometry-info").textContent = info.text || "";
      $("delete-vertex").hidden = !activeVertex;
    } else {
      $("selection").textContent = "Ничего не выбрано";
      $("attrs").hidden = true; $("door-editor").hidden = true;
      $("geometry-info").textContent = "";
      $("delete-vertex").hidden = true;
    }
    const result = state.result;
    $("results").className = `results ${result && result.status !== "verified" ? "bad" : ""}`;
    const readiness = state.readiness;
    $("run").disabled = !(state.trace_confirmation && readiness?.status === "ready");
    $("redraw").hidden = !selected || !["room", "door", "obstacle"].includes(selected.kind);
    document.querySelectorAll(".exports a").forEach(a => {
      if (!a.dataset.url) a.dataset.url = a.getAttribute("href");
      if (result?.status === "verified") a.setAttribute("href", a.dataset.url);
      else a.removeAttribute("href");
    });
    const maxQualifying = result?.report?.evidence?.maximum_checked_qualifying_distance_m;
    const maxQualifyingText = Number.isFinite(maxQualifying) ? maxQualifying.toFixed(3) : "нет подтверждённых данных";
    $("results").textContent = result ? (result.status === "verified"
      ? `Расчёт проверен экспериментально. Позиции: ${result.report?.placement?.selected?.length || 0}; непокрытые области: ${result.report?.placement?.uncovered?.length || 0}; максимальная проверенная квалифицирующая дистанция: ${maxQualifyingText} м. Экспорт доступен.`
      : `Расчёт заблокирован: ${(result.reasons || []).join("; ")}`) :
      readiness ? `Готовность: ${readiness.status === "ready" ? "подтверждена" : "заблокирована"}${(readiness.issues || []).length ? "\n" + readiness.issues.map(issue => `${issue.code}: ${issue.message}${(issue.objects || []).length ? ` (${issue.objects.join(", ")})` : ""}${issue.fix ? ` — ${issue.fix}` : ""}`).join("\n") : ""}` :
        "Результата для текущего снимка нет.";
    $("redraw").textContent = "Изменить контур / проём";
  }

  function renderResultOverlay() {
    const group = $("result-overlay"); group.replaceChildren();
    const report = state.result?.report;
    if (!report || state.result.status !== "verified") return;
    const placement = report.placement || {};
    for (const [index, point] of (placement.selected || []).entries()) {
      const p = metricPoint(point, report); if (!p) continue;
      addSvg("circle", {cx: p.x, cy: p.y, r: 9}, group, `result:extinguisher:${point.candidate_id}`);
      const label = addSvg("text", {x: p.x + 11, y: p.y - 11}, group);
      label.textContent = `ОТ-${index + 1}`;
    }
    const evidenceRegions = Array.isArray(report.evidence?.regions) ? report.evidence.regions : null;
    const routes = evidenceRegions
      ? evidenceRegions.flatMap(region => (region.samples || [])
          .filter(sample => sample.witness && Array.isArray(sample.witness.checked_segments))
          .map(sample => ({sample_id: sample.sample_id, checked_segments: sample.witness.checked_segments})))
      : (report.routes || []);
    for (const route of routes) for (const segment of route.checked_segments || []) {
      const a = metricPoint({x: segment[0][0], y: segment[0][1]}, report);
      const b = metricPoint({x: segment[1][0], y: segment[1][1]}, report);
      if (a && b) {
        const line = addSvg("line", {x1: a.x, y1: a.y, x2: b.x, y2: b.y}, group, "result:route");
        if (route.sample_id) line.dataset.sampleId = route.sample_id;
      }
    }
  }

  function metricPoint(point, report) {
    const scale = Number(report?.scale?.metres_per_unit);
    const bbox = report?.source?.bbox;
    if (!Number.isFinite(scale) || scale <= 0 || !Array.isArray(bbox) || bbox.length !== 4) return null;
    if (!previewRegion()) return null;
    const view = sourceToView(Number(point.x) / scale, Number(point.y) / scale);
    return Number.isFinite(view.x) && Number.isFinite(view.y) ? view : null;
  }

  // --- Snap targets in source-native coordinates ---------------------------------
  function samePoint(a, b, eps = 1e-9) {
    return Math.abs(a.x - b.x) <= eps && Math.abs(a.y - b.y) <= eps;
  }

  function lineIntersection(a, b, c, d) {
    const r = {x: b.x - a.x, y: b.y - a.y}, s = {x: d.x - c.x, y: d.y - c.y};
    const denom = r.x * s.y - r.y * s.x;
    if (Math.abs(denom) < 1e-12) return null;
    const qp = {x: c.x - a.x, y: c.y - a.y};
    const t = (qp.x * s.y - qp.y * s.x) / denom;
    const u = (qp.x * r.y - qp.y * r.x) / denom;
    if (t < -1e-9 || t > 1 + 1e-9 || u < -1e-9 || u > 1 + 1e-9) return null;
    return {x: a.x + t * r.x, y: a.y + t * r.y};
  }

  function projectOnSegment(p, a, b) {
    const dx = b.x - a.x, dy = b.y - a.y;
    if (a.x === b.x) return {x: a.x, y: Math.max(Math.min(a.y, b.y), Math.min(p.y, Math.max(a.y, b.y)))};
    if (a.y === b.y) return {x: Math.max(Math.min(a.x, b.x), Math.min(p.x, Math.max(a.x, b.x))), y: a.y};
    const len2 = dx * dx + dy * dy;
    if (len2 <= 0) return {x: a.x, y: a.y};
    const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2));
    return {x: a.x + t * dx, y: a.y + t * dy};
  }

  function addTargetSegment(list, a, b, owner) {
    if (!Number.isFinite(a.x) || !Number.isFinite(a.y) || !Number.isFinite(b.x) || !Number.isFinite(b.y)) return;
    if (samePoint(a, b)) return;
    list.push({a, b, owner});
  }

  function sourceSnapData() {
    const p = state.source_preview;
    if (!p || p.format !== "dxf" || !previewRegion()) return {vertices: [], segments: [], truncated: false};
    const key = `${state.source_sha256}|${p.width}|${p.height}|${JSON.stringify(p.region)}`;
    if (snapState.source && snapState.source.key === key) return snapState.source;
    const region = previewRegion();
    const fromDisplay = (x, y) => ({x: region.x + Number(x), y: region.y + region.h - Number(y)});
    const vertices = [], segments = [];
    let truncated = false;
    for (const item of p.primitives || []) {
      if (segments.length >= MAX_SOURCE_SNAP_SEGMENTS || vertices.length >= MAX_SOURCE_SNAP_VERTICES) {
        truncated = true; break;
      }
      if (item.kind === "line") {
        const a = fromDisplay(item.x1, item.y1), b = fromDisplay(item.x2, item.y2);
        vertices.push(a, b); addTargetSegment(segments, a, b, null);
      } else if (item.kind === "polyline") {
        const pts = (item.points || []).map(pt => fromDisplay(pt[0], pt[1]));
        vertices.push(...pts);
        for (let i = 1; i < pts.length; i++) addTargetSegment(segments, pts[i - 1], pts[i], null);
        if (item.closed && pts.length > 2) addTargetSegment(segments, pts[pts.length - 1], pts[0], null);
      } else if (item.kind === "rect") {
        const pts = [[item.x, item.y], [item.x + item.w, item.y], [item.x + item.w, item.y + item.h], [item.x, item.y + item.h]].map(pt => fromDisplay(pt[0], pt[1]));
        vertices.push(...pts);
        for (let i = 0; i < 4; i++) addTargetSegment(segments, pts[i], pts[(i + 1) % 4], null);
      } else if (item.kind === "circle") {
        const c = fromDisplay(item.cx, item.cy);
        const r = Number(item.r);
        vertices.push(c,
          {x: c.x + r, y: c.y}, {x: c.x - r, y: c.y},
          {x: c.x, y: c.y + r}, {x: c.x, y: c.y - r});
      }
    }
    snapState.source = {key, vertices, segments, truncated};
    return snapState.source;
  }

  function userSnapData() {
    const fingerprint = state.draft_fingerprint || sourceRenderKey;
    if (snapState.user && snapState.user.key === fingerprint) return snapState.user;
    const vertices = [], segments = [];
    for (const kind of ["room", "wall", "door", "obstacle"]) {
      for (const obj of list(kind)) {
        const q = obj.geometry || {};
        const owner = `${kind}:${obj.id}`;
        if (kind === "wall" || kind === "door") {
          const a = {x: Number(q.x1), y: Number(q.y1)}, b = {x: Number(q.x2), y: Number(q.y2)};
          vertices.push({...a, owner}, {...b, owner}); addTargetSegment(segments, a, b, owner);
        } else {
          const pts = geometryPoints(kind, q).map(p => ({x: Number(p[0]), y: Number(p[1]), owner}));
          if (kind === "room") for (const hole of q.holes || []) {
            for (let i = 0; i < hole.length; i++) {
              const a = {x: Number(hole[i][0]), y: Number(hole[i][1])}, b = {x: Number(hole[(i + 1) % hole.length][0]), y: Number(hole[(i + 1) % hole.length][1])};
              vertices.push({...a, owner}); addTargetSegment(segments, a, b, owner);
            }
          }
          vertices.push(...pts);
          for (let i = 0; i < pts.length; i++) {
            addTargetSegment(segments, pts[i], pts[(i + 1) % pts.length], owner);
          }
        }
      }
    }
    snapState.user = {key: fingerprint, vertices, segments};
    return snapState.user;
  }

  function combinedSnapData() {
    const source = sourceSnapData(), user = userSnapData();
    const key = `${sourceSnapDataKey(source)}|${user.key}|${$("snap-source-toggle")?.checked}|${$("snap-intersections-toggle")?.checked}`;
    if (snapState.combined && snapState.combined.key === key) return snapState.combined;
    const sourceOn = state.source_preview?.format === "dxf" && $("snap-source-toggle")?.checked !== false;
    const interOn = $("snap-intersections-toggle")?.checked !== false;
    const vertices = [...user.vertices, ...(sourceOn ? source.vertices.map(p => ({...p, owner: null})) : [])];
    const segments = [...user.segments, ...(sourceOn ? source.segments : [])];
    const intersections = [];
    let truncated = Boolean(source.truncated);
    if (interOn) {
      if (segments.length <= MAX_INTERSECTION_SEGMENTS) {
        for (let i = 0; i < segments.length && intersections.length < MAX_SNAP_INTERSECTIONS; i++) {
          for (let j = i + 1; j < segments.length && intersections.length < MAX_SNAP_INTERSECTIONS; j++) {
            if (segments[i].owner && segments[i].owner === segments[j].owner) continue;
            const p = lineIntersection(segments[i].a, segments[i].b, segments[j].a, segments[j].b);
            if (p) intersections.push({x: p.x, y: p.y, owner: null});
          }
        }
        if (intersections.length >= MAX_SNAP_INTERSECTIONS) truncated = true;
      } else {
        truncated = true;
      }
    }
    snapState.combined = {key, vertices, segments, intersections, truncated, sourceOn, interOn};
    return snapState.combined;
  }

  function sourceSnapDataKey(source) {
    return `${source.vertices.length}|${source.segments.length}|${source.truncated}`;
  }

  function querySnap(raw, options = {}) {
    const exclude = options.excludeOwner || null;
    if ($("snap-toggle")?.checked === false || !previewRegion()) return null;
    const t = viewTransform();
    const ctmScale = $("viewport").getScreenCTM()?.a || 1;
    const tolerance = SNAP_TOLERANCE_PX / Math.max(1e-9, t.k * Math.abs(ctmScale));
    const data = combinedSnapData();
    const closestEdgeOnly = mode === "door";
    let best = null, bestPoint = null, bestEdge = null;
    const consider = (point, type, label, owner, rank) => {
      if (owner && exclude && owner === exclude) return;
      if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) return;
      const distance = Math.hypot(point.x - raw.x, point.y - raw.y);
      if (distance > tolerance) return;
      const candidate = {point: {x: point.x, y: point.y}, type, label, owner, distance, rank};
      if (!best || distance < best.distance - 1e-12 ||
          (Math.abs(distance - best.distance) <= 1e-12 && rank < best.rank)) best = candidate;
      if (type === "edge") {
        if (!bestEdge || distance < bestEdge.distance) bestEdge = candidate;
      } else if (!bestPoint || distance < bestPoint.distance - 1e-12 ||
                 (Math.abs(distance - bestPoint.distance) <= 1e-12 && rank < bestPoint.rank)) {
        bestPoint = candidate;
      }
    };
    const considerPoint = (point, type, label, owner) =>
      consider(point, type, label, owner, type === "vertex" ? 0 : type === "intersection" ? 1 : 0);
    const considerEdge = (p, label, owner) => consider(p, "edge", label, owner, 2);
    for (const vertex of data.vertices) considerPoint(vertex, "vertex", vertex.owner ? "вершина разметки" : "вершина DXF", vertex.owner);
    if (data.sourceOn) for (const segment of data.segments) {
      if (segment.owner === null) considerEdge(projectOnSegment(raw, segment.a, segment.b), "ребро DXF", null);
    }
    for (const segment of userSnapData().segments) {
      if (segment.owner && exclude && segment.owner === exclude) continue;
      considerEdge(projectOnSegment(raw, segment.a, segment.b), "ребро разметки", segment.owner);
    }
    if (data.interOn) for (const point of data.intersections) considerPoint(point, "intersection", "пересечение", null);
    if (options.includeDraft && points.length) {
      for (const p of points) considerPoint(p, "vertex", "вершина черновика", null);
    }
    return closestEdgeOnly ? best : (bestPoint || bestEdge);
  }

  function updateSnap(raw, options = {}) {
    const snap = querySnap(raw, options);
    if (snap) {
      snapState.active = {point: snap.point, type: snap.type, label: snap.label};
      renderSnapOverlay(); renderSnapStatus();
      return snap.point;
    }
    snapState.active = null; renderSnapOverlay(); renderSnapStatus();
    return raw;
  }

  function clearSnapIndicator() {
    snapState.active = null; renderSnapOverlay(); renderSnapStatus();
  }

  function orthoActive() {
    return Boolean($("ortho-toggle")?.checked || shiftDown);
  }

  function constrainOrtho(point, previous) {
    if (!previous || !orthoActive()) return point;
    const dx = point.x - previous.x, dy = point.y - previous.y;
    return Math.abs(dx) >= Math.abs(dy) ? {x: point.x, y: previous.y} : {x: previous.x, y: point.y};
  }

  function drawingPrevious() {
    if (mode === "room" || mode === "obstacle-polygon") return points.length ? points[points.length - 1] : null;
    if (["wall", "door"].includes(mode)) return points.length ? points[0] : null;
    return null;
  }

  function snappedEventPoint(event, options = {}) {
    let source = insideSource(eventToSource(event));
    const previous = options.applyOrtho ? drawingPrevious() : null;
    const snap = updateSnap(source, options);
    source = snap || source;
    if (previous) source = constrainOrtho(source, previous);
    return insideSource(source);
  }

  // --- Direct vertex editing ----------------------------------------------------
  function startVertexDrag(event, kind, object, index) {
    if (event.button !== 0) return;
    event.preventDefault(); event.stopPropagation();
    activeVertex = {kind, id: object.id, index};
    const nativePoints = geometryPoints(kind, object.geometry || {}).map(p => [Number(p[0]), Number(p[1])]);
    if (nativePoints.length < 3) return;
    suppressClick = true;
    drag = {kind, id: object.id, index, pointerId: event.pointerId,
            points: clone(nativePoints), original: clone(object), moved: false};
    try { event.currentTarget.setPointerCapture?.(event.pointerId); } catch (_) {}
    render();
  }

  function handleDragMove(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    event.preventDefault();
    let source = insideSource(eventToSource(event));
    const snap = updateSnap(source, {excludeOwner: `${drag.kind}:${drag.id}`});
    source = snap || source;
    drag.points[drag.index] = [source.x, source.y];
    drag.moved = true;
    const old = selected?.geometry ? clone(selected.geometry) : {};
    old.points = drag.points.map(point => [Number(point[0]), Number(point[1])]);
    old.coordinate_frame = SOURCE_NATIVE;
    selected.geometry = old;
    renderEditorOverlay();
    $("geometry-info").textContent = measurementSummary(drag.kind, selected).text || "";
  }

  async function finishDrag(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const active = drag;
    drag = null;
    try { event.currentTarget?.releasePointerCapture?.(event.pointerId); } catch (_) {}
    if (!active.moved) { suppressClick = false; render(); return; }
    const geometry = clone(active.original.geometry);
    geometry.points = active.points.map(point => [Number(point[0]), Number(point[1])]);
    geometry.coordinate_frame = SOURCE_NATIVE;
    try {
      await mutate({kind: active.kind, action: "update", object_id: active.id,
                    geometry, label: active.original.label, attributes: active.original.attributes});
      status(`Сохранено: ${labels[active.kind]}`);
    } catch (error) { status(error.message); render(); }
    suppressClick = false;
  }

  function projectSourceOnEdges(source, points) {
    let best = null;
    for (let i = 0; i < points.length; i++) {
      const a = {x: Number(points[i][0]), y: Number(points[i][1])};
      const b = {x: Number(points[(i + 1) % points.length][0]), y: Number(points[(i + 1) % points.length][1])};
      const p = projectOnSegment(source, a, b);
      const distance = Math.hypot(p.x - source.x, p.y - source.y);
      if (!best || distance < best.distance) best = {index: i, point: p, distance};
    }
    return best;
  }

  function insertVertexFromEvent(event, object, kind) {
    if (!selected || selected.id !== object.id || !["room", "obstacle"].includes(kind)) return;
    event.preventDefault(); event.stopPropagation();
    const raw = eventToSource(event);
    if (!previewRegion()) return;
    const points = geometryPoints(kind, object.geometry || {});
    if (points.length < 3) return;
    const snap = querySnap(insideSource(raw), {excludeOwner: `${kind}:${object.id}`});
    const target = snap ? snap.point : null;
    // Insert on the nearest edge; if snapping finds an intersection/vertex close to that edge, use it.
    const nearest = projectSourceOnEdges(raw, points);
    if (!nearest) return;
    let insertion = nearest.point;
    if (target) {
      const a = {x: Number(points[nearest.index][0]), y: Number(points[nearest.index][1])};
      const b = {x: Number(points[(nearest.index + 1) % points.length][0]), y: Number(points[(nearest.index + 1) % points.length][1])};
      const onEdge = projectOnSegment(target, a, b);
      if (Math.hypot(onEdge.x - target.x, onEdge.y - target.y) < 1e-6) insertion = target;
    }
    const next = points.map(p => [Number(p[0]), Number(p[1])]);
    next.splice(nearest.index + 1, 0, [insertion.x, insertion.y]);
    if (next.some((point, index) => next.findIndex(other => Math.abs(other[0] - point[0]) < 1e-9 && Math.abs(other[1] - point[1]) < 1e-9) !== index)) {
      status("Вершина уже существует"); return;
    }
    const geometry = clone(object.geometry);
    geometry.points = next; geometry.coordinate_frame = SOURCE_NATIVE;
    mutate({kind, action: "update", object_id: object.id, geometry,
            label: object.label, attributes: object.attributes})
      .then(() => status("Вершина добавлена"))
      .catch(error => status(error.message));
  }

  function deleteActiveVertex() {
    if (!selected || !activeVertex) return;
    const kind = activeVertex.kind;
    if (!["room", "obstacle"].includes(kind) || selected.kind !== kind || selected.id !== activeVertex.id) return;
    const points = geometryPoints(kind, selected.geometry || {});
    if (points.length <= 3) { status("Нужно минимум три вершины"); return; }
    const next = points.map(p => [Number(p[0]), Number(p[1])]);
    next.splice(activeVertex.index, 1);
    const geometry = clone(selected.geometry);
    geometry.points = next; geometry.coordinate_frame = SOURCE_NATIVE;
    const object = clone(selected);
    activeVertex = null;
    mutate({kind, action: "update", object_id: object.id, geometry,
            label: object.label, attributes: object.attributes})
      .then(() => status("Вершина удалена"))
      .catch(error => status(error.message));
  }

  // --- Drawing and mutations -----------------------------------------------------
  async function load() {
    const body = await fetch("/api/session").then(response => response.json());
    const sameSource = state.source_sha256 === body.state.source_sha256 &&
      state.source_revision === body.state.source_revision && state.name === body.state.name;
    if (!sameSource || state.draft_fingerprint !== body.draft_fingerprint) resetTool();
    if (!sameSource) { $("diagnostic-vectors").checked = false; sourceRenderKey = ""; }
    nonce = body.nonce; state = body.state; state.draft_fingerprint = body.draft_fingerprint;
    clearSnapCache();
    const current = sameSource && selected && list(selected.kind).find(obj => obj.id === selected.id);
    selected = current ? {...current, kind: selected.kind} : null;
    if (selected) activeVertex = null;
    render();
  }

  function resetTool() {
    points = []; mode = ""; editing = null; activeVertex = null; drag = null;
    if ($("door-editor") && selected?.kind !== "door") $("door-editor").hidden = true;
    if ($("close-room")) $("close-room").hidden = true;
    if ($("cancel-drawing")) $("cancel-drawing").hidden = true;
    if ($("points")) $("points").textContent = "Точки: не выбраны";
    if ($("active-tool")) $("active-tool").textContent = "Инструмент: выбор";
    clearSnapIndicator(); renderDraft();
  }

  async function mutate(payload) {
    const updated = await api("/api/object", {method: "POST", body: JSON.stringify({...payload, draft_version: state.draft_version})});
    const obj = payload.action === "delete" ? null : payload.object_id ?
      updated[`${payload.kind}s`].find(o => o.id === payload.object_id) : updated[`${payload.kind}s`].at(-1);
    selected = obj ? {...obj, kind: payload.kind} : null;
    resetTool(); await load();
  }

  function start(kind, object = null) {
    resetTool();
    mode = kind === "obstacle-polygon" ? "obstacle-polygon" : kind;
    editing = object;
    if (mode === "door") {
      $("door-editor").hidden = false;
      if (!(selected?.kind === "door" && editing)) {
        $("door-kind").value = "internal";
        $("door-width").value = "";
        $("door-passability").checked = false;
      }
    }
    $("active-tool").textContent = `Инструмент: ${labels[mode] || "выбор"}`;
    $("close-room").hidden = !["room", "obstacle-polygon"].includes(mode);
    $("close-room").textContent = mode === "obstacle-polygon" ? "Замкнуть препятствие" : "Замкнуть комнату";
    $("cancel-drawing").hidden = !mode;
    status(mode === "room" || mode === "obstacle-polygon" ? "Выберите вершины и замкните контур"
      : mode === "calibrate" ? "Выберите две точки масштаба" : "Выберите точки");
    renderEditorOverlay();
  }

  async function finish(geometry) {
    const kind = mode === "obstacle-polygon" ? "obstacle" : mode;
    const payloadKind = mode === "obstacle-polygon" ? "obstacle" : mode;
    try {
      await mutate({kind: payloadKind, geometry,
        label: editing?.label || (mode === "obstacle-polygon" ? "Препятствие" : `${labels[kind]} ${list(payloadKind).length + 1}`),
        ...(editing ? {action: "update", object_id: editing.id, attributes: kind === "door" ? {} : editing.attributes}
                    : (kind === "door" ? {attributes: {opening_kind: $("door-kind").value}} : {}))});
      status(`Сохранено: ${labels[kind]}`);
    } catch (error) { status(error.message); render(); }
  }

  function classifyFileForControls() {
    syncPdfControls();
  }

  $("file").addEventListener("change", classifyFileForControls);
  $("diagnostic-vectors").addEventListener("change", () => renderSource(true));
  for (const id of ["snap-toggle", "snap-source-toggle", "snap-intersections-toggle", "ortho-toggle"]) {
    $(id)?.addEventListener("change", () => { if (id === "snap-toggle") clearSnapIndicator(); renderSnapStatus(); });
  }
  function isEditableTarget(target) {
    return target instanceof Element && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);
  }

  document.addEventListener("keydown", event => {
    if (event.key === "Shift") { shiftDown = true; }
    const editingText = isEditableTarget(event.target) || isEditableTarget(document.activeElement);
    if (!editingText && !mode && !event.altKey && !event.ctrlKey && !event.metaKey) {
      if ((event.key === "Delete" || event.key === "Backspace") && activeVertex) {
        event.preventDefault(); deleteActiveVertex(); return;
      }
      if (event.key === "Delete" && selected) {
        event.preventDefault(); deleteSelectedObject(); return;
      }
    }
    if (event.key === "Escape" && mode) { resetTool(); renderOverlayOnly(); status("Ввод отменён"); }
  });
  document.addEventListener("keyup", event => { if (event.key === "Shift") { shiftDown = false; } });

  function renderOverlayOnly() {
    renderEditorOverlay(); renderSnapOverlay(); renderCalibration();
  }

  $("upload").onclick = async () => {
    try {
      const file = $("file").files[0]; if (!file) return status("Выберите PDF или DXF");
      syncPdfControls();
      const keys = ["x", "y", "w", "h"], inputs = keys.map(k => $(`region-${k}`));
      const isPdf = /\.pdf$/i.test(file.name);
      const region = inputs.every(el => el.value === "" && !el.validity.badInput) ? null :
        Object.fromEntries(keys.map((k, i) => [k, inputs[i].valueAsNumber]));
      const bytes = new Uint8Array(await file.arrayBuffer()); let binary = ""; bytes.forEach(byte => binary += String.fromCharCode(byte));
      $("import-progress").textContent = "Загрузка выполняется: проверяем план…";
      const payload = {filename: file.name, content_b64: btoa(binary), page: Number($("page").value), region, rotation: 0};
      const invalidRegion = region && (!Object.values(region).every(Number.isFinite) || region.w <= 0 || region.h <= 0 ||
        (isPdf && (region.x < 0 || region.y < 0)));
      if (invalidRegion) {
        try { await api("/api/source", {method: "POST", body: JSON.stringify(payload)}); } catch (_) {}
        throw Error("Введите все четыре координаты области: ширина и высота положительны, начало PDF неотрицательно");
      }
      const result = await api("/api/source", {method: "POST", body: JSON.stringify(payload)});
      selected = null; resetTool(); sourceRenderKey = ""; await load();
      $("import-progress").textContent = "План загружен; исходник сохранён неизменяемым";
      status(`Ревизия ${result.source_revision} загружена`);
    } catch (error) {
      await load(); $("import-progress").textContent = `Ошибка импорта: ${error.message}`; status(error.message);
    }
  };
  $("new").onclick = async () => { state = await api("/api/project", {method: "POST", body: JSON.stringify({name: $("name").value})}); selected = null; sourceRenderKey = ""; resetTool(); render(); status("Новый черновик создан"); };
  $("reload").onclick = () => load().catch(error => status(error.message));
  $("save").onclick = () => api("/api/project/save", {method: "POST"}).then(() => status("Сохранено атомарно")).catch(error => status(error.message));
  document.querySelectorAll("[data-mode]").forEach(button => button.onclick = () => start(button.dataset.mode));
  $("redraw").onclick = () => {
    if (!selected) return;
    if (selected.kind === "obstacle" && sourcePolygon(selected.geometry || {}).length) start("obstacle-polygon", selected);
    else start(selected.kind, selected);
  };
  $("cancel-drawing").onclick = () => { resetTool(); renderOverlayOnly(); status("Ввод отменён"); };
  $("close-room").onclick = () => {
    if (points.length < 3) return status("Нужно минимум три вершины");
    if (mode === "obstacle-polygon") {
      finish({points: points.map(p => [p.x, p.y]), holes: [], shape: "polygon", coordinate_frame: SOURCE_NATIVE});
    } else if (mode === "room") {
      finish({points: points.map(p => [p.x, p.y]), holes: editing?.geometry.holes || [], coordinate_frame: SOURCE_NATIVE});
    }
  };
  $("plan").addEventListener("click", async event => {
    if (suppressClick) { suppressClick = false; return; }
    if (!mode) { if (!event.target.closest?.(".vertex-handle")) { selected = null; activeVertex = null; render(); } return; }
    let point;
    try {
      point = snappedEventPoint(event, {
        includeDraft: true,
        excludeOwner: editing ? `${mode === "obstacle-polygon" ? "obstacle" : mode}:${editing.id}` : null,
        applyOrtho: ["room", "obstacle-polygon", "wall", "door"].includes(mode),
      });
    } catch (error) { return status(error.message); }
    if (mode === "calibrate") {
      if (points.length === 2) points = [];
      points.push(point);
      $("points").textContent = `Точки масштаба: ${points.length}/2`;
      renderOverlayOnly();
      return;
    }
    if (mode === "room" || mode === "obstacle-polygon") {
      points.push(point); renderOverlayOnly();
      return status(`Вершин: ${points.length}; площадь: ${polygonAreaSource(points.map(p => [p.x, p.y])).toFixed(3)} ед.²`);
    }
    if (mode === "obstacle") {
      points.push(point);
      if (points.length < 2) { renderOverlayOnly(); return status("Выберите второй угол прямоугольника"); }
      const a = points.shift(), b = points.shift();
      const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
      const w = Math.abs(b.x - a.x), h = Math.abs(b.y - a.y);
      if (!(w > 0 && h > 0)) { status("Некорректная геометрия объекта"); renderOverlayOnly(); return; }
      await finish({x, y, w, h, shape: "rectangle", coordinate_frame: SOURCE_NATIVE});
      renderOverlayOnly();
      return;
    }
    points.push(point);
    if (points.length < 2) { renderOverlayOnly(); return status("Выберите вторую точку"); }
    const a = points.shift(), b = points.shift();
    await finish({x1: a.x, y1: a.y, x2: b.x, y2: b.y, coordinate_frame: SOURCE_NATIVE});
    renderOverlayOnly();
  });

  $("plan").addEventListener("dblclick", event => {
    if (mode || !selected) return;
    event.preventDefault();
  });
  $("plan").addEventListener("pointermove", event => {
    if (drag) {
      try { handleDragMove(event); } catch (_) { clearSnapIndicator(); }
      return;
    }
    if (!mode || !previewRegion()) return;
    if (mode === "calibrate") {
      // Show snap indicator while calibrating too.
      try { updateSnap(insideSource(eventToSource(event)), {includeDraft: false}); } catch (_) { clearSnapIndicator(); }
      return;
    }
    try {
      updateSnap(insideSource(eventToSource(event)), {
        includeDraft: ["room", "obstacle-polygon"].includes(mode),
        excludeOwner: editing ? `${mode === "obstacle-polygon" ? "obstacle" : mode}:${editing.id}` : null
      });
    } catch (_) { clearSnapIndicator(); }
  });
  $("plan").addEventListener("pointerup", event => { if (drag) finishDrag(event); });
  $("plan").addEventListener("pointercancel", event => { if (drag) { drag = null; suppressClick = false; render(); } });
  $("plan").addEventListener("pointerleave", () => { if (!drag) clearSnapIndicator(); });

  async function deleteSelectedObject() {
    if (!selected) return;
    const object = clone(selected);
    try {
      await mutate({kind: object.kind, action: "delete", object_id: object.id, geometry: {}});
      status("Объект удалён");
    } catch (error) { status(error.message); }
  }
  $("delete").onclick = deleteSelectedObject;
  $("delete-vertex").onclick = deleteActiveVertex;
  $("undo").onclick = () => api("/api/undo", {method: "POST"}).then(async result => {
    const prior = selected && result[`${selected.kind}s`].find(o => o.id === selected.id);
    selected = prior ? {...prior, kind: selected.kind} : null; resetTool(); await load(); status("Отменено; подтверждение сброшено");
  }).catch(error => status(error.message));
  $("door-save").onclick = () => selected && mutate({kind: "door", action: "update", object_id: selected.id,
    geometry: selected.geometry, label: selected.label,
    attributes: {passability_attested: $("door-passability").checked,
                 opening_kind: $("door-kind").value}})
    .then(() => status("Проходимость сохранена")).catch(error => status(error.message));
  $("attrs-save").onclick = () => selected && mutate({kind: "room", object_id: selected.id, action: "update",
    geometry: selected.geometry, label: $("room-name").value.trim(),
    attributes: {category: $("category").value.trim(), purpose: $("purpose").value.trim(), fire_class: $("fire").value.trim()}})
    .then(() => status("Атрибуты помещения сохранены")).catch(error => status(error.message));
  $("scale").onclick = async () => {
    const distance = Number($("dist").value);
    if (mode !== "calibrate" || points.length !== 2 || !(distance > 0)) return status("Выберите две точки и введите расстояние");
    try {
      await api("/api/scale", {method: "POST", body: JSON.stringify({
        x1: points[0].x, y1: points[0].y, x2: points[1].x, y2: points[1].y,
        distance, attested: true, coordinate_frame: SOURCE_NATIVE})});
      resetTool(); await load(); status("Масштаб attested: подтверждён оператором");
    } catch (error) { status(error.message); }
  };
  $("settings").onclick = async () => { try { await api("/api/settings", {method: "POST", body: JSON.stringify({profile: $("profile").value})}); await load(); status("Профиль сохранён явно"); } catch (error) { status(error.message); } };
  function review() {
    const decisions = Object.fromEntries([...document.querySelectorAll("#checklist input:checked")].map(input => [input.value, "confirm"]));
    return {reviewer: $("reviewer").value, scope: $("scope").value, decisions,
            source_sha256: state.source_sha256, source_revision: state.source_revision,
            draft_fingerprint: state.draft_fingerprint || ""};
  }
  $("readiness").onclick = async () => {
    try {
      state.readiness = await api("/api/readiness", {method: "POST", body: JSON.stringify(review())});
      $("results").textContent = state.readiness.status === "ready" ? `Готовность подтверждена. Связанных проёмов: ${state.readiness.portals.length}`
        : state.readiness.issues.map(i => `${i.code}: ${i.message}${(i.objects || []).length ? ` (${i.objects.join(", ")})` : ""}. ${i.fix}`).join("\n");
      status($("results").textContent);
    } catch (error) { status(error.message); }
  };
  $("trace").onclick = async () => {
    try { await api("/api/trace", {method: "POST", body: JSON.stringify({confirmed: true, ...review()})}); await load(); status("Текущий снимок явно подтверждён оператором"); }
    catch (error) { status(error.message); }
  };
  $("run").onclick = async () => {
    try { const result = await api("/api/run", {method: "POST"}); await load(); status(result.status === "verified" ? "Размещение проверено (экспериментальное)" : `Расчёт BLOCKED: ${(result.reasons || []).join("; ")}`); }
    catch (error) { status(error.message); }
  };
  $("fit").onclick = () => {
    view = {scale: 1, x: 0, y: 0}; $("viewport").removeAttribute("transform");
    renderEditorOverlay(); renderSnapOverlay(); renderSnapStatus();
  };
  $("zoom-in").onclick = () => zoom(1.2); $("zoom-out").onclick = () => zoom(1 / 1.2);
  function applyView() { $("viewport").setAttribute("transform", `translate(${view.x} ${view.y}) scale(${view.scale})`); }
  function redrawViewOverlays() {
    renderEditorOverlay(); renderSnapOverlay(); renderSnapStatus();
  }
  function zoom(factor) { view.scale *= factor; applyView(); redrawViewOverlays(); }
  let pan = null;
  const plan = $("plan");
  function planPoint(e) { return new DOMPoint(e.clientX, e.clientY).matrixTransform(plan.getScreenCTM().inverse()); }
  function zoomAt(factor, anchor) {
    const nextScale = Math.min(20, Math.max(0.25, view.scale * factor));
    const applied = nextScale / view.scale;
    if (!Number.isFinite(applied) || applied <= 0 || Math.abs(applied - 1) < 1e-12) return;
    view.x = anchor.x - (anchor.x - view.x) * applied;
    view.y = anchor.y - (anchor.y - view.y) * applied;
    view.scale = nextScale;
    applyView(); redrawViewOverlays();
  }
  plan.addEventListener("wheel", event => {
    if (!previewRegion()) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1;
    const delta = Math.max(-600, Math.min(600, (Number(event.deltaY) || 0) * unit));
    if (!delta) return;
    zoomAt(Math.exp(-delta * 0.0015), planPoint(event));
  }, {passive: false});
  plan.addEventListener("pointerdown", e => {
    if (e.button !== 1) return;
    e.preventDefault(); plan.setPointerCapture(e.pointerId);
    pan = {start: planPoint(e), x: view.x, y: view.y, id: e.pointerId};
  });
  plan.addEventListener("pointermove", e => {
    if (pan?.id !== e.pointerId) return;
    const p = planPoint(e);
    view.x = pan.x + p.x - pan.start.x; view.y = pan.y + p.y - pan.start.y; applyView();
  });
  plan.addEventListener("lostpointercapture", () => { pan = null; });

  load().then(() => document.body.dataset.ready = "true").catch(error => status(error.message));
})();
