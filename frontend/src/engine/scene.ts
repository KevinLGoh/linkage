import { hash } from "../data";
import type { Item, RangedEdge, Scene, SceneEdge, SceneNode, Snapshot } from "../types";

export interface SceneFilter {
  types: ReadonlySet<string>; statuses: Set<string> | null;
  minimumEvidence: number; scope: "all" | "within" | "between";
  changedEdges: Set<number> | null;
  /** The view's range start in milliseconds, or null for a single cutoff. */
  start: number | null;
  /** The company being explored and how many links away from it the view reaches. */
  focus: { id: string; hops: number } | null;
  community: number | null;
}

export const EMPTY_SCENE: Scene = { nodes: [], edges: [], byId: new Map(), edgeById: new Map(), adjacency: new Map() };

/** The edges a snapshot shows under a filter, each with the claims in the view's range. */
export function visibleEdges(snap: Snapshot, filter: SceneFilter, claimTime: Map<number, number>): RangedEdge[] {
  const meta = new Map(snap.nodes.map((node) => [node.id, node]));
  const { start } = filter;
  const rows: RangedEdge[] = snap.edges.filter((edge) => filter.types.has(edge.type) && (!filter.statuses || filter.statuses.has(edge.status)))
    .filter((edge) => !filter.changedEdges || filter.changedEdges.has(edge.id))
    .filter((edge) => {
      if (filter.scope === "all") return true;
      const source = meta.get(edge.source)?.colour, target = meta.get(edge.target)?.colour;
      return filter.scope === "within" ? source !== null && source !== undefined && source === target
        : source !== null && source !== undefined && target !== null && target !== undefined && source !== target;
    })
    .map((edge) => ({ ...edge, range: start === null ? edge.claims : edge.claims.filter((id) => (claimTime.get(id) ?? NaN) >= start) }))
    // A range counts only the statements it shows, so a link confirmed often outside it does not pass.
    .filter((edge) => (start === null ? edge.evidence_count : edge.range.length) >= Math.max(filter.minimumEvidence, start === null ? 0 : 1))
    .filter((edge) => filter.community === null
      || (meta.get(edge.source)?.colour === filter.community && meta.get(edge.target)?.colour === filter.community));
  return filter.focus ? withinHops(rows, filter.focus) : rows;
}

/**
 * The nodes and edges a snapshot shows under a filter. Nodes are kept in `cache` across scenes, so a company keeps its
 * place as the view moves; `placed` counts the newcomers laid out afresh, which decides how long the layout runs.
 */
export function buildScene(snap: Snapshot, filter: SceneFilter, claimTime: Map<number, number>,
  cache: Map<string, SceneNode>): { scene: Scene; placed: number } {
  const meta = new Map(snap.nodes.map((node) => [node.id, node]));
  const rows = visibleEdges(snap, filter, claimTime);
  const ids = new Set(rows.flatMap((edge) => [edge.source, edge.target]));
  const adjacency = new Map<string, RangedEdge[]>([...ids].map((id) => [id, []]));
  for (const edge of rows) { adjacency.get(edge.source)!.push(edge); adjacency.get(edge.target)!.push(edge); }
  const placed: SceneNode[] = [];
  const nodes = [...ids].sort().map((id) => {
    let node = cache.get(id);
    if (!node) {
      node = { id, vx: 0, vy: 0 } as SceneNode;
      cache.set(id, node);
      // A newcomer starts beside a neighbour already on the canvas, so the layout grows rather than reshuffles.
      const anchor = adjacency.get(id)!.map((e) => cache.get(e.source === id ? e.target : e.source)).find((n) => n && n.x !== undefined);
      const jitter = (hash(id) % 1000) / 1000 * Math.PI * 2;
      if (anchor) { node.x = anchor.x + Math.cos(jitter) * 30; node.y = anchor.y + Math.sin(jitter) * 30; }
      else placed.push(node);
    }
    Object.assign(node, { ticker: undefined, aliases: undefined, cik: undefined, spellings: undefined, more_spellings: undefined }, meta.get(id));
    node.degree = adjacency.get(id)!.length;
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
  const pairs = new Map<string, SceneEdge[]>();
  const edges = rows.map((row) => {
    const edge: SceneEdge = { ...row, a: byId.get(row.source)!, b: byId.get(row.target)!, bend: 0 };
    const pair = [row.source, row.target].sort().join("|");
    if (!pairs.has(pair)) pairs.set(pair, []);
    pairs.get(pair)!.push(edge);
    return edge;
  });
  // Several relationships between one pair are drawn as separate arcs so each can be hovered and read.
  for (const group of pairs.values()) group.forEach((edge, i) => {
    const side = edge.source < edge.target ? 1 : -1;
    edge.bend = group.length === 1 ? 0 : (i - (group.length - 1) / 2) * 16 * side;
  });
  return { scene: { nodes, edges, byId, edgeById: new Map(edges.map((edge) => [edge.id, edge])), adjacency }, placed: placed.length };
}

/** The links drawn for a selected or hovered item: all of a company's links, or one link alone. With no item there are none. */
export function shownLinks(scene: Scene, item: Item | null): SceneEdge[] {
  if (!item) return [];
  const rows = item.kind === "edge" ? [item.data] : scene.adjacency.get(item.data.id) || [];
  return rows.flatMap((row) => scene.edgeById.get(row.id) ?? []);
}

/**
 * The links to preview for a hovered item. While another company is selected these are only what the two share:
 * the links between them, and the hovered company's links to companies the selected one also links to.
 */
export function previewLinks(scene: Scene, hovered: Item | null, pinned: Item | null): SceneEdge[] {
  const links = shownLinks(scene, hovered);
  if (hovered?.kind !== "node" || pinned?.kind !== "node" || hovered.data.id === pinned.data.id) return links;
  const reach = new Set([pinned.data.id, ...shownLinks(scene, pinned).flatMap(({ source, target }) => [source, target])]);
  return links.filter(({ source, target }) => reach.has(source === hovered.data.id ? target : source));
}

/** The links among companies at most `hops` links from `focus.id`, leaving out those between two at the outer edge. */
function withinHops(rows: RangedEdge[], focus: { id: string; hops: number }) {
  const neighbours = new Map<string, string[]>();
  for (const edge of rows) {
    if (!neighbours.has(edge.source)) neighbours.set(edge.source, []);
    if (!neighbours.has(edge.target)) neighbours.set(edge.target, []);
    neighbours.get(edge.source)!.push(edge.target); neighbours.get(edge.target)!.push(edge.source);
  }
  const distance = new Map([[focus.id, 0]]);
  let frontier = [focus.id];
  for (let hop = 1; hop <= focus.hops && frontier.length; hop += 1) {
    const next: string[] = [];
    for (const id of frontier) for (const other of neighbours.get(id) || []) {
      if (!distance.has(other)) { distance.set(other, hop); next.push(other); }
    }
    frontier = next;
  }
  return rows.filter((edge) => distance.has(edge.source) && distance.has(edge.target)
    && Math.min(distance.get(edge.source)!, distance.get(edge.target)!) < focus.hops);
}
