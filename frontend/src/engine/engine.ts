// The canvas half: layout, drawing, camera and pointer. It keeps its state outside React and reads what to highlight
// from the viewer store on each frame.
import { clamp, colourOf, companyInitials, companyLogo, DIRECTED, keyOf, kindLabel, kindOf, relationshipLabel, STATUS_STROKE, TYPE_STROKE } from "../data";
import type { Highlight, Item, Payload, Scene, SceneEdge, SceneNode } from "../types";
import { EMPTY_SCENE } from "./scene";

const SETTLE = 0.3;
const CLUSTER_GAP = 86;
// The best-linked filers keep their names at any zoom, so the opening view has places to start from.
const LANDMARKS = 14;
// With nothing hovered, pinned or searched, links sit back so the companies read first.
const RESTING_LINK_ALPHA = 0.62;
// Links across communities and stale links sit back further still, so each community reads as one group.
const RESTING_CROSS_ALPHA = 0.11;
const RESTING_STALE_FACTOR = 0.5;
const COMMUNITY_PULL = 0.0016;
// Extra room around a name before another may sit beside it.
const LABEL_MARGIN = 6;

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
  enteringNodes: Set<string>; enteringEdges: Set<number>; changedNodes: Set<string>; changedEdges: Set<number>;
}

interface CommunityGeometry {
  colour: number; nodes: SceneNode[]; x: number; y: number; radius: number; layoutRadius: number;
}

interface Box { left: number; right: number; top: number; bottom: number }
interface CompanyCard { box: Box; node: SceneNode; highlighted: boolean }
const overlaps = (a: Box, b: Box) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
const contains = (box: Box, x: number, y: number) => x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;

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

function arrowEnd(edge: SceneEdge, c: { x: number; y: number }, target: Box | undefined) {
  const distance = Math.max(1, Math.hypot(edge.b.x - edge.a.x, edge.b.y - edge.a.y));
  if (!target) return curvePoint(edge, c, 1 - Math.min(0.45, (edge.b.radius + 2) / distance));
  let outside = 0, inside = 1;
  for (let i = 0; i < 10; i++) {
    const mid = (outside + inside) / 2;
    const point = curvePoint(edge, c, mid);
    if (contains(target, point.x, point.y)) inside = mid;
    else outside = mid;
  }
  return curvePoint(edge, c, outside);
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
  private cards = new Map<string, CompanyCard>();
  private readonly logoImages = new Map<string, HTMLImageElement>();
  private hovered: Item | null = null;
  private transition: SceneTransition | null = null;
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

  constructor(canvas: HTMLCanvasElement, highlight: Highlight, events: EngineEvents,
    private readonly logos?: Payload["company_logos"]) {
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
    const changedNodes = new Set(scene.nodes.filter((node) => this.communities.has(node.id)
      && this.communities.get(node.id) !== node.colour).map((node) => node.id));
    const changedEdges = new Set(scene.edges.filter((edge) => {
      const old = previous.edgeById.get(edge.id);
      return old && (old.status !== edge.status || old.range.length !== edge.range.length || old.evidence_count !== edge.evidence_count);
    }).map((edge) => edge.id));
    const communityChanges = scene.nodes.filter((node) => this.communities.has(node.id) && this.communities.get(node.id) !== node.colour).length;
    this.scene = scene;
    this.communities = new Map(scene.nodes.map((node) => [node.id, node.colour]));
    this.landmarks = new Set(scene.nodes.filter((node) => node.kind === "issuer")
      .sort((a, b) => b.degree - a.degree).slice(0, LANDMARKS).map((node) => node.id));
    if (previous.nodes.length && (enteringNodes.size || enteringEdges.size || leavingNodes.length || leavingEdges.length
      || changedNodes.size || changedEdges.size)) {
      this.transition = { started: performance.now(), duration: 320, leavingNodes, leavingEdges, enteringNodes, enteringEdges,
        changedNodes, changedEdges };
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
    if (freeze) this.finishLayout(); else this.warmLayout(warm);
    this.invalidate();
  }

  /** Lets the first layout converge before fitting, so it never visibly freezes partway through settling. */
  settle() {
    let calm = 0;
    for (let i = 0; i < 420; i += 1) {
      const motion = this.simulate();
      calm = motion < 0.025 ? calm + 1 : 0;
      if (i >= 180 && calm >= 14) break;
    }
    this.finishLayout();
    this.fit(false);
  }

  private wake() { if (!this.loop && this.alive) this.loop = requestAnimationFrame(this.frame); }

  private warmLayout(frames: number) {
    if (frames <= 0) return;
    this.heat = Math.max(this.heat, frames);
    this.layoutAge = 0; this.calmFrames = 0;
    this.wake();
  }

  private finishLayout() {
    this.heat = 0; this.layoutAge = 0; this.calmFrames = 0;
    for (const node of this.scene.nodes) { node.vx = 0; node.vy = 0; }
  }

  invalidate() { this.dirty = true; this.wake(); }

  // ---- layout and drawing --------------------------------------------------------------------------------------------

  private communityGeometry(live: SceneNode[]) {
    const groups = new Map<number, CommunityGeometry>();
    for (const node of live) {
      if (node.colour === null || node.colour === undefined) continue;
      const group = groups.get(node.colour) || { colour: node.colour, nodes: [], x: 0, y: 0, radius: 0, layoutRadius: 0 };
      group.nodes.push(node); group.x += node.x; group.y += node.y;
      groups.set(node.colour, group);
    }
    for (const group of groups.values()) {
      group.x /= group.nodes.length; group.y /= group.nodes.length;
      group.radius = Math.max(...group.nodes.map((node) => Math.hypot(node.x - group.x, node.y - group.y) + node.radius));
      // Large communities claim the room they take up, so neighbouring groups stop bleeding into them.
      group.layoutRadius = Math.min(260, Math.max(45, group.radius));
    }
    return [...groups.values()];
  }

  private separateCommunities(live: SceneNode[]) {
    const groups = this.communityGeometry(live);
    for (const group of groups) {
      for (const node of group.nodes) {
        node.vx += (group.x - node.x) * COMMUNITY_PULL;
        node.vy += (group.y - node.y) * COMMUNITY_PULL;
      }
    }
    for (let i = 0; i < groups.length; i += 1) {
      const a = groups[i];
      for (let j = i + 1; j < groups.length; j += 1) {
        const b = groups[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let distance = Math.hypot(dx, dy);
        if (distance < 1) {
          const angle = ((a.colour * 37 + b.colour * 61) % 360) * Math.PI / 180;
          dx = Math.cos(angle); dy = Math.sin(angle); distance = 1;
        }
        const wanted = a.layoutRadius + b.layoutRadius + CLUSTER_GAP;
        if (distance >= wanted) continue;
        const force = Math.min(0.38, (wanted - distance) * 0.003);
        const fx = dx / distance * force, fy = dy / distance * force;
        for (const node of a.nodes) { node.vx -= fx; node.vy -= fy; }
        for (const node of b.nodes) { node.vx += fx; node.vy += fy; }
      }
    }
  }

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
    this.separateCommunities(live);
    for (const edge of this.scene.edges) {
      const dx = edge.b.x - edge.a.x, dy = edge.b.y - edge.a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      // A company with a single link sits close to its only partner instead of on a long spoke.
      const leaf = Math.min(edge.a.degree, edge.b.degree) <= 1;
      const desired = leaf ? 30 + Math.min(16, Math.max(edge.a.degree, edge.b.degree) * 0.4)
        : 54 + Math.min(50, (edge.a.degree + edge.b.degree) * 1.2);
      const sameCommunity = edge.a.colour !== null && edge.a.colour !== undefined && edge.a.colour === edge.b.colour;
      const strength = leaf ? 0.004 : sameCommunity ? (DIRECTED.has(edge.type) ? 0.003 : 0.0012) : (DIRECTED.has(edge.type) ? 0.0006 : 0.0003);
      const force = (dist - desired) * strength;
      edge.a.vx += dx / dist * force; edge.a.vy += dy / dist * force;
      edge.b.vx -= dx / dist * force; edge.b.vy -= dy / dist * force;
    }
    let motion = 0;
    for (const node of live) {
      if (node === this.pointer.dragging) continue;
      node.vx *= 0.86; node.vy *= 0.86;
      node.x += node.vx * SETTLE; node.y += node.vy * SETTLE;
      motion += Math.hypot(node.vx, node.vy) * SETTLE;
    }
    return live.length ? motion / live.length : 0;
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

  private placeCards(scale: number) {
    const { ctx, highlight } = this;
    const cards = new Map<string, CompanyCard>();
    const nodes = this.selectionNodes(highlight.pinned);
    const dimensions = this.view.width < 760 ? { width: 104, height: 37 } : { width: 174, height: 46 };
    ctx.font = `600 ${13 / scale}px system-ui, sans-serif`;
    for (const [index, node] of nodes.entries()) {
      const highlighted = index === 0 || highlight.pinned?.kind === "edge";
      const width = clamp(ctx.measureText(node.label).width * scale + 50, 80, dimensions.width) / scale;
      const height = dimensions.height / scale;
      const box = { left: node.x - width / 2, right: node.x + width / 2, top: node.y - height / 2, bottom: node.y + height / 2 };
      if ([...cards.values()].some((card) => overlaps(box, card.box))) continue;
      cards.set(node.id, { box, node, highlighted });
    }
    return cards;
  }

  private drawLogo(id: string, height: number) {
    const url = companyLogo(this.logos, id);
    if (!url) return false;
    let image = this.logoImages.get(url);
    if (!image) {
      image = new Image();
      image.onload = () => this.invalidate();
      image.src = url;
      this.logoImages.set(url, image);
    }
    if (!image.complete || !image.naturalWidth || !image.naturalHeight) return false;
    const scale = 24 / Math.max(image.naturalWidth, image.naturalHeight);
    const width = image.naturalWidth * scale, logoHeight = image.naturalHeight * scale;
    this.ctx.drawImage(image, 20 - width / 2, (height - logoHeight) / 2, width, logoHeight);
    return true;
  }

  private drawCard({ box, node, highlighted }: CompanyCard, scale: number) {
    const { ctx } = this;
    ctx.save();
    ctx.translate(box.left, box.top);
    ctx.scale(1 / scale, 1 / scale);
    const width = (box.right - box.left) * scale, height = (box.bottom - box.top) * scale;
    ctx.beginPath(); ctx.roundRect(0, 0, width, height, 9);
    ctx.fillStyle = highlighted ? "#17243b" : "#151d29";
    ctx.strokeStyle = highlighted ? "#91b2ff" : "#5d6e87";
    ctx.lineWidth = highlighted ? 2 : 1;
    if (highlighted) { ctx.shadowColor = "#5b8cff80"; ctx.shadowBlur = 14; }
    ctx.fill(); ctx.stroke();
    ctx.shadowBlur = 0;
    ctx.textBaseline = "middle";
    if (!this.drawLogo(node.id, height)) {
      ctx.beginPath(); ctx.roundRect(8, height / 2 - 12, 24, 24, node.kind === "issuer" ? 5 : 12);
      ctx.fillStyle = colourOf(node); ctx.fill();
      ctx.textAlign = "center";
      ctx.font = "700 10px system-ui, sans-serif"; ctx.fillStyle = "#17131e";
      ctx.fillText(companyInitials(node.label), 20, height / 2);
    }
    const max = width - 48;
    ctx.textAlign = "left"; ctx.font = "600 13px system-ui, sans-serif"; ctx.fillStyle = "#f4f7ff";
    const chars = Array.from(node.label);
    let label = node.label;
    if (ctx.measureText(label).width > max) {
      while (chars.length && ctx.measureText(chars.join("") + "…").width > max) chars.pop();
      label = chars.join("") + "…";
    }
    const subtitle = node.ticker || (kindOf(node) === "counterparty" ? undefined : kindLabel(node));
    ctx.fillText(label, 40, height / 2 - (subtitle ? 7 : 0));
    if (subtitle) {
      ctx.fillStyle = "#aab7ca"; ctx.font = "500 10px system-ui, sans-serif";
      ctx.fillText(subtitle, 40, height / 2 + 8, max);
    }
    ctx.restore();
  }

  private drawLeaving(progress: number, scale: number) {
    const transition = this.transition;
    if (!transition || progress >= 1) return;
    const { ctx } = this;
    ctx.globalAlpha = (1 - progress) * 0.72;
    for (const edge of transition.leavingEdges) {
      const c = control(edge);
      ctx.beginPath(); ctx.moveTo(edge.a.x, edge.a.y); ctx.quadraticCurveTo(c.x, c.y, edge.b.x, edge.b.y);
      ctx.strokeStyle = edge.type === "supplies_to" || edge.status !== "active"
        ? STATUS_STROKE[edge.status] : TYPE_STROKE[edge.type];
      ctx.lineWidth = 0.8 / scale;
      ctx.stroke();
    }
    for (const node of transition.leavingNodes) {
      ctx.beginPath(); ctx.arc(node.x, node.y, node.radius * (1 - progress * 0.12), 0, Math.PI * 2);
      ctx.fillStyle = colourOf(node); ctx.fill();
    }
    ctx.globalAlpha = 1;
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
    this.cards = this.placeCards(scale);
    const near = this.related(active);
    const pointed = this.hovered && keyOf(this.hovered) !== keyOf(active) ? this.hovered : null;
    if (pointed) {
      const extra = this.related(pointed);
      for (const id of extra.nodes) near.nodes.add(id);
      for (const id of extra.edges) near.edges.add(id);
    }
    const searching = found !== null;
    const resting = !active && !searching;
    for (const edge of this.scene.edges) {
      const selected = near.edges.has(edge.id);
      const changed = Boolean(transition?.changedEdges.has(edge.id));
      const dimmed = (active && !selected) || (searching && !matches(edge.a) && !matches(edge.b));
      const crossCommunity = edge.a.colour !== null && edge.b.colour !== null && edge.a.colour !== edge.b.colour;
      const stale = edge.status === "stale";
      const proseLink = edge.type === "competes_with" || edge.type === "partners_with";
      const restingAlpha = (crossCommunity ? RESTING_CROSS_ALPHA : RESTING_LINK_ALPHA) * (stale ? RESTING_STALE_FACTOR : 1) * (proseLink ? 0.65 : 1);
      const zoomAlpha = scale < 0.55 && !selected ? (crossCommunity ? 0.55 : 0.82) : 1;
      ctx.globalAlpha = (transition?.enteringEdges.has(edge.id) ? progress : 1) * (resting ? restingAlpha : 1) * zoomAlpha;
      const c = control(edge);
      ctx.beginPath(); ctx.moveTo(edge.a.x, edge.a.y); ctx.quadraticCurveTo(c.x, c.y, edge.b.x, edge.b.y);
      const base = edge.type === "supplies_to" || edge.status !== "active" ? STATUS_STROKE[edge.status] : TYPE_STROKE[edge.type];
      ctx.strokeStyle = selected ? (edge.type === "supplies_to" && edge.status === "active" ? STATUS_STROKE.active : "rgba(145,178,255,.95)")
        : changed ? `rgba(174,197,255,${0.96 - progress * 0.28})`
        : dimmed ? "rgba(131,127,143,.07)" : (base || STATUS_STROKE.active);
      const baseWidth = 0.85 + Math.min(1.6, Math.log2(1 + edge.evidence_count) * 0.35);
      ctx.lineWidth = (selected ? 2.6 : changed ? baseWidth + (1 - progress) * 1.4 : baseWidth * (crossCommunity ? 0.72 : 1)) / scale;
      ctx.setLineDash(edge.type === "competes_with" ? [5 / scale, 4 / scale] : edge.type === "partners_with" ? [1.5 / scale, 3 / scale]
        : stale && !resting ? [3 / scale, 3 / scale] : []);
      ctx.stroke();
      ctx.setLineDash([]);
      if (DIRECTED.has(edge.type) && !dimmed && (selected || scale > (crossCommunity ? 1.05 : 0.75))) {
        // The arrowhead sits where the curve meets the target's rim, pointing along the curve.
        const end = arrowEnd(edge, c, this.cards.get(edge.target)?.box);
        const angle = Math.atan2(edge.b.y - c.y, edge.b.x - c.x);
        const size = (selected ? 8 : 6) / scale;
        ctx.beginPath(); ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - Math.cos(angle - 0.42) * size, end.y - Math.sin(angle - 0.42) * size);
        ctx.lineTo(end.x - Math.cos(angle + 0.42) * size, end.y - Math.sin(angle + 0.42) * size);
        ctx.closePath(); ctx.fillStyle = ctx.strokeStyle; ctx.fill();
      }
    }
    ctx.globalAlpha = 1;
    const labels: { node: SceneNode; selected: boolean; near: boolean; match: boolean; alpha: number; priority: number }[] = [];
    for (const node of this.scene.nodes) {
      if (this.cards.has(node.id)) continue;
      const match = matches(node);
      const isNear = near.nodes.has(node.id);
      const selected = active && active.kind === "node" && active.data.id === node.id;
      const dimmed = (active && !isNear) || (searching && !match);
      const appear = transition?.enteringNodes.has(node.id) ? progress : 1;
      const changed = Boolean(transition?.changedNodes.has(node.id));
      const radius = node.radius * (0.84 + appear * 0.16);
      ctx.globalAlpha = (dimmed ? 0.16 : 1) * appear;
      if (isNear || changed || (searching && match)) {
        const glow = ctx.createRadialGradient(node.x, node.y, radius, node.x, node.y, radius + 8);
        glow.addColorStop(0, changed ? `rgba(145,178,255,${0.32 * (1 - progress)})` : "rgba(91,140,255,.2)");
        glow.addColorStop(1, "rgba(91,140,255,0)");
        ctx.beginPath(); ctx.arc(node.x, node.y, radius + 8, 0, Math.PI * 2); ctx.fillStyle = glow; ctx.fill();
      }
      ctx.beginPath();
      if (node.kind === "issuer") {
        const outer = radius + (selected ? 2 : 0);
        ctx.roundRect(node.x - outer, node.y - outer, outer * 2, outer * 2, Math.max(2, outer * 0.36));
      } else ctx.arc(node.x, node.y, radius + (selected ? 2 : 0), 0, Math.PI * 2);
      ctx.fillStyle = colourOf(node); ctx.fill();
      ctx.strokeStyle = selected ? "#f4f1ff" : node.kind === "issuer" ? "rgba(255,255,255,.75)" : "rgba(255,255,255,.22)";
      ctx.lineWidth = (selected ? 2 : node.kind === "issuer" ? 1.3 : 0.6) / scale; ctx.stroke();
      const moreLabels = this.highlight.labelDensity === "more";
      const showLabel = selected || isNear || (searching && match) || this.landmarks.has(node.id)
        || (node.kind === "issuer" && scale > (moreLabels ? 0.5 : 0.75))
        || (moreLabels && (node.degree > 1 || scale > 1.05)) || scale > 1.7;
      if (showLabel && !dimmed && appear > 0.25) labels.push({ node, selected: Boolean(selected), near: isNear, match, alpha: appear,
        priority: selected ? 10000 : searching && match ? 9000 : isNear ? 8000 : node.kind === "issuer" ? 1000 + node.degree : node.degree });
    }
    ctx.globalAlpha = 1;
    const boxes = [...this.cards.values()].map(({ box }) => box);
    labels.sort((a, b) => b.priority - a.priority || a.node.label.localeCompare(b.node.label));
    for (const label of labels) {
      const { node, selected } = label;
      const weight = selected || node.kind === "issuer" ? 500 : 400;
      ctx.font = `${weight} ${12.5 / scale}px "Outfit", ui-sans-serif, system-ui, sans-serif`;
      const textWidth = ctx.measureText(node.label).width;
      const baseline = node.y + node.radius + 14 / scale;
      const box = { left: node.x - textWidth / 2 - 4 / scale, right: node.x + textWidth / 2 + 4 / scale,
        top: baseline - 12 / scale, bottom: baseline + 4 / scale };
      const m = LABEL_MARGIN / scale;
      const room = { left: box.left - m, right: box.right + m, top: box.top - m, bottom: box.bottom + m };
      if (boxes.some((other) => overlaps(room, other)) && !selected) continue;
      boxes.push(box);
      ctx.globalAlpha = label.alpha;
      ctx.beginPath(); ctx.roundRect(box.left, box.top, box.right - box.left, box.bottom - box.top, 4 / scale);
      ctx.fillStyle = selected ? "rgba(22,30,43,.94)" : "rgba(15,17,22,.78)"; ctx.fill();
      if (selected) { ctx.strokeStyle = "#91b2ff"; ctx.lineWidth = 1 / scale; ctx.stroke(); }
      ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
      ctx.fillStyle = selected ? "#f4f7ff" : "rgba(228,232,240,.9)";
      ctx.fillText(node.label, node.x, baseline);
    }
    ctx.globalAlpha = 1;
    for (const card of this.cards.values()) this.drawCard(card, scale);
    const labelled = new Set<number>();
    for (const item of [active, pointed]) {
      const edge = item?.kind === "edge" ? this.scene.edgeById.get(item.data.id) : undefined;
      if (edge && this.drawEdgeLabel(edge, scale, boxes)) labelled.add(edge.id);
    }
    for (const edge of this.scene.edges) {
      if (near.edges.has(edge.id) && this.cards.has(edge.source) && this.cards.has(edge.target) && !labelled.has(edge.id)) {
        this.drawEdgeLabel(edge, scale, boxes);
      }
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
    ctx.font = `500 ${11.5 / scale}px "Outfit", ui-sans-serif, system-ui, sans-serif`;
    const width = ctx.measureText(text).width + 14 / scale, height = 20 / scale;
    const box = { left: mid.x - width / 2, right: mid.x + width / 2, top: mid.y - height / 2, bottom: mid.y + height / 2 };
    if (boxes.some((other) => overlaps(box, other))) return false;
    boxes.push(box);
    ctx.beginPath(); ctx.roundRect(box.left, box.top, width, height, 10 / scale);
    ctx.fillStyle = "rgba(22,30,43,.95)"; ctx.fill();
    ctx.strokeStyle = edge.type === "supplies_to" && edge.status === "active" ? STATUS_STROKE.active : "rgba(145,178,255,.7)";
    ctx.lineWidth = 1 / scale; ctx.stroke();
    ctx.fillStyle = "#f4f7ff"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(text, mid.x, mid.y + 0.5 / scale);
    return true;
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
      const motion = this.simulate();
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
    for (const { box, node } of this.cards.values()) {
      if (this.scene.byId.has(node.id) && contains(box, x, y)) return { kind: "node", data: node };
    }
    let best: Item | null = null, distance = Infinity;
    for (const node of this.scene.nodes) {
      const d = Math.hypot(x - node.x, y - node.y);
      if (d <= node.radius + 7 / view.scale && d < distance) { best = { kind: "node", data: node }; distance = d; }
    }
    if (best) return best;
    const threshold = (this.pointerType === "mouse" ? 9 : 16) / view.scale;
    for (const edge of this.scene.edges) {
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
