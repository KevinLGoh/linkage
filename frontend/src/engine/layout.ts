import type { Scene, SceneEdge, SceneNode } from "../types";
import { reachOf, separate } from "./spacing";

// Leaves sit on a sunflower spiral, which stays evenly spaced at any count and never moves the leaves already placed.
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const SPIRAL_STEP = 10.4;
// The first leaf's distance from the hub, clear of the largest hub's corners.
const INNER_RADIUS = 35;
const LEAF_REACH = 8.5;
const FLOWER_MARGIN = 8.5;
const GROUP_GAP = 96;
const GROUP_PULL = 0.02;
const GROUP_PUSH = 0.12;
const CENTRE_PULL = 0.006;
const LINK_PULL = 0.004;
const CROSS_GROUP_LINK = 0.08;
// Discs packed at random leave gaps, so a group needs more room than its members' own area.
const PACKING = 1.18;
const COOLING = 0.985;
const COLDEST = 0.002;
const DRAG_HEAT = 0.3;
const GLIDE = 0.2;
const FINAL_PASSES = 400;

interface Group { members: SceneNode[]; x: number; y: number; radius: number; target: number }

const spiralRadius = (slot: number) => Math.sqrt(INNER_RADIUS ** 2 + SPIRAL_STEP ** 2 * slot);

export function slotOffset(slot: number) {
  const radius = spiralRadius(slot), angle = slot * GOLDEN_ANGLE;
  return { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius };
}

/**
 * Places a scene's companies. A company linked to only one other is a leaf with a fixed slot around it, and the two move
 * as one body, so forces act only on the companies that connect several others.
 */
export class Layout {
  private core: SceneNode[] = [];
  private leaves: { node: SceneNode; hub: SceneNode; slot: number }[] = [];
  private links: SceneEdge[] = [];
  private groups: Group[] = [];
  private readonly reaches = new Map<SceneNode, number>();
  private heat = 0;

  /** Takes a new scene. With `freeze`, only companies that have never been laid out move; with `fresh`, all start again. */
  setScene(scene: Scene, { fresh = false, freeze = false } = {}) {
    const newcomers = new Set(scene.nodes.filter((node) => node.slot === undefined));
    const flowers = new Map<SceneNode, SceneNode[]>();
    this.core = []; this.leaves = [];
    for (const node of scene.nodes) {
      const hub = hubOf(node, scene);
      // Playback keeps the arrangement it started from, so a company seen before is not moved into a slot.
      if (!hub || (freeze && node.slot?.hub !== hub.id && !newcomers.has(node))) {
        // A frozen view keeps the slots of companies it draws as free, since the full view will want them back.
        if (!freeze || newcomers.has(node)) node.slot = null;
        this.core.push(node);
        continue;
      }
      if (!flowers.has(hub)) flowers.set(hub, []);
      flowers.get(hub)!.push(node);
    }
    this.reaches.clear();
    for (const node of this.core) this.reaches.set(node, reachOf(node));
    for (const [hub, members] of flowers) {
      const last = assignSlots(hub.id, members, freeze);
      this.reaches.set(hub, spiralRadius(last) + LEAF_REACH + FLOWER_MARGIN);
      for (const node of members) this.leaves.push({ node, hub, slot: node.slot!.index });
    }
    this.links = scene.edges.filter((edge) => this.reaches.has(edge.a) && this.reaches.has(edge.b));
    const groups = new Map<number, SceneNode[]>();
    for (const node of this.core) {
      if (node.colour === null || node.colour === undefined) continue;
      if (!groups.has(node.colour)) groups.set(node.colour, []);
      groups.get(node.colour)!.push(node);
    }
    this.groups = [...groups.values()].map((members) => ({ members, x: 0, y: 0, radius: 0,
      target: PACKING * Math.sqrt(members.reduce((sum, node) => sum + this.reach(node) ** 2, 0)) }));
    if (fresh) this.seed();
    if (freeze) {
      separate(this.core, 20, { held: (node) => !newcomers.has(node), reach: this.reach });
      this.placeLeaves();
    }
  }

  /** Lets companies move again. `heat` runs from 0 to 1 and sets how far the arrangement can change. */
  warm(heat = 1) { this.heat = Math.max(this.heat, heat); }

  /** Moves everything one step and returns how far the companies moved on average. */
  step(dragging: SceneNode | null): number {
    const { core } = this;
    if (dragging) this.heat = Math.max(this.heat, DRAG_HEAT);
    const before = core.map(({ x, y }) => ({ x, y }));
    if (this.heat > COLDEST) {
      for (const edge of this.links) this.pull(edge);
      this.arrangeGroups(dragging);
      for (const node of core) {
        node.vx *= 0.8; node.vy *= 0.8;
        if (node === dragging) continue;
        node.x += (node.vx - node.x * CENTRE_PULL) * this.heat;
        node.y += (node.vy - node.y * CENTRE_PULL) * this.heat;
      }
      this.heat *= COOLING;
    }
    separate(core, 2, { held: (node) => node === dragging, reach: this.reach });
    let moved = core.reduce((sum, node, i) => sum + Math.hypot(node.x - before[i].x, node.y - before[i].y), 0);
    for (const { node, hub, slot } of this.leaves) {
      if (node === dragging) continue;
      const offset = slotOffset(slot);
      const dx = (hub.x + offset.x - node.x) * GLIDE, dy = (hub.y + offset.y - node.y) * GLIDE;
      node.x += dx; node.y += dy;
      moved += Math.hypot(dx, dy);
    }
    return moved / Math.max(1, core.length + this.leaves.length);
  }

  /** Ends the layout with every company clear of the others and at rest. */
  finish() {
    this.heat = 0;
    separate(this.core, FINAL_PASSES, { reach: this.reach });
    this.placeLeaves();
    for (const node of this.core) { node.vx = 0; node.vy = 0; }
  }

  private readonly reach = (node: SceneNode) => this.reaches.get(node)!;

  private placeLeaves() {
    for (const { node, hub, slot } of this.leaves) {
      const offset = slotOffset(slot);
      node.x = hub.x + offset.x; node.y = hub.y + offset.y; node.vx = 0; node.vy = 0;
    }
  }

  /** Starts each group as its own disc, largest groups and companies in the middle, so none has to cross another. */
  private seed() {
    const bySize = [...this.groups].sort((a, b) => b.target - a.target);
    const spacing = bySize.length ? bySize[0].target * 2 + GROUP_GAP : 0;
    bySize.forEach((group, i) => {
      const distance = spacing * 0.6 * Math.sqrt(i), angle = i * GOLDEN_ANGLE;
      const members = [...group.members].sort((a, b) => this.reach(b) - this.reach(a));
      members.forEach((node, j) => {
        const r = group.target * Math.sqrt(j / members.length), turn = j * GOLDEN_ANGLE;
        node.x = Math.cos(angle) * distance + Math.cos(turn) * r;
        node.y = Math.sin(angle) * distance + Math.sin(turn) * r;
      });
    });
  }

  private pull({ a, b }: SceneEdge) {
    const dx = b.x - a.x, dy = b.y - a.y, distance = Math.max(1, Math.hypot(dx, dy));
    const room = this.reach(a) ** 2, otherRoom = this.reach(b) ** 2;
    const strength = LINK_PULL * (a.colour === b.colour ? 1 : CROSS_GROUP_LINK);
    const force = 2 * (distance - this.reach(a) - this.reach(b)) * strength / distance;
    // The larger company moves less, as it carries its leaves.
    const share = otherRoom / (room + otherRoom);
    a.vx += dx * force * share; a.vy += dy * force * share;
    b.vx -= dx * force * (1 - share); b.vy -= dy * force * (1 - share);
  }

  private arrangeGroups(dragging: SceneNode | null) {
    for (const group of this.groups) {
      let x = 0, y = 0, weight = 0;
      for (const node of group.members) {
        const mass = this.reach(node) ** 2;
        x += node.x * mass; y += node.y * mass; weight += mass;
      }
      group.x = x / weight; group.y = y / weight;
      const radius = group.members.reduce((most, node) => Math.max(most, Math.hypot(node.x - group.x, node.y - group.y) + this.reach(node)), 0);
      // One company far from its group must not make the whole group claim the room in between.
      group.radius = Math.min(radius, group.target * 1.25);
      for (const node of group.members) { node.vx += (group.x - node.x) * GROUP_PULL; node.vy += (group.y - node.y) * GROUP_PULL; }
    }
    const shift = ({ members }: Group, dx: number, dy: number) => {
      for (const node of members) if (node !== dragging) { node.x += dx; node.y += dy; }
    };
    this.groups.forEach((a, i) => this.groups.slice(i + 1).forEach((b) => {
      const dx = b.x - a.x, dy = b.y - a.y, distance = Math.hypot(dx, dy);
      const wanted = a.radius + b.radius + GROUP_GAP;
      if (distance >= wanted) return;
      const push = (wanted - distance) * GROUP_PUSH * this.heat;
      const ux = distance < 1 ? Math.cos(i) : dx / distance, uy = distance < 1 ? Math.sin(i) : dy / distance;
      shift(a, -ux * push, -uy * push); shift(b, ux * push, uy * push);
    }));
  }
}

/** The only company a counterparty is linked to, when that makes it a leaf. Filers stay free, as they need more room. */
function hubOf(node: SceneNode, scene: Scene): SceneNode | null {
  if (node.kind === "issuer") return null;
  const only = onlyNeighbour(node.id, scene);
  if (!only) return null;
  const hub = scene.byId.get(only)!;
  // Two counterparties linked only to each other need one of them to stay free.
  return hub.kind !== "issuer" && onlyNeighbour(only, scene) && only > node.id ? null : hub;
}

function onlyNeighbour(id: string, scene: Scene): string | null {
  let only: string | null = null;
  for (const edge of scene.adjacency.get(id)!) {
    const other = edge.source === id ? edge.target : edge.source;
    if (other === id || other === only) continue;
    if (only) return null;
    only = other;
  }
  return only;
}

/** Gives each leaf a slot, keeping those it has, and returns the last slot in use. */
function assignSlots(hub: string, members: SceneNode[], freeze: boolean): number {
  const taken = new Set<number>(), kept: SceneNode[] = [], unplaced: SceneNode[] = [];
  for (const node of members) {
    // Another leaf may have taken this one's slot while a filter hid it.
    if (node.slot?.hub === hub && !taken.has(node.slot.index)) { kept.push(node); taken.add(node.slot.index); }
    else unplaced.push(node);
  }
  kept.sort((a, b) => a.slot!.index - b.slot!.index);
  const last = () => Math.max(0, ...taken);
  // A filter can empty most of a flower, which then closes up. Smaller gaps wait for newcomers, so leaves rarely move.
  if (!freeze && last() > members.length * 1.5 + 6) {
    taken.clear();
    kept.forEach((node, index) => { node.slot = { hub, index }; taken.add(index); });
  }
  let next = 0;
  for (const node of unplaced) {
    while (taken.has(next)) next += 1;
    node.slot = { hub, index: next }; taken.add(next);
  }
  return last();
}
