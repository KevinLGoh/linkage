// The canvas half: layout, drawing, camera and pointer. It keeps its state outside React and reads what to highlight
// from the viewer store on each frame.
import { colourOf, DIRECTED, keyOf, matches, STATUS_STROKE, TYPE_STROKE } from "../data";
import type { Highlight, Item, Scene, SceneEdge, SceneNode } from "../types";
import { EMPTY_SCENE } from "./scene";

const SETTLE = 0.3;

interface Camera { x: number; y: number; scale: number }
interface Pointer { down: { x: number; y: number } | null; moved: boolean; dragging: SceneNode | null; panning: boolean }

export interface EngineEvents {
  /** The pointer moved onto another node or edge, or off them. */
  hover(item: Item | null): void;
  /** A click without a drag landed on this node or edge, or on nothing. */
  pick(item: Item | null): void;
}

function control(edge: SceneEdge) {
  const mx = (edge.a.x + edge.b.x) / 2, my = (edge.a.y + edge.b.y) / 2;
  if (!edge.bend) return { x: mx, y: my };
  const dx = edge.b.x - edge.a.x, dy = edge.b.y - edge.a.y;
  const len = Math.max(1, Math.hypot(dx, dy));
  return { x: mx - dy / len * edge.bend * 2, y: my + dx / len * edge.bend * 2 };
}

function curvePoint(edge: SceneEdge, c: { x: number; y: number }, t: number) {
  const u = 1 - t;
  return { x: u * u * edge.a.x + 2 * u * t * c.x + t * t * edge.b.x, y: u * u * edge.a.y + 2 * u * t * c.y + t * t * edge.b.y };
}

/** Draws a scene on a canvas and runs its layout, camera and pointer until `destroy`. */
export class GraphEngine {
  private readonly ctx: CanvasRenderingContext2D;
  private readonly view = { width: 0, height: 0, dpr: 1, x: 0, y: 0, scale: 0.8 };
  private readonly pointer: Pointer = { down: null, moved: false, dragging: null, panning: false };
  private readonly listeners = new AbortController();
  private readonly observer: ResizeObserver;
  private scene: Scene = EMPTY_SCENE;
  private heat = 0;
  private dirty = true;
  private alive = true;
  private loop = 0;
  private readonly canvas: HTMLCanvasElement;
  private readonly highlight: Highlight;
  private readonly events: EngineEvents;

  constructor(canvas: HTMLCanvasElement, highlight: Highlight, events: EngineEvents) {
    this.canvas = canvas;
    this.highlight = highlight;
    this.events = events;
    this.ctx = canvas.getContext("2d")!;
    this.listen();
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(canvas.parentElement!);
    this.resize();
    this.loop = requestAnimationFrame(this.frame);
  }

  destroy() {
    this.alive = false;
    cancelAnimationFrame(this.loop);
    this.observer.disconnect();
    this.listeners.abort();
  }

  /** Shows a new scene; `placed` newcomers without a neighbour on the canvas warm the layout for longer. */
  setScene(scene: Scene, placed: number) {
    this.scene = scene;
    this.heat = Math.max(this.heat, placed > 20 ? 900 : 360);
    this.dirty = true;
  }

  /** Lets the layout settle before the first fit, so the camera frames the shape it will keep. */
  settle() {
    for (let i = 0; i < 260; i += 1) this.simulate();
    this.heat = 200;
    this.fit(false);
  }

  invalidate() { this.dirty = true; }

  // ---- layout and drawing --------------------------------------------------------------------------------------------

  private simulate() {
    const live = this.scene.nodes;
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
    for (const edge of this.scene.edges) {
      const dx = edge.b.x - edge.a.x, dy = edge.b.y - edge.a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const desired = 54 + Math.min(50, (edge.a.degree + edge.b.degree) * 1.2);
      const force = (dist - desired) * (DIRECTED.has(edge.type) ? 0.003 : 0.0012);
      edge.a.vx += dx / dist * force; edge.a.vy += dy / dist * force;
      edge.b.vx -= dx / dist * force; edge.b.vy -= dy / dist * force;
    }
    for (const node of live) {
      if (node === this.pointer.dragging) continue;
      node.vx *= 0.86; node.vy *= 0.86;
      node.x += node.vx * SETTLE; node.y += node.vy * SETTLE;
    }
  }

  private related(active: Item | null) {
    const nodes = new Set<string>(), edges = new Set<number>();
    if (!active) return { nodes, edges };
    if (active.kind === "node") {
      nodes.add(active.data.id);
      for (const edge of this.scene.adjacency.get(active.data.id) || []) { edges.add(edge.id); nodes.add(edge.source); nodes.add(edge.target); }
    } else { edges.add(active.data.id); nodes.add(active.data.source); nodes.add(active.data.target); }
    return { nodes, edges };
  }

  private draw() {
    const { ctx, view } = this;
    const { width, height, dpr, scale } = view;
    const { query } = this.highlight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate(view.x, view.y);
    ctx.scale(scale, scale);
    const active = this.highlight.hover || this.highlight.pinned;
    const near = this.related(active);
    const searching = Boolean(query.trim());
    for (const edge of this.scene.edges) {
      const selected = near.edges.has(edge.id);
      const dimmed = (active && !selected) || (searching && !matches(edge.a, query) && !matches(edge.b, query));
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
    for (const node of this.scene.nodes) {
      const match = matches(node, query);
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

  private readonly frame = () => {
    if (!this.alive) return;
    if (this.pointer.dragging || this.heat > 0) { this.simulate(); if (!this.pointer.dragging) this.heat -= 1; this.dirty = true; }
    if (this.dirty) { this.draw(); this.dirty = false; }
    this.loop = requestAnimationFrame(this.frame);
  };

  // ---- camera --------------------------------------------------------------------------------------------------------

  private resize() {
    const box = this.canvas.parentElement!.getBoundingClientRect();
    const { view } = this;
    view.dpr = Math.min(window.devicePixelRatio || 1, 2);
    view.width = box.width; view.height = box.height;
    this.canvas.width = Math.round(box.width * view.dpr); this.canvas.height = Math.round(box.height * view.dpr);
    this.dirty = true;
  }

  fit(animate: boolean) {
    const { nodes } = this.scene, { view } = this;
    if (!nodes.length || !view.width) return;
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
    const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    // Leave room for the header above and the timeline below.
    const top = 150, bottom = 120;
    const scale = Math.max(0.12, Math.min(1.6, view.width / (maxX - minX + 120), (view.height - top - bottom) / (maxY - minY + 120)));
    const target = { x: view.width / 2 - (minX + maxX) / 2 * scale, y: top + (view.height - top - bottom) / 2 - (minY + maxY) / 2 * scale, scale };
    this.moveCamera(target, animate);
  }

  /** Fits on the next frame, once the scene just set has been laid out at least once. */
  fitSoon() { requestAnimationFrame(() => { if (this.alive) this.fit(true); }); }

  private moveCamera(target: Camera, animate: boolean) {
    const { view } = this;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!animate || reduced) { Object.assign(view, target); this.dirty = true; return; }
    const from = { x: view.x, y: view.y, scale: view.scale }, started = performance.now();
    const tick = (now: number) => {
      if (!this.alive) return;
      const p = Math.min(1, (now - started) / 320), e = 1 - Math.pow(1 - p, 3);
      view.x = from.x + (target.x - from.x) * e; view.y = from.y + (target.y - from.y) * e;
      view.scale = from.scale + (target.scale - from.scale) * e;
      this.dirty = true;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  centreOn(node: SceneNode) {
    const { view } = this;
    const scale = Math.max(view.scale, 1.1);
    this.moveCamera({ x: view.width / 2 - node.x * scale, y: view.height / 2 - node.y * scale, scale }, true);
  }

  zoomBy(factor: number, sx = this.view.width / 2, sy = this.view.height / 2) {
    const { view } = this;
    const wx = (sx - view.x) / view.scale, wy = (sy - view.y) / view.scale;
    view.scale = Math.max(0.12, Math.min(4, view.scale * factor));
    view.x = sx - wx * view.scale; view.y = sy - wy * view.scale;
    this.dirty = true;
  }

  // ---- pointer -------------------------------------------------------------------------------------------------------

  private hitTest(clientX: number, clientY: number): Item | null {
    const { view } = this;
    const rect = this.canvas.getBoundingClientRect();
    const x = (clientX - rect.left - view.x) / view.scale, y = (clientY - rect.top - view.y) / view.scale;
    let best: Item | null = null, distance = Infinity;
    for (const node of this.scene.nodes) {
      const d = Math.hypot(x - node.x, y - node.y);
      if (d <= node.radius + 7 / view.scale && d < distance) { best = { kind: "node", data: node }; distance = d; }
    }
    if (best) return best;
    const threshold = 6 / view.scale;
    for (const edge of this.scene.edges) {
      const c = control(edge);
      for (let i = 0; i <= 16; i += 1) {
        const p = curvePoint(edge, c, i / 16);
        const d = Math.hypot(x - p.x, y - p.y);
        if (d < threshold && d < distance) { best = { kind: "edge", data: edge }; distance = d; }
      }
    }
    return best;
  }

  private listen() {
    const { canvas, pointer, view } = this;
    const options = { signal: this.listeners.signal };
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture(event.pointerId);
      pointer.down = { x: event.clientX, y: event.clientY }; pointer.moved = false;
      const hit = this.hitTest(event.clientX, event.clientY);
      if (hit && hit.kind === "node") { pointer.dragging = hit.data; this.heat = Math.max(this.heat, 200); } else pointer.panning = true;
      canvas.classList.add("dragging");
    }, options);
    canvas.addEventListener("pointermove", (event) => {
      if (pointer.down) {
        const dx = event.clientX - pointer.down.x, dy = event.clientY - pointer.down.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) pointer.moved = true;
        if (pointer.dragging) { pointer.dragging.x += dx / view.scale; pointer.dragging.y += dy / view.scale; pointer.dragging.vx = 0; pointer.dragging.vy = 0; }
        else if (pointer.panning) { view.x += dx; view.y += dy; }
        pointer.down = { x: event.clientX, y: event.clientY };
        this.dirty = true;
        return;
      }
      const hit = this.hitTest(event.clientX, event.clientY);
      if (keyOf(hit) !== keyOf(this.highlight.hover)) { canvas.classList.toggle("hovering", Boolean(hit)); this.events.hover(hit); }
    }, options);
    const release = (event: PointerEvent) => {
      if (!pointer.down) return;
      if (!pointer.moved) this.events.pick(this.hitTest(event.clientX, event.clientY));
      pointer.down = null; pointer.dragging = null; pointer.panning = false;
      canvas.classList.remove("dragging");
    };
    canvas.addEventListener("pointerup", release, options);
    canvas.addEventListener("pointercancel", release, options);
    canvas.addEventListener("pointerleave", (event) => {
      const next = event.relatedTarget;
      if (pointer.down || (next instanceof Element && next.closest(".inspector"))) return;
      if (this.highlight.hover) { canvas.classList.remove("hovering"); this.events.hover(null); }
    }, options);
    // React's wheel handler is passive, so it could not keep the page from scrolling.
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      this.zoomBy(Math.exp(-event.deltaY * 0.0012), event.clientX - rect.left, event.clientY - rect.top);
    }, { passive: false, signal: this.listeners.signal });
  }
}
