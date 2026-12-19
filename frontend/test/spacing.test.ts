import assert from "node:assert/strict";
import { test } from "node:test";
import { clearance, separate, type SpacedNode } from "../src/engine/spacing.ts";

const node = (x: number, y: number, kind: SpacedNode["kind"] = "counterparty", radius = 4.7): SpacedNode =>
  ({ x, y, vx: 0, vy: 0, kind, radius });

function tooClose(nodes: SpacedNode[]) {
  return nodes.flatMap((a, i) => nodes.slice(i + 1).filter((b) => Math.hypot(a.x - b.x, a.y - b.y) < clearance(a, b) - 0.1)).length;
}

test("a hub crowded by its leaves ends with a clear gap around every company", () => {
  const leaves = Array.from({ length: 100 }, (_, i) => node(Math.cos(i) * 30, Math.sin(i) * 30));
  const nodes = [node(0, 0, "issuer", 15), node(3, 0, "issuer", 15), ...leaves];
  assert.ok(tooClose(nodes) > 0);
  assert.equal(separate(nodes, 400), true);
  assert.equal(tooClose(nodes), 0);
});

test("companies on the same spot part the same way each time", () => {
  const run = () => { const nodes = Array.from({ length: 12 }, () => node(5, 5)); separate(nodes, 400); return nodes; };
  assert.equal(tooClose(run()), 0);
  assert.deepEqual(run(), run());
});

test("a held company stays put and its neighbour gives way", () => {
  const held = node(0, 0), other = node(1, 0);
  separate([held, other], 10, { held: (item) => item === held });
  assert.deepEqual([held.x, held.y], [0, 0]);
  assert.equal(tooClose([held, other]), 0);
});

test("companies already apart do not move", () => {
  const nodes = [node(0, 0), node(100, 0, "issuer")];
  assert.equal(separate(nodes, 1), true);
  assert.deepEqual(nodes.map(({ x, y }) => [x, y]), [[0, 0], [100, 0]]);
});
