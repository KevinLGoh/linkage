import type { SceneNode } from "../types";

export type SpacedNode = Pick<SceneNode, "x" | "y" | "vx" | "vy" | "radius" | "kind">;

// Issuers are drawn as rounded squares, whose corners reach further than their radius.
const CORNER_REACH = 1.3;
const ISSUER_MARGIN = 9;
const COUNTERPARTY_MARGIN = 2.5;
// Pairs this close to their full distance count as apart, so packed groups stop instead of creeping.
const TOLERANCE = 0.05;
const CELL = 16;

/** How far from its centre a node needs to itself. */
export const reachOf = (node: SpacedNode) => node.kind === "issuer"
  ? node.radius * CORNER_REACH + ISSUER_MARGIN : node.radius + COUNTERPARTY_MARGIN;

const cellKey = (column: number, row: number) => column * 0x100000 + row;

/** The least distance between the centres of two nodes that leaves a clear gap between their shapes. */
export const clearance = (a: SpacedNode, b: SpacedNode) => reachOf(a) + reachOf(b);

/**
 * Pushes apart every pair closer than its `clearance`, for up to `passes` rounds, and stops them moving back together.
 * Held nodes stay where they are, so two held nodes can remain close. Returns whether a round found nothing to move.
 */
export function separate<N extends SpacedNode>(nodes: readonly N[], passes: number,
  { held, reach = reachOf }: { held?: (node: N) => boolean; reach?: (node: N) => number } = {}): boolean {
  const reaches = nodes.map(reach);
  const fixed = nodes.map((node) => held?.(node) ?? false);
  for (let pass = 0; pass < passes; pass += 1) {
    const grid = new Map<number, number[]>();
    nodes.forEach((node, i) => {
      const key = cellKey(Math.floor(node.x / CELL), Math.floor(node.y / CELL));
      const members = grid.get(key);
      if (members) members.push(i); else grid.set(key, [i]);
    });
    let moved = false;
    for (let i = 0; i < nodes.length; i += 1) {
      // The larger node of a pair looks for the smaller, so most nodes search only the few cells around them.
      const span = 2 * reaches[i], { x, y } = nodes[i];
      const right = Math.floor((x + span) / CELL), bottom = Math.floor((y + span) / CELL);
      for (let column = Math.floor((x - span) / CELL); column <= right; column += 1) {
        for (let row = Math.floor((y - span) / CELL); row <= bottom; row += 1) {
          const others = grid.get(cellKey(column, row));
          if (others) for (const j of others) {
            if (reaches[j] > reaches[i] || (reaches[j] === reaches[i] && j <= i) || (fixed[i] && fixed[j])) continue;
            const a = nodes[i], b = nodes[j];
            const wanted = reaches[i] + reaches[j];
            let dx = b.x - a.x, dy = b.y - a.y;
            let distance = Math.hypot(dx, dy);
            if (distance >= wanted - TOLERANCE) continue;
            moved = true;
            const push = wanted - distance;
            if (distance < 1e-6) {
              // Nodes on the same spot have no direction to part in, so one is derived from their order.
              const angle = (i + j) * 2.39996;
              dx = Math.cos(angle); dy = Math.sin(angle); distance = 1;
            }
            dx /= distance; dy /= distance;
            // The smaller node gives way, so hubs keep their place among their leaves.
            const share = fixed[i] ? 0 : fixed[j] ? 1 : reaches[j] ** 2 / (reaches[i] ** 2 + reaches[j] ** 2);
            a.x -= dx * push * share; a.y -= dy * push * share;
            b.x += dx * push * (1 - share); b.y += dy * push * (1 - share);
            const closing = (b.vx - a.vx) * dx + (b.vy - a.vy) * dy;
            if (closing < 0) {
              a.vx += dx * closing * share; a.vy += dy * closing * share;
              b.vx -= dx * closing * (1 - share); b.vy -= dy * closing * (1 - share);
            }
          }
        }
      }
    }
    if (!moved) return true;
  }
  return false;
}
