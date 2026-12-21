// The canvas half: layout, drawing, camera and pointer. It keeps its state outside React and reads what to highlight
// from the viewer store on each frame.
import { clamp, colourOf, DIRECTED, keyOf, relationshipLabel, STATUS_STROKE, TYPE_STROKE } from "../data";
import type { Highlight, Item, Scene, SceneEdge, SceneNode } from "../types";
import { EMPTY_SCENE, previewLinks, shownLinks } from "./scene";
import { Layout } from "./layout";

// The best-linked filers keep their names at any zoom, so the opening view has places to start from.
const LANDMARKS = 14;
// Links of a company under the pointer, before it is selected.
const PREVIEW_LINK_ALPHA = 0.5;
// How much the layout may rearrange when few companies changed.
const SMALL_CHANGE_HEAT = 0.1;
// Extra room around a name before another may sit beside it.
const LABEL_MARGIN = 3;
// How far a hovered label reaches past its box, which covers the step it takes away from its node when it grows.
const LABEL_HOLD = 8;

export interface Camera { x: number; y: number; scale: number }
// How long a company found by search keeps its ring.
const FLASH_MS = 1400;
interface Point { x: number; y: number }
interface Pointer {
  down: Point | null; origin: Point | null; moved: boolean;
  candidate: SceneNode | null; dragging: SceneNode | null; panning: boolean;
}

function pinchFrame(first: Point, second: Point) {
  return {
    x: (first.x + second.x) / 2,
    y: (first.y + second.y) / 2,
    distance: Math.max(1, Math.hypot(first.x - second.x, first.y - second.y)),
  };
}

interface SceneTransition {
  started: number; duration: number; leavingNodes: SceneNode[]; leavingEdges: SceneEdge[];
  enteringNodes: Set<string>; enteringEdges: Set<number>;
}

interface Box { left: number; right: number; top: number; bottom: number }
interface NodeLabel { box: Box; node: SceneNode; side: number }
interface LabelCandidate { node: SceneNode; selected: boolean; radius: number; alpha: number; priority: number }
const overlaps = (a: Box, b: Box) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
const contains = (box: Box, x: number, y: number) => x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;

export interface EngineEvents {
  /** The pointer moved onto another node or edge, or off them. */
  hover(item: Item | null): void;
  /** A click without a drag landed on this node or edge, or on nothing. */
  pick(item: Item | null): void;
}

const strokeOf = ({ type, status }: SceneEdge) =>
  (type === "supplies_to" || status !== "active" ? STATUS_STROKE[status] : TYPE_STROKE[type]) || STATUS_STROKE.active;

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

function nodeRadius(node: SceneNode, scale: number, selected = false, appear = 1) {
  return Math.max((node.kind === "issuer" ? 3.6 : 1.65) / scale, node.radius * (0.84 + appear * 0.16))
    + (selected ? 2 / scale : 0);
}

function nodePath(ctx: CanvasRenderingContext2D, node: SceneNode, radius: number) {
  ctx.beginPath();
  if (node.kind === "issuer") ctx.roundRect(node.x - radius, node.y - radius, radius * 2, radius * 2, radius * 0.28);
  else ctx.arc(node.x, node.y, radius, 0, Math.PI * 2);
}

function arrowEnd(edge: SceneEdge, c: Point, radius: number) {
  let outside = 0, inside = 1;
  for (let i = 0; i < 10; i++) {
    const mid = (outside + inside) / 2;
    const point = curvePoint(edge, c, mid);
    const dx = Math.abs(point.x - edge.b.x), dy = Math.abs(point.y - edge.b.y);
    const distance = edge.b.kind === "issuer" ? Math.max(dx, dy) : Math.hypot(dx, dy);
    if (distance <= radius) inside = mid;
    else outside = mid;
  }
  return curvePoint(edge, c, outside);
}

function fitLabel(ctx: CanvasRenderingContext2D, text: string, width: number) {
  if (ctx.measureText(text).width <= width) return text;
  const chars = Array.from(text);
  let low = 0, high = chars.length;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (ctx.measureText(chars.slice(0, mid).join("") + "…").width <= width) low = mid;
    else high = mid - 1;
  }
  return chars.slice(0, low).join("") + "…";
}

/** Draws a scene on a canvas and runs its layout, camera and pointer until `destroy`. */
export class GraphEngine {
  private readonly ctx: CanvasRenderingContext2D;
  private readonly view = { width: 0, height: 0, dpr: 1, x: 0, y: 0, scale: 0.8 };
  private readonly pointer: Pointer = { down: null, origin: null, moved: false, candidate: null, dragging: null, panning: false };
  private readonly listeners = new AbortController();
  private readonly observer: ResizeObserver;
  private scene: Scene = EMPTY_SCENE;
  private communities = new Map<string, number | null>();
  private landmarks = new Set<string>();
  private nodeLabels: NodeLabel[] = [];
  private hovered: Item | null = null;
  private transition: SceneTransition | null = null;
  private readonly layout = new Layout();
  private heat = 0;
  private layoutAge = 0;
  private calmFrames = 0;
  private dirty = true;
  private alive = true;
  private loop = 0;
  private cameraMove = 0;
  private held: Camera | null = null;
  private insets = { top: 150, bottom: 120 };
  private flashing: { id: string; started: number } | null = null;
  private pointerType = "mouse";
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
    void document.fonts.ready.then(() => this.invalidate());
  }

  destroy() {
    this.alive = false;
    cancelAnimationFrame(this.loop);
    this.observer.disconnect();
    this.listeners.abort();
  }

  /** Shows a new scene while keeping established nodes still and briefly blending topology changes. */
  setScene(scene: Scene, placed: number, freeze = false) {
    const previous = this.scene;
    const oldNodes = new Set(previous.nodes.map((node) => node.id));
    const oldEdges = new Set(previous.edges.map((edge) => edge.id));
    const enteringNodes = new Set(scene.nodes.filter((node) => !oldNodes.has(node.id)).map((node) => node.id));
    const enteringEdges = new Set(scene.edges.filter((edge) => !oldEdges.has(edge.id)).map((edge) => edge.id));
    const leavingNodes = previous.nodes.filter((node) => !scene.byId.has(node.id));
    const leavingEdges = previous.edges.filter((edge) => !scene.edgeById.has(edge.id));
    const communityChanges = scene.nodes.filter((node) => this.communities.has(node.id) && this.communities.get(node.id) !== node.colour).length;
    this.scene = scene;
    this.nodeLabels = [];
    this.communities = new Map(scene.nodes.map((node) => [node.id, node.colour]));
    this.landmarks = new Set(scene.nodes.filter((node) => node.kind === "issuer")
      .sort((a, b) => b.degree - a.degree).slice(0, LANDMARKS).map((node) => node.id));
    if (previous.nodes.length && (enteringNodes.size || enteringEdges.size || leavingNodes.length || leavingEdges.length
      || communityChanges)) {
      this.transition = { started: performance.now(), duration: 320, leavingNodes, leavingEdges, enteringNodes, enteringEdges };
    }
    if (this.hovered?.kind === "node") {
      const node = scene.byId.get(this.hovered.data.id);
      this.hovered = node ? { kind: "node", data: node } : null;
    } else if (this.hovered) {
      const edge = scene.edgeById.get(this.hovered.data.id);
      this.hovered = edge ? { kind: "edge", data: edge } : null;
    }
    const topologyChanges = enteringEdges.size + leavingEdges.length;
    const warm = enteringNodes.size ? Math.min(180, 80 + enteringNodes.size * 4 + placed * 2)
      : communityChanges ? Math.min(120, 50 + communityChanges * 2) : topologyChanges ? 36 : 0;
    this.layout.setScene(scene, { fresh: placed > scene.nodes.length / 2, freeze });
    if (freeze) this.stopLayout(); else this.warmLayout(warm, SMALL_CHANGE_HEAT + (enteringNodes.size + communityChanges) / Math.max(1, scene.nodes.length));
    this.invalidate();
  }

  /** Lets the first layout converge before fitting, so it never visibly freezes partway through settling. */
  settle() {
    let calm = 0;
    this.layout.warm();
    for (let i = 0; i < 420; i += 1) {
      const motion = this.layout.step(null);
      calm = motion < 0.025 ? calm + 1 : 0;
      if (i >= 60 && calm >= 14) break;
    }
    this.finishLayout();
    this.fit(false);
  }

  private wake() { if (!this.loop && this.alive) this.loop = requestAnimationFrame(this.frame); }

  private warmLayout(frames: number, heat = SMALL_CHANGE_HEAT) {
    if (frames <= 0) return;
    this.heat = Math.max(this.heat, frames);
    this.layoutAge = 0; this.calmFrames = 0;
    this.layout.warm(Math.min(1, heat));
    this.wake();
  }

  private stopLayout() { this.heat = 0; this.layoutAge = 0; this.calmFrames = 0; }

  private finishLayout() { this.stopLayout(); this.layout.finish(); }

  invalidate() { this.dirty = true; this.wake(); }

  // ---- drawing --------------------------------------------------------------------------------------------

  /** The companies that stay lit for an item: a company with its neighbours, or the two ends of a link. */
  private related(active: Item | null) {
    if (!active) return new Set<string>();
    if (active.kind === "edge") return new Set([active.data.source, active.data.target]);
    return new Set([active.data.id, ...(this.scene.adjacency.get(active.data.id) || []).flatMap((edge) => [edge.source, edge.target])]);
  }

  private selectionNodes(item: Item | null) {
    if (!item) return [];
    if (item.kind === "edge") {
      const edge = this.scene.edgeById.get(item.data.id);
      return edge ? [...new Set([edge.a, edge.b])] : [];
    }
    const node = this.scene.byId.get(item.data.id);
    if (!node) return [];
    const links = [...(this.scene.adjacency.get(node.id) || [])].sort((a, b) => b.evidence_count - a.evidence_count || a.id - b.id);
    const neighbours = new Set([node]);
    for (const edge of links) {
      const neighbour = this.scene.byId.get(edge.source === node.id ? edge.target : edge.source);
      if (neighbour) neighbours.add(neighbour);
      if (neighbours.size >= 8) break;
    }
    return [...neighbours];
  }

  private drawNode(node: SceneNode, radius: number, scale: number, selected: boolean, alpha: number) {
    const { ctx } = this;
    const issuer = node.kind === "issuer";
    ctx.globalAlpha = alpha * (issuer ? 0.94 : 0.82);
    nodePath(ctx, node, radius);
    ctx.fillStyle = colourOf(node); ctx.fill();
    ctx.globalAlpha = alpha;
    if (issuer) {
      ctx.strokeStyle = "rgba(230,237,255,.62)";
      ctx.lineWidth = 0.85 / scale; ctx.stroke();
    }
    if (selected) {
      nodePath(ctx, node, radius + 4 / scale);
      ctx.strokeStyle = "#d6e5ff";
      ctx.lineWidth = 1.7 / scale; ctx.stroke();
    }
  }

  /**
   * A selected or hovered company always gets its name, even where that covers something else.
   * `held` is the side a hovered label was on. It stays there, so it cannot move away from the pointer before a click.
   */
  private drawNodeLabel({ node, selected, radius, alpha }: LabelCandidate, scale: number, visible: Box, boxes: Box[],
    squares: { id: string; box: Box }[], hovered: boolean, held: number | undefined) {
    const { ctx } = this;
    const font = `${selected ? 600 : 500} ${(selected ? 14 : 11) / scale}px "Outfit Variable", ui-sans-serif, system-ui, sans-serif`;
    const tickerFont = `400 ${10 / scale}px "Outfit Variable", ui-sans-serif, system-ui, sans-serif`;
    const padding = (selected ? 7 : 4) / scale;
    const max = Math.min(200 / scale, visible.right - visible.left) - padding * 2;
    if (max <= 0 || node.x + radius < visible.left || node.x - radius > visible.right
      || node.y + radius < visible.top || node.y - radius > visible.bottom) return;
    ctx.font = font;
    const name = fitLabel(ctx, node.label, max);
    let width = ctx.measureText(name).width;
    const subtitle = selected ? node.ticker : undefined;
    if (subtitle) {
      ctx.font = tickerFont;
      width = Math.max(width, Math.min(max, ctx.measureText(subtitle).width));
    }
    width += padding * 2;
    const height = (subtitle ? 36 : selected ? 23 : 18) / scale;
    const gap = radius + (selected ? 9 : 4) / scale;
    const candidates = [
      { left: node.x + gap, top: node.y - height / 2 },
      { left: node.x - width / 2, top: node.y + gap },
      { left: node.x - gap - width, top: node.y - height / 2 },
      { left: node.x - width / 2, top: node.y - gap - height },
    ].map(({ left, top }) => ({ left, top, right: left + width, bottom: top + height }));
    const fits = (box: Box) => box.left >= visible.left && box.right <= visible.right && box.top >= visible.top && box.bottom <= visible.bottom;
    const margin = LABEL_MARGIN / scale;
    const always = selected || hovered;
    const around = (box: Box) => ({ left: box.left - margin, right: box.right + margin, top: box.top - margin, bottom: box.bottom + margin });
    const clearOfLabels = (box: Box) => fits(box) && !boxes.some((other) => overlaps(around(box), other));
    const free = (box: Box) => clearOfLabels(box)
      && !squares.some((square) => square.id !== node.id && overlaps(around(box), square.box));
    let box = held !== undefined ? undefined
      : candidates.find(free) ?? (always ? candidates.find(clearOfLabels) ?? candidates.find(fits) : undefined);
    const side = box ? candidates.indexOf(box) : held ?? 0;
    if (!box && always && height <= visible.bottom - visible.top) {
      const left = clamp(candidates[side].left, visible.left, visible.right - width);
      const top = clamp(candidates[side].top, visible.top, visible.bottom - height);
      box = { left, top, right: left + width, bottom: top + height };
    }
    if (!box) return;
    boxes.push(box);
    this.nodeLabels.push({ box, node, side });
    ctx.globalAlpha = alpha;
    ctx.beginPath(); ctx.roundRect(box.left, box.top, width, height, (selected ? 6 : 3) / scale);
    ctx.fillStyle = selected ? "#1c2a3c" : "rgba(16,24,35,.91)"; ctx.fill();
    if (selected) { ctx.strokeStyle = "#86a9ed"; ctx.lineWidth = 1 / scale; ctx.stroke(); }
    ctx.font = font; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillStyle = selected ? "#f1f6ff" : "#c1cfe2";
    ctx.fillText(name, box.left + padding, box.top + (subtitle ? 12 / scale : height / 2));
    if (subtitle) {
      ctx.font = tickerFont; ctx.fillStyle = "#a4b4cd";
      ctx.fillText(subtitle, box.left + padding, box.top + 26 / scale, width - padding * 2);
    }
  }

  private drawLeaving(progress: number, scale: number) {
    const transition = this.transition;
    if (!transition || progress >= 1) return;
    const { ctx } = this;
    ctx.globalAlpha = (1 - progress) * 0.72;
    const { pinned } = this.highlight;
    for (const edge of transition.leavingEdges) {
      if (pinned?.kind !== "node" || (edge.source !== pinned.data.id && edge.target !== pinned.data.id)) continue;
      const c = control(edge);
      ctx.beginPath(); ctx.moveTo(edge.a.x, edge.a.y); ctx.quadraticCurveTo(c.x, c.y, edge.b.x, edge.b.y);
      ctx.strokeStyle = strokeOf(edge);
      ctx.lineWidth = 0.8 / scale;
      ctx.stroke();
    }
    for (const node of transition.leavingNodes) {
      this.drawNode(node, nodeRadius(node, scale) * (1 - progress * 0.12), scale, false, (1 - progress) * 0.72);
    }
    ctx.globalAlpha = 1;
  }

  /** A preview link is faint and has no arrowhead, so it never reads as part of the selection. */
  private drawLink(edge: SceneEdge, scale: number, alpha: number, preview: boolean, targetSelected: boolean) {
    const { ctx } = this;
    const c = control(edge);
    ctx.globalAlpha = alpha * (preview ? PREVIEW_LINK_ALPHA : 1) * (edge.status === "stale" ? 0.72 : 1);
    ctx.beginPath(); ctx.moveTo(edge.a.x, edge.a.y); ctx.quadraticCurveTo(c.x, c.y, edge.b.x, edge.b.y);
    ctx.strokeStyle = strokeOf(edge);
    ctx.lineWidth = (preview || edge.status !== "active" ? 0.85 : 1.3) / scale;
    ctx.setLineDash(edge.type === "competes_with" ? [5 / scale, 4 / scale] : edge.type === "partners_with" ? [1.5 / scale, 3 / scale]
      : edge.status === "stale" ? [3 / scale, 3 / scale] : []);
    ctx.stroke();
    ctx.setLineDash([]);
    if (preview || !DIRECTED.has(edge.type)) return;
    // The arrowhead sits where the curve meets the target's rim, pointing along the curve.
    const radius = nodeRadius(edge.b, scale, targetSelected) + (targetSelected ? 5 : 1) / scale;
    const end = arrowEnd(edge, c, radius);
    const angle = Math.atan2(edge.b.y - c.y, edge.b.x - c.x);
    const size = 5 / scale;
    ctx.beginPath(); ctx.moveTo(end.x, end.y);
    ctx.lineTo(end.x - Math.cos(angle - 0.42) * size, end.y - Math.sin(angle - 0.42) * size);
    ctx.lineTo(end.x - Math.cos(angle + 0.42) * size, end.y - Math.sin(angle + 0.42) * size);
    ctx.closePath(); ctx.fillStyle = ctx.strokeStyle; ctx.fill();
  }

  private draw() {
    const { ctx, view } = this;
    const { width, height, dpr, scale } = view;
    const { found } = this.highlight;
    const matches = (node: SceneNode) => !found || found.has(node.id);
    const transition = this.transition;
    const progress = transition ? clamp((performance.now() - transition.started) / transition.duration, 0, 1) : 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate(view.x, view.y);
    ctx.scale(scale, scale);
    this.drawLeaving(progress, scale);
    const active = this.highlight.pinned || this.hovered || this.highlight.hover;
    const selectedIds = new Set(active?.kind === "node" ? [active.data.id] : active?.kind === "edge" ? [active.data.source, active.data.target] : []);
    const hoveredId = this.hovered?.kind === "node" ? this.hovered.data.id : null;
    const held = this.nodeLabels.find(({ node }) => node.id === hoveredId)?.side;
    this.nodeLabels = [];
    const near = this.related(active);
    const pointed = this.hovered && keyOf(this.hovered) !== keyOf(active) ? this.hovered : null;
    const searching = found !== null;
    const shown = shownLinks(this.scene, this.highlight.pinned);
    const preview = previewLinks(this.scene, this.hovered || this.highlight.hover, this.highlight.pinned);
    if (pointed) {
      if (hoveredId) near.add(hoveredId);
      for (const { source, target } of preview) near.add(source).add(target);
    }
    const solid = new Set(shown.map(({ id }) => id));
    const entered = (edge: SceneEdge) => (transition?.enteringEdges.has(edge.id) ? progress : 1);
    for (const edge of preview) {
      if (!solid.has(edge.id)) this.drawLink(edge, scale, entered(edge), true, selectedIds.has(edge.target));
    }
    for (const edge of shown) this.drawLink(edge, scale, entered(edge), false, selectedIds.has(edge.target));
    ctx.globalAlpha = 1;
    const nearRanks = new Map<string, number>();
    for (const edge of [...shown, ...preview]) {
      const rank = (edge.status === "active" ? 500 : 0) + Math.min(edge.evidence_count, 499);
      for (const id of [edge.source, edge.target]) nearRanks.set(id, Math.max(nearRanks.get(id) ?? 0, rank));
    }
    const labels: LabelCandidate[] = [];
    const selectedMarks: { node: SceneNode; radius: number; alpha: number }[] = [];
    const moreLabels = this.highlight.labelDensity === "more";
    for (const node of this.scene.nodes) {
      const match = matches(node);
      const isNear = near.has(node.id);
      const selected = selectedIds.has(node.id);
      const dimmed = !selected && ((active && !isNear) || (searching && !match));
      const appear = transition?.enteringNodes.has(node.id) ? progress : 1;
      const radius = nodeRadius(node, scale, selected, appear);
      if (selected) selectedMarks.push({ node, radius, alpha: appear });
      else this.drawNode(node, radius, scale, false, (dimmed ? 0.16 : 1) * appear);
      const showLabel = selected || isNear || (searching && match) || this.landmarks.has(node.id)
        || (node.kind === "issuer" && scale > (moreLabels ? 0.5 : 0.75))
        || (moreLabels && (node.degree > 1 || scale > 1.05)) || scale > 1.7;
      if (showLabel && !dimmed && appear > 0.25) labels.push({ node, selected, radius, alpha: appear,
        priority: selected ? 10000 : node.id === hoveredId ? 9500 : searching && match ? 9000 : isNear ? 8000 + (nearRanks.get(node.id) || 0)
          : node.kind === "issuer" ? 1000 + node.degree : node.degree });
    }
    for (const { node, radius, alpha } of selectedMarks) this.drawNode(node, radius, scale, true, alpha);
    ctx.globalAlpha = 1;
    const boxes = selectedMarks.map(({ node, radius }) => {
      const rim = radius + 5 / scale;
      return { left: node.x - rim, right: node.x + rim, top: node.y - rim, bottom: node.y + rim };
    });
    const visible = { left: (5 - view.x) / scale, top: (5 - view.y) / scale,
      right: (width - 5 - view.x) / scale, bottom: (height - 5 - view.y) / scale };
    labels.sort((a, b) => b.priority - a.priority || a.node.label.localeCompare(b.node.label));
    // A name over another named company's square would leave that company's own name without a node.
    const squares = labels.filter(({ node }) => node.kind === "issuer").map(({ node, radius }) => ({ id: node.id,
      box: { left: node.x - radius, right: node.x + radius, top: node.y - radius, bottom: node.y + radius } }));
    for (const label of labels) {
      this.drawNodeLabel(label, scale, visible, boxes, squares, label.node.id === hoveredId,
        label.node.id === hoveredId ? held : undefined);
    }
    ctx.globalAlpha = 1;
    for (const item of [active, pointed]) {
      const edge = item?.kind === "edge" ? shown.find(({ id }) => id === item.data.id) : undefined;
      if (edge) this.drawEdgeLabel(edge, scale, boxes);
    }
    this.drawFlash(scale);
    ctx.restore();
    if (transition && progress >= 1) this.transition = null;
  }

  /** Names the relationship beside the middle of its curve, so a selected link reads without the inspector. */
  private drawEdgeLabel(edge: SceneEdge, scale: number, boxes: Box[]) {
    const { ctx } = this;
    const mid = curvePoint(edge, control(edge), 0.5);
    const text = relationshipLabel(edge);
    ctx.font = `500 ${11.5 / scale}px "Outfit Variable", ui-sans-serif, system-ui, sans-serif`;
    const width = ctx.measureText(text).width + 14 / scale, height = 20 / scale;
    const box = { left: mid.x - width / 2, right: mid.x + width / 2, top: mid.y - height / 2, bottom: mid.y + height / 2 };
    if (boxes.some((other) => overlaps(box, other))) return;
    boxes.push(box);
    ctx.beginPath(); ctx.roundRect(box.left, box.top, width, height, 10 / scale);
    ctx.fillStyle = "rgba(22,30,43,.95)"; ctx.fill();
    ctx.strokeStyle = strokeOf(edge);
    ctx.lineWidth = 1 / scale; ctx.stroke();
    ctx.fillStyle = "#f4f7ff"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(text, mid.x, mid.y + 0.5 / scale);
  }

  private drawFlash(scale: number) {
    if (!this.flashing) return;
    const node = this.scene.byId.get(this.flashing.id);
    const age = (performance.now() - this.flashing.started) / FLASH_MS;
    if (!node || age >= 1) { this.flashing = null; return; }
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const { ctx } = this;
    const grow = reduced ? 0.5 : age;
    ctx.globalAlpha = reduced ? 0.9 * (1 - age) : 1 - age;
    ctx.beginPath(); ctx.arc(node.x, node.y, node.radius + (6 + grow * 22) / scale, 0, Math.PI * 2);
    ctx.strokeStyle = "#91b2ff"; ctx.lineWidth = 2.5 / scale; ctx.stroke();
    ctx.globalAlpha = 1;
  }

  /** Rings a company for a moment, so the eye finds it after the camera moves. */
  flash(id: string) { this.flashing = { id, started: performance.now() }; this.invalidate(); }

  private readonly frame = () => {
    this.loop = 0;
    if (!this.alive) return;
    if (this.pointer.dragging || this.heat > 0) {
      const motion = this.layout.step(this.pointer.dragging);
      if (this.pointer.dragging) this.calmFrames = 0;
      else {
        this.heat -= 1; this.layoutAge += 1;
        this.calmFrames = motion < 0.025 ? this.calmFrames + 1 : 0;
        if (this.calmFrames >= 14 || this.layoutAge >= 720) this.finishLayout();
        else if (this.heat <= 0) this.heat = 60;
      }
      this.dirty = true;
    }
    if (this.transition || this.flashing) this.dirty = true;
    if (this.dirty) { this.draw(); this.dirty = false; }
    if (this.pointer.dragging || this.heat > 0 || this.transition || this.flashing) this.wake();
  };

  // ---- camera --------------------------------------------------------------------------------------------------------

  private resize() {
    const box = this.canvas.parentElement!.getBoundingClientRect();
    const { view } = this;
    const resized = view.width !== box.width || view.height !== box.height;
    view.dpr = Math.min(window.devicePixelRatio || 1, 2);
    view.width = box.width; view.height = box.height;
    this.canvas.width = Math.round(box.width * view.dpr); this.canvas.height = Math.round(box.height * view.dpr);
    if (resized && !this.holdsCamera()) this.fit(false, this.selectionNodes(this.highlight.pinned));
    this.invalidate();
  }

  fit(animate: boolean, selection: SceneNode[] = []) {
    const nodes = selection.length ? selection : this.scene.nodes, { view } = this;
    if (!nodes.length || !view.width) return false;
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
    const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    // Leave room for the controls that float over the canvas.
    const { top, bottom } = this.insets;
    const horizontal = Math.max(1, view.width - (selection.length ? 210 : 0));
    const vertical = Math.max(1, view.height - top - bottom - (selection.length ? 54 : 0));
    const padding = selection.length ? 36 : 120;
    const scale = Math.max(0.12, Math.min(selection.length ? 2.4 : 1.6, horizontal / (maxX - minX + padding), vertical / (maxY - minY + padding)));
    const target = { x: view.width / 2 - (minX + maxX) / 2 * scale, y: top + (view.height - top - bottom) / 2 - (minY + maxY) / 2 * scale, scale };
    const changed = target.x !== view.x || target.y !== view.y || target.scale !== view.scale;
    this.moveCamera(target, animate);
    return changed;
  }

  /** Fits on the next frame, once the scene just set has been laid out at least once. */
  fitSoon() {
    const move = this.cameraMove;
    requestAnimationFrame(() => { if (this.alive && move === this.cameraMove) this.fit(true); });
  }

  setInsets(top: number, bottom: number, refit = true) {
    this.insets = { top, bottom };
    if (refit && !this.holdsCamera()) this.fit(true, this.selectionNodes(this.highlight.pinned));
  }

  /** The part of the canvas left clear by the controls, in screen pixels. */
  private area() {
    const { view, insets } = this, margin = 32;
    return { left: margin, right: view.width - margin, top: insets.top, bottom: Math.max(insets.top + 40, view.height - insets.bottom) };
  }

  private moveCamera(target: Camera, animate: boolean) {
    const { view } = this;
    const move = ++this.cameraMove;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!animate || reduced) { Object.assign(view, target); this.invalidate(); return; }
    const from = { x: view.x, y: view.y, scale: view.scale }, started = performance.now();
    const tick = (now: number) => {
      if (!this.alive || move !== this.cameraMove) return;
      const p = Math.min(1, (now - started) / 320), e = 1 - Math.pow(1 - p, 3);
      view.x = from.x + (target.x - from.x) * e; view.y = from.y + (target.y - from.y) * e;
      view.scale = from.scale + (target.scale - from.scale) * e;
      this.invalidate();
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  camera(): Camera { const { x, y, scale } = this.view; return { x, y, scale }; }

  setCamera(camera: Camera, animate = true) { this.moveCamera(camera, animate); }

  /** Puts the camera back and keeps it there while the panels around the canvas return to their size, which would refit it. */
  holdCamera(camera: Camera) { this.held = camera; this.moveCamera(camera, false); }
  releaseCamera() { this.held = null; }

  /** A pan or zoom since the camera was put back ends the hold. */
  private holdsCamera() {
    const { held, view } = this;
    return held !== null && held.x === view.x && held.y === view.y && held.scale === view.scale;
  }

  /** Reveals an item on the next frame, once the scene just set has been laid out at least once. */
  revealSoon(item: Item) {
    const move = this.cameraMove;
    requestAnimationFrame(() => { if (this.alive && move === this.cameraMove) this.reveal(item); });
  }

  centreOn(node: SceneNode) {
    const { view } = this, area = this.area();
    const scale = Math.max(view.scale, 1.1);
    this.moveCamera({ x: (area.left + area.right) / 2 - node.x * scale, y: (area.top + area.bottom) / 2 - node.y * scale, scale }, true);
  }

  /**
   * Brings a node, or both ends of a link, into the uncovered part of the canvas. Leaves the camera alone when they are
   * already there, and zooms out only as far as a long link needs.
   */
  reveal(item: Item) {
    const { view } = this, area = this.area();
    const ends = item.kind === "node" ? [this.scene.byId.get(item.data.id)]
      : (() => { const edge = this.scene.edgeById.get(item.data.id); return edge ? [edge.a, edge.b] : []; })();
    const nodes = ends.filter((node): node is SceneNode => Boolean(node));
    if (!nodes.length) return;
    const pad = 24;
    const minX = Math.min(...nodes.map((n) => n.x - n.radius)), maxX = Math.max(...nodes.map((n) => n.x + n.radius));
    const minY = Math.min(...nodes.map((n) => n.y - n.radius)), maxY = Math.max(...nodes.map((n) => n.y + n.radius + 18));
    const onScreen = minX * view.scale + view.x >= area.left && maxX * view.scale + view.x <= area.right
      && minY * view.scale + view.y >= area.top && maxY * view.scale + view.y <= area.bottom;
    if (onScreen) return;
    const scale = Math.max(0.12, Math.min(view.scale, (area.right - area.left - 2 * pad) / Math.max(1, maxX - minX),
      (area.bottom - area.top - 2 * pad) / Math.max(1, maxY - minY)));
    this.moveCamera({ x: (area.left + area.right) / 2 - (minX + maxX) / 2 * scale,
      y: (area.top + area.bottom) / 2 - (minY + maxY) / 2 * scale, scale }, true);
  }

  zoomBy(factor: number, sx = this.view.width / 2, sy = this.view.height / 2, animate = false) {
    const { view } = this;
    const wx = (sx - view.x) / view.scale, wy = (sy - view.y) / view.scale;
    const scale = clamp(view.scale * factor, 0.12, 4);
    const changed = scale !== view.scale;
    const target = { x: sx - wx * scale, y: sy - wy * scale, scale };
    if (animate) this.moveCamera(target, true);
    else { this.cameraMove += 1; Object.assign(view, target); this.invalidate(); }
    return changed;
  }

  // ---- pointer -------------------------------------------------------------------------------------------------------

  private hitTest(clientX: number, clientY: number): Item | null {
    const { view } = this;
    const rect = this.canvas.getBoundingClientRect();
    const x = (clientX - rect.left - view.x) / view.scale, y = (clientY - rect.top - view.y) / view.scale;
    const inLabel = ({ box, node }: NodeLabel, pad: number) => this.scene.byId.has(node.id)
      && contains({ left: box.left - pad, right: box.right + pad, top: box.top - pad, bottom: box.bottom + pad }, x, y);
    const hovered = this.hovered?.kind === "node" ? this.hovered.data.id : null;
    const label = this.nodeLabels.find((item) => item.node.id === hovered && inLabel(item, LABEL_HOLD / view.scale))
      ?? this.nodeLabels.find((item) => inLabel(item, 0));
    if (label) return { kind: "node", data: this.scene.byId.get(label.node.id)! };
    let best: Item | null = null, distance = Infinity;
    for (const node of this.scene.nodes) {
      const d = Math.hypot(x - node.x, y - node.y);
      if (d <= nodeRadius(node, view.scale) + 7 / view.scale && d < distance) { best = { kind: "node", data: node }; distance = d; }
    }
    if (best) return best;
    const threshold = (this.pointerType === "mouse" ? 9 : 16) / view.scale;
    for (const edge of shownLinks(this.scene, this.highlight.pinned)) {
      const c = control(edge);
      for (let i = 0; i <= 24; i += 1) {
        const p = curvePoint(edge, c, i / 24);
        const d = Math.hypot(x - p.x, y - p.y);
        if (d < threshold && d < distance) { best = { kind: "edge", data: edge }; distance = d; }
      }
    }
    return best;
  }

  /**
   * The company an arrow key moves to: the nearest in that direction, weighing how far it strays from the arrow's line.
   * With none current it starts from the one nearest the middle of the view. Home and End go to the best and least linked.
   */
  private nextNode(key: string): SceneNode | null {
    const { nodes } = this.scene;
    if (!nodes.length) return null;
    if (key === "Home" || key === "End") {
      const ordered = [...nodes].sort((a, b) => Number(b.kind === "issuer") - Number(a.kind === "issuer") || b.degree - a.degree);
      return key === "Home" ? ordered[0] : ordered[ordered.length - 1];
    }
    const pinned = this.highlight.pinned;
    const from = this.hovered?.kind === "node" ? this.scene.byId.get(this.hovered.data.id)
      : pinned?.kind === "node" ? this.scene.byId.get(pinned.data.id) : undefined;
    if (!from) {
      const area = this.area(), { view } = this;
      const cx = ((area.left + area.right) / 2 - view.x) / view.scale, cy = ((area.top + area.bottom) / 2 - view.y) / view.scale;
      return nodes.reduce((best, node) => Math.hypot(node.x - cx, node.y - cy) < Math.hypot(best.x - cx, best.y - cy) ? node : best);
    }
    const [ax, ay] = ({ ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[key];
    let best: SceneNode | null = null, bestScore = Infinity;
    for (const node of nodes) {
      if (node === from) continue;
      const dx = node.x - from.x, dy = node.y - from.y, along = dx * ax + dy * ay;
      if (along <= 0) continue;
      const across = Math.abs(dx * ay - dy * ax);
      // Within about 60 degrees of the arrow, nearer and straighter wins.
      if (across > along * 1.8) continue;
      const score = along + across * 2.2;
      if (score < bestScore) { best = node; bestScore = score; }
    }
    return best ?? from;
  }

  private listen() {
    const { canvas, pointer, view } = this;
    const options = { signal: this.listeners.signal };
    const touches = new Map<number, Point>();
    let dragId: number | null = null;
    const endDrag = () => {
      dragId = null;
      pointer.down = null; pointer.origin = null; pointer.candidate = null; pointer.dragging = null; pointer.panning = false;
      canvas.classList.remove("dragging");
    };
    canvas.addEventListener("pointerdown", (event) => {
      const position = { x: event.clientX, y: event.clientY };
      if (event.pointerType === "touch") {
        if (dragId !== null && !touches.has(dragId)) return;
        touches.set(event.pointerId, position);
      } else if (dragId !== null || touches.size) return;
      this.pointerType = event.pointerType || "mouse";
      this.cameraMove += 1;
      canvas.setPointerCapture(event.pointerId);
      if (touches.size > 1) {
        endDrag();
        return;
      }
      dragId = event.pointerId;
      pointer.down = position;
      pointer.origin = position; pointer.moved = false;
      const hit = this.hitTest(event.clientX, event.clientY);
      if (hit && hit.kind === "node") pointer.candidate = hit.data;
      else pointer.panning = true;
      canvas.classList.add("dragging");
    }, options);
    canvas.addEventListener("pointermove", (event) => {
      if (touches.has(event.pointerId)) {
        const [first, second] = touches.values();
        touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (second) {
          const [nextFirst, nextSecond] = touches.values();
          if (first === nextFirst && second === nextSecond) return;
          const previous = pinchFrame(first, second), current = pinchFrame(nextFirst, nextSecond);
          const rect = canvas.getBoundingClientRect();
          view.x += current.x - previous.x;
          view.y += current.y - previous.y;
          this.zoomBy(current.distance / previous.distance, current.x - rect.left, current.y - rect.top);
          return;
        }
      } else if (touches.size || event.pointerType === "touch") return;
      if (dragId !== null && event.pointerId !== dragId) return;
      this.pointerType = event.pointerType || "mouse";
      if (pointer.down) {
        const dx = event.clientX - pointer.down.x, dy = event.clientY - pointer.down.y;
        const travelled = pointer.origin ? Math.hypot(event.clientX - pointer.origin.x, event.clientY - pointer.origin.y) : 0;
        if (travelled > 5) pointer.moved = true;
        if (pointer.candidate && pointer.moved) {
          pointer.dragging = pointer.candidate; pointer.candidate = null;
          this.warmLayout(100);
        }
        if (pointer.dragging) { pointer.dragging.x += dx / view.scale; pointer.dragging.y += dy / view.scale; pointer.dragging.vx = 0; pointer.dragging.vy = 0; }
        else if (pointer.panning) { view.x += dx; view.y += dy; }
        pointer.down = { x: event.clientX, y: event.clientY };
        this.invalidate();
        return;
      }
      const hit = this.hitTest(event.clientX, event.clientY);
      if (keyOf(hit) !== keyOf(this.hovered)) {
        this.hovered = hit; canvas.classList.toggle("hovering", Boolean(hit)); this.invalidate(); this.events.hover(hit);
      }
    }, options);
    const release = (event: PointerEvent) => {
      const releasedTouch = touches.delete(event.pointerId);
      if (event.pointerId === dragId) {
        if (!pointer.moved && event.type === "pointerup") this.events.pick(this.hitTest(event.clientX, event.clientY));
        endDrag();
      } else if (releasedTouch && touches.size === 1) {
        // The remaining finger can pan, but lifting it must not select anything.
        const [[id, position]] = touches;
        dragId = id;
        pointer.down = position;
        pointer.origin = position; pointer.moved = true; pointer.panning = true;
        canvas.classList.add("dragging");
      }
    };
    canvas.addEventListener("pointerup", release, options);
    canvas.addEventListener("pointercancel", release, options);
    canvas.addEventListener("lostpointercapture", release, options);
    canvas.addEventListener("pointerleave", () => {
      if (dragId !== null || touches.size) return;
      if (this.hovered || this.highlight.hover) {
        this.hovered = null; canvas.classList.remove("hovering"); this.invalidate(); this.events.hover(null);
      }
    }, options);
    // React's wheel handler is passive, so it could not keep the page from scrolling.
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const unit = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 : event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? view.height : 1;
      const delta = clamp(event.deltaY * unit, -100, 100);
      this.zoomBy(Math.exp(-delta * 0.0015), event.clientX - rect.left, event.clientY - rect.top);
    }, { passive: false, signal: this.listeners.signal });
    canvas.addEventListener("keydown", (event) => {
      const navigation = ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp", "Home", "End"];
      if (navigation.includes(event.key)) {
        event.preventDefault(); event.stopPropagation();
        const node = this.nextNode(event.key);
        if (!node) return;
        this.hovered = { kind: "node", data: node };
        canvas.classList.add("hovering");
        canvas.setAttribute("aria-label", `Company link network. ${node.label}, ${node.degree} links. Press Enter to select.`);
        this.centreOn(node); this.events.hover(this.hovered); this.invalidate();
        return;
      }
      if ((event.key === "Enter" || event.key === " ") && this.hovered) {
        event.preventDefault(); event.stopPropagation(); this.events.pick(this.hovered);
      } else if (event.key === "Escape") {
        event.preventDefault(); event.stopPropagation(); this.events.pick(null);
      }
    }, options);
    canvas.addEventListener("blur", () => {
      canvas.setAttribute("aria-label", "Company link network. Arrow keys move to the nearest company in that direction and Enter selects it.");
    }, options);
  }
}
