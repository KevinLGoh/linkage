// Every status, count and claim comes from the payload, computed in Python at each cutoff; nothing here derives them,
// so the page cannot show what was not yet public. Filing text is untrusted and only ever set as textContent.
// The canvas half: data, scene, layout, drawing, camera and pointer. `page()` joins it with app.js in one closure.
  const DATA = JSON.parse(document.getElementById("graph-data").textContent);
  const PALETTE = ["#9b87f5", "#62c5c3", "#db819f", "#77bd86", "#d19a65", "#7898d5", "#b987d8", "#c9c46a", "#5fa8d3",
    "#e07a5f", "#8ab17d", "#c77dff"];
  const NO_COMMUNITY = "#5d5a63";
  const STATUS_STROKE = { active: "rgba(160,155,175,.42)", stale: "rgba(150,146,158,.26)", ended: "rgba(224,133,124,.62)",
    conflicted: "rgba(227,185,96,.7)", proposed: "rgba(127,167,224,.5)" };
  const TYPE_STROKE = { competes_with: "rgba(219,129,159,.36)", partners_with: "rgba(119,189,134,.4)", owns: "rgba(120,152,213,.34)" };
  const TYPE_LABEL = { supplies_to: "Supplies to", owns: "Owns", competes_with: "Competes with", partners_with: "Partners with" };
  const DIRECTED = new Set(["supplies_to", "owns"]);
  const SETTLE = 0.3;

  const $ = (id) => document.getElementById(id);
  const canvas = $("graph");
  const ctx = canvas.getContext("2d");
  const view = { width: 0, height: 0, dpr: 1, x: 0, y: 0, scale: 0.8 };
  const nodeCache = new Map();
  // The view is the filing years from `from` to `index - 1`: knowable at cutoff `index`, kept to claims available on or
  // after cutoff `from`. It opens on every year. With a single cutoff there is no year, and `from` is null: that cutoff alone.
  const ui = { index: DATA.snapshots.length - 1, from: DATA.snapshots.length > 1 ? 0 : null, query: "", statuses: null, types: new Set(DATA.community_types),
    hover: null, pinned: null, playing: null, replay: null, replayLabel: "", single: false, lastRange: null };
  let scene = { nodes: [], edges: [], byId: new Map(), edgeById: new Map(), adjacency: new Map() };
  let heat = 0;
  let version = 0;
  let dirty = true;
  const pointer = { down: null, moved: false, dragging: null, panning: false };

  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat(Infinity)) if (child !== null && child !== undefined && child !== false)
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    return node;
  };
  const hash = (text) => { let h = 0; for (const c of text) h = ((h << 5) - h + c.charCodeAt(0)) | 0; return Math.abs(h); };
  const day = (iso) => iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "";
  const keyOf = (item) => item ? `${item.kind}:${item.data.id}` : "";
  const colourOf = (node) => node.colour === null || node.colour === undefined ? NO_COMMUNITY : PALETTE[node.colour % PALETTE.length];
  const snapshot = () => DATA.snapshots[ui.index];
  const CLAIM_TIME = new Map(Object.entries(DATA.claims).map(([id, claim]) =>
    [Number(id), Date.parse((DATA.documents[claim.document_id] || {}).available_at)]));
  // A range keeps the view knowable at its end and shows only evidence that became public on or after its start, so
  // every claim it can show was already in the end cutoff's snapshot.
  const rangeStart = () => ui.from === null ? null : Date.parse(DATA.snapshots[ui.from].cutoff);
  const isNewYear = (iso) => iso.slice(5, 19) === "01-01T00:00:00";
  function rangeLabel() {
    const start = DATA.snapshots[ui.from].cutoff, end = snapshot().cutoff;
    if (!isNewYear(start) || !isNewYear(end)) return `${day(start)} – ${day(end)}`;
    const first = Number(start.slice(0, 4)), last = Number(end.slice(0, 4)) - 1;
    return first === last ? String(first) : `${first}–${last}`;
  }

  // ---- scene -------------------------------------------------------------------------------------------------------

  function buildScene() {
    const snap = snapshot();
    const meta = new Map(snap.nodes.map((node) => [node.id, node]));
    const start = rangeStart();
    const rows = snap.edges.filter((edge) => ui.types.has(edge.type) && (!ui.statuses || ui.statuses.has(edge.status)))
      .map((edge) => ({ ...edge, range: start === null ? edge.claims : edge.claims.filter((id) => CLAIM_TIME.get(id) >= start) }))
      .filter((edge) => start === null || edge.range.length);
    const ids = new Set(rows.flatMap((edge) => [edge.source, edge.target]));
    const adjacency = new Map([...ids].map((id) => [id, []]));
    for (const edge of rows) { adjacency.get(edge.source).push(edge); adjacency.get(edge.target).push(edge); }
    const placed = [];
    const nodes = [...ids].sort().map((id) => {
      let node = nodeCache.get(id);
      if (!node) {
        node = { id, vx: 0, vy: 0 };
        nodeCache.set(id, node);
        // A newcomer starts beside a neighbour already on the canvas, so the layout grows rather than reshuffles.
        const anchor = adjacency.get(id).map((e) => nodeCache.get(e.source === id ? e.target : e.source)).find((n) => n && n.x !== undefined);
        const jitter = (hash(id) % 1000) / 1000 * Math.PI * 2;
        if (anchor) { node.x = anchor.x + Math.cos(jitter) * 30; node.y = anchor.y + Math.sin(jitter) * 30; }
        else placed.push(node);
      }
      Object.assign(node, meta.get(id));
      node.degree = adjacency.get(id).length;
      node.radius = Math.min(15, (node.kind === "issuer" ? 5.5 : 3.4) + Math.sqrt(node.degree) * 1.3);
      return node;
    });
    const spread = Math.max(160, Math.sqrt(nodes.length) * 34);
    placed.forEach((node, i) => {
      const angle = (hash(node.id) % 360) / 57.3 + i * 2.39996;
      const r = spread * Math.sqrt((i + 0.5) / Math.max(placed.length, 1));
      node.x = Math.cos(angle) * r; node.y = Math.sin(angle) * r;
    });
    const byId = new Map(nodes.map((node) => [node.id, node]));
    const pairs = new Map();
    const edges = rows.map((row) => {
      const edge = { ...row, a: byId.get(row.source), b: byId.get(row.target) };
      const pair = [row.source, row.target].sort().join("|");
      if (!pairs.has(pair)) pairs.set(pair, []);
      pairs.get(pair).push(edge);
      return edge;
    });
    // Several relationships between one pair are drawn as separate arcs so each can be hovered and read.
    for (const group of pairs.values()) group.forEach((edge, i) => {
      const side = edge.source < edge.target ? 1 : -1;
      edge.bend = group.length === 1 ? 0 : (i - (group.length - 1) / 2) * 16 * side;
    });
    version += 1;
    scene = { nodes, edges, byId, edgeById: new Map(edges.map((edge) => [edge.id, edge])), adjacency };
    const resolve = (item) => {
      if (!item) return null;
      const data = item.kind === "node" ? byId.get(item.data.id) : scene.edgeById.get(item.data.id);
      return data ? { kind: item.kind, data } : null;
    };
    ui.hover = resolve(ui.hover);
    ui.pinned = resolve(ui.pinned);
    heat = Math.max(heat, placed.length > 20 ? 900 : 360);
    dirty = true;
  }

  // ---- layout and drawing --------------------------------------------------------------------------------------------

  function simulate() {
    const live = scene.nodes;
    const charge = live.length > 300 ? 520 : 900;
    const step = Math.max(1, Math.ceil(live.length / 260));
    for (let i = 0; i < live.length; i += 1) {
      const a = live[i];
      a.vx -= a.x * 0.0009; a.vy -= a.y * 0.0009;
      for (let j = i + 1; j < live.length; j += step) {
        const b = live[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        const d2 = dx * dx + dy * dy + 15;
        const force = Math.min(0.8, charge * step / d2);
        const inv = 1 / Math.sqrt(d2);
        dx *= inv * force; dy *= inv * force;
        a.vx -= dx; a.vy -= dy; b.vx += dx; b.vy += dy;
      }
    }
    for (const edge of scene.edges) {
      const dx = edge.b.x - edge.a.x, dy = edge.b.y - edge.a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const desired = 54 + Math.min(50, (edge.a.degree + edge.b.degree) * 1.2);
      const force = (dist - desired) * (DIRECTED.has(edge.type) ? 0.003 : 0.0012);
      edge.a.vx += dx / dist * force; edge.a.vy += dy / dist * force;
      edge.b.vx -= dx / dist * force; edge.b.vy -= dy / dist * force;
    }
    for (const node of live) {
      if (node === pointer.dragging) continue;
      node.vx *= 0.86; node.vy *= 0.86;
      node.x += node.vx * SETTLE; node.y += node.vy * SETTLE;
    }
  }

  function control(edge) {
    const mx = (edge.a.x + edge.b.x) / 2, my = (edge.a.y + edge.b.y) / 2;
    if (!edge.bend) return { x: mx, y: my };
    const dx = edge.b.x - edge.a.x, dy = edge.b.y - edge.a.y;
    const len = Math.max(1, Math.hypot(dx, dy));
    return { x: mx - dy / len * edge.bend * 2, y: my + dx / len * edge.bend * 2 };
  }

  function curvePoint(edge, c, t) {
    const u = 1 - t;
    return { x: u * u * edge.a.x + 2 * u * t * c.x + t * t * edge.b.x, y: u * u * edge.a.y + 2 * u * t * c.y + t * t * edge.b.y };
  }

  const matches = (node) => {
    const q = ui.query.trim().toLocaleLowerCase();
    return !q || node.label.toLocaleLowerCase().includes(q) || node.id.toLocaleLowerCase().includes(q);
  };

  function related(active) {
    const nodes = new Set(), edges = new Set();
    if (!active) return { nodes, edges };
    if (active.kind === "node") {
      nodes.add(active.data.id);
      for (const edge of scene.adjacency.get(active.data.id) || []) { edges.add(edge.id); nodes.add(edge.source); nodes.add(edge.target); }
    } else { edges.add(active.data.id); nodes.add(active.data.source); nodes.add(active.data.target); }
    return { nodes, edges };
  }

  function draw() {
    const { width, height, dpr, scale } = view;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate(view.x, view.y);
    ctx.scale(scale, scale);
    const active = ui.hover || ui.pinned;
    const near = related(active);
    const searching = Boolean(ui.query.trim());
    for (const edge of scene.edges) {
      const selected = near.edges.has(edge.id);
      const dimmed = (active && !selected) || (searching && !matches(edge.a) && !matches(edge.b));
      const c = control(edge);
      ctx.beginPath(); ctx.moveTo(edge.a.x, edge.a.y); ctx.quadraticCurveTo(c.x, c.y, edge.b.x, edge.b.y);
      const base = edge.type === "supplies_to" || edge.status !== "active" ? STATUS_STROKE[edge.status] : TYPE_STROKE[edge.type];
      ctx.strokeStyle = selected ? "rgba(190,172,255,.95)" : dimmed ? "rgba(131,127,143,.07)" : (base || STATUS_STROKE.active);
      ctx.lineWidth = (selected ? 2 : 0.6 + Math.min(1.6, Math.log2(1 + edge.evidence_count) * 0.35)) / scale;
      ctx.setLineDash(edge.type === "competes_with" ? [5 / scale, 4 / scale] : edge.type === "partners_with" ? [1.5 / scale, 3 / scale]
        : edge.status === "stale" ? [3 / scale, 3 / scale] : []);
      ctx.stroke();
      ctx.setLineDash([]);
      if (DIRECTED.has(edge.type) && !dimmed && scale > 0.45) {
        // The arrowhead sits where the curve meets the target's rim, pointing along the curve.
        const end = curvePoint(edge, c, 1 - Math.min(0.45, (edge.b.radius + 2) / Math.max(1, Math.hypot(edge.b.x - edge.a.x, edge.b.y - edge.a.y))));
        const angle = Math.atan2(edge.b.y - c.y, edge.b.x - c.x);
        const size = (selected ? 7 : 5) / scale;
        ctx.beginPath(); ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - Math.cos(angle - 0.42) * size, end.y - Math.sin(angle - 0.42) * size);
        ctx.lineTo(end.x - Math.cos(angle + 0.42) * size, end.y - Math.sin(angle + 0.42) * size);
        ctx.closePath(); ctx.fillStyle = ctx.strokeStyle; ctx.fill();
      }
    }
    for (const node of scene.nodes) {
      const match = matches(node);
      const isNear = near.nodes.has(node.id);
      const selected = active && active.kind === "node" && active.data.id === node.id;
      const dimmed = (active && !isNear) || (searching && !match);
      ctx.globalAlpha = dimmed ? 0.14 : 1;
      if (isNear || (searching && match)) {
        const glow = ctx.createRadialGradient(node.x, node.y, node.radius, node.x, node.y, node.radius + 12);
        glow.addColorStop(0, "rgba(155,135,245,.28)"); glow.addColorStop(1, "rgba(155,135,245,0)");
        ctx.beginPath(); ctx.arc(node.x, node.y, node.radius + 12, 0, Math.PI * 2); ctx.fillStyle = glow; ctx.fill();
      }
      ctx.beginPath(); ctx.arc(node.x, node.y, node.radius + (selected ? 2 : 0), 0, Math.PI * 2);
      ctx.fillStyle = colourOf(node); ctx.fill();
      ctx.strokeStyle = selected ? "#f4f1ff" : node.kind === "issuer" ? "rgba(255,255,255,.75)" : "rgba(255,255,255,.22)";
      ctx.lineWidth = (selected ? 2 : node.kind === "issuer" ? 1.3 : 0.6) / scale; ctx.stroke();
      ctx.globalAlpha = 1;
      const showLabel = selected || isNear || (searching && match) || (node.kind === "issuer" && scale > 0.75) || scale > 1.7;
      if (showLabel && !dimmed) {
        ctx.font = `${selected || node.kind === "issuer" ? 600 : 500} ${11 / scale}px Inter, ui-sans-serif, system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.lineWidth = 3 / scale; ctx.strokeStyle = "rgba(15,15,17,.85)";
        ctx.strokeText(node.label, node.x, node.y + node.radius + 13 / scale);
        ctx.fillStyle = selected ? "#f3f0fa" : "rgba(228,224,234,.86)";
        ctx.fillText(node.label, node.x, node.y + node.radius + 13 / scale);
      }
    }
    ctx.restore();
  }

  function frame() {
    if (pointer.dragging || heat > 0) { simulate(); if (!pointer.dragging) heat -= 1; dirty = true; }
    if (dirty) { draw(); dirty = false; }
    requestAnimationFrame(frame);
  }

  // ---- camera and pointer --------------------------------------------------------------------------------------------

  function resize() {
    const box = canvas.parentElement.getBoundingClientRect();
    view.dpr = Math.min(window.devicePixelRatio || 1, 2);
    view.width = box.width; view.height = box.height;
    canvas.width = Math.round(box.width * view.dpr); canvas.height = Math.round(box.height * view.dpr);
    dirty = true;
  }

  function fit(animate) {
    if (!scene.nodes.length || !view.width) return;
    const xs = scene.nodes.map((n) => n.x), ys = scene.nodes.map((n) => n.y);
    const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    // Leave room for the header above and the timeline below.
    const top = 150, bottom = 120;
    const scale = Math.max(0.12, Math.min(1.6, view.width / (maxX - minX + 120), (view.height - top - bottom) / (maxY - minY + 120)));
    const target = { x: view.width / 2 - (minX + maxX) / 2 * scale, y: top + (view.height - top - bottom) / 2 - (minY + maxY) / 2 * scale, scale };
    moveCamera(target, animate);
  }

  function moveCamera(target, animate) {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!animate || reduced) { Object.assign(view, target); dirty = true; return; }
    const from = { x: view.x, y: view.y, scale: view.scale }, started = performance.now();
    const tick = (now) => {
      const p = Math.min(1, (now - started) / 320), e = 1 - Math.pow(1 - p, 3);
      view.x = from.x + (target.x - from.x) * e; view.y = from.y + (target.y - from.y) * e;
      view.scale = from.scale + (target.scale - from.scale) * e;
      dirty = true;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function centreOn(node) {
    const scale = Math.max(view.scale, 1.1);
    moveCamera({ x: view.width / 2 - node.x * scale, y: view.height / 2 - node.y * scale, scale }, true);
  }

  function zoomBy(factor, sx = view.width / 2, sy = view.height / 2) {
    const wx = (sx - view.x) / view.scale, wy = (sy - view.y) / view.scale;
    view.scale = Math.max(0.12, Math.min(4, view.scale * factor));
    view.x = sx - wx * view.scale; view.y = sy - wy * view.scale;
    dirty = true;
  }

  function hitTest(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const x = (clientX - rect.left - view.x) / view.scale, y = (clientY - rect.top - view.y) / view.scale;
    let best = null, distance = Infinity;
    for (const node of scene.nodes) {
      const d = Math.hypot(x - node.x, y - node.y);
      if (d <= node.radius + 7 / view.scale && d < distance) { best = { kind: "node", data: node }; distance = d; }
    }
    if (best) return best;
    const threshold = 6 / view.scale;
    for (const edge of scene.edges) {
      const c = control(edge);
      for (let i = 0; i <= 16; i += 1) {
        const p = curvePoint(edge, c, i / 16);
        const d = Math.hypot(x - p.x, y - p.y);
        if (d < threshold && d < distance) { best = { kind: "edge", data: edge }; distance = d; }
      }
    }
    return best;
  }

  canvas.addEventListener("pointerdown", (event) => {
    canvas.setPointerCapture(event.pointerId);
    pointer.down = { x: event.clientX, y: event.clientY }; pointer.moved = false;
    const hit = hitTest(event.clientX, event.clientY);
    if (hit && hit.kind === "node") { pointer.dragging = hit.data; heat = Math.max(heat, 200); } else pointer.panning = true;
    canvas.classList.add("dragging");
  });
  canvas.addEventListener("pointermove", (event) => {
    if (pointer.down) {
      const dx = event.clientX - pointer.down.x, dy = event.clientY - pointer.down.y;
      if (Math.abs(dx) + Math.abs(dy) > 2) pointer.moved = true;
      if (pointer.dragging) { pointer.dragging.x += dx / view.scale; pointer.dragging.y += dy / view.scale; pointer.dragging.vx = 0; pointer.dragging.vy = 0; }
      else if (pointer.panning) { view.x += dx; view.y += dy; }
      pointer.down = { x: event.clientX, y: event.clientY };
      dirty = true;
      return;
    }
    const hit = hitTest(event.clientX, event.clientY);
    if (keyOf(hit) !== keyOf(ui.hover)) { ui.hover = hit; canvas.classList.toggle("hovering", Boolean(hit)); render(); }
  });
  const release = (event) => {
    if (!pointer.down) return;
    if (!pointer.moved) pin(hitTest(event.clientX, event.clientY));
    pointer.down = null; pointer.dragging = null; pointer.panning = false;
    canvas.classList.remove("dragging");
  };
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("pointerleave", (event) => {
    if (pointer.down || (event.relatedTarget && event.relatedTarget.closest && event.relatedTarget.closest(".inspector"))) return;
    if (ui.hover) { ui.hover = null; canvas.classList.remove("hovering"); render(); }
  });
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    const rect = canvas.getBoundingClientRect();
    zoomBy(Math.exp(-event.deltaY * 0.0012), event.clientX - rect.left, event.clientY - rect.top);
  }, { passive: false });

  function pin(item) {
    ui.pinned = item && keyOf(item) === keyOf(ui.pinned) ? null : item;
    render();
  }

