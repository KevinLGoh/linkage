import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import type { Scene, SceneEdge, SceneNode } from "../src/types.ts";

registerHooks({ resolve: (specifier, context, next) =>
  next(/^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });
const { Layout, slotOffset } = await import("../src/engine/layout.ts");

const company = (id: string, kind: SceneNode["kind"], colour: number): SceneNode =>
  ({ id, label: id, kind, community: colour, colour, x: 0, y: 0, vx: 0, vy: 0, degree: 1, radius: kind === "issuer" ? 15 : 4.7 });

function sceneOf(nodes: SceneNode[], links: [string, string][]): Scene {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const shown = links.filter(([source, target]) => byId.has(source) && byId.has(target));
  const edges = shown.map(([source, target], id) => ({ id, source, target, a: byId.get(source)!, b: byId.get(target)!, bend: 0 }) as SceneEdge);
  const adjacency = new Map(nodes.map(({ id }) => [id, edges.filter((edge) => edge.source === id || edge.target === id)]));
  return { nodes, edges, byId, edgeById: new Map(edges.map((edge) => [edge.id, edge])), adjacency };
}

/** Two groups of two hubs. Each hub has 60 leaves and shares a customer with the other hub of its group. */
function market() {
  const nodes: SceneNode[] = [], links: [string, string][] = [["hub0", "hub2"]];
  for (let hub = 0; hub < 4; hub += 1) {
    const colour = hub >> 1;
    nodes.push(company(`hub${hub}`, "issuer", colour));
    for (let i = 0; i < 60; i += 1) { nodes.push(company(`leaf${hub}-${i}`, "counterparty", colour)); links.push([`hub${hub}`, `leaf${hub}-${i}`]); }
    links.push([`hub${hub}`, `shared${colour}`]);
  }
  nodes.push(company("shared0", "counterparty", 0), company("shared1", "counterparty", 1));
  return { nodes, links };
}

function run(layout: InstanceType<typeof Layout>) {
  layout.warm();
  let steps = 0;
  while (steps < 720 && (layout.step(null) >= 0.025 || steps < 60)) steps += 1;
  layout.finish();
  return steps;
}

const at = (nodes: SceneNode[]) => new Map(nodes.map(({ id, x, y }) => [id, [x, y]]));
const overlapping = (nodes: SceneNode[]) => nodes.flatMap((a, i) => nodes.slice(i + 1)
  .filter((b) => Math.hypot(a.x - b.x, a.y - b.y) < a.radius + b.radius)).length;

test("leaves are evenly spaced at any count", () => {
  const points = Array.from({ length: 300 }, (_, slot) => slotOffset(slot));
  const nearest = points.map((a) => Math.min(...points.filter((b) => b !== a).map((b) => Math.hypot(a.x - b.x, a.y - b.y))));
  assert.ok(Math.min(...nearest) > 12, `closest leaves are ${Math.min(...nearest)} apart`);
  assert.ok(Math.max(...nearest) < 25, `loneliest leaf is ${Math.max(...nearest)} from the next`);
});

test("a layout settles with no overlaps, leaves by their hub and groups apart", () => {
  const { nodes, links } = market(), scene = sceneOf(nodes, links), layout = new Layout();
  layout.setScene(scene, { fresh: true });
  assert.ok(run(layout) < 720);
  assert.equal(overlapping(nodes), 0);
  for (const node of nodes.filter(({ id }) => id.startsWith("leaf"))) {
    const hub = scene.byId.get(`hub${node.id[4]}`)!;
    assert.ok(Math.hypot(node.x - hub.x, node.y - hub.y) < 90);
  }
  const gap = Math.min(...nodes.filter((a) => a.colour === 0).flatMap((a) => nodes.filter((b) => b.colour === 1)
    .map((b) => Math.hypot(a.x - b.x, a.y - b.y))));
  assert.ok(gap > 30, `groups are ${gap} apart`);
});

test("playback moves nothing already placed", () => {
  const { nodes, links } = market(), layout = new Layout();
  layout.setScene(sceneOf(nodes, links), { fresh: true });
  run(layout);
  const before = at(nodes);
  // Without hub1 the shared company has one link left, and must not jump to a slot around hub0.
  layout.setScene(sceneOf(nodes.filter(({ id }) => !id.includes("1-") && id !== "hub1" && !/leaf0-[0-4]/.test(id)), links), { freeze: true });
  assert.deepEqual(at(nodes), before);
  layout.setScene(sceneOf(nodes, links), { freeze: true });
  assert.deepEqual(at(nodes), before);
});

test("a few leaves coming and going leave the others in their slots, and a mostly emptied flower closes up", () => {
  const { nodes, links } = market(), layout = new Layout();
  layout.setScene(sceneOf(nodes, links), { fresh: true });
  const slots = () => new Map(nodes.map(({ id, slot }) => [id, slot?.index]));
  const before = slots();
  layout.setScene(sceneOf(nodes.filter(({ id }) => !/leaf0-[1-9]$/.test(id)), links));
  assert.deepEqual(slots(), before);
  const few = nodes.filter(({ id }) => !id.startsWith("leaf0") || /leaf0-5\d/.test(id));
  layout.setScene(sceneOf(few, links));
  assert.deepEqual(few.filter(({ id }) => id.startsWith("leaf0")).map(({ slot }) => slot!.index).sort((a, b) => a - b), [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
});

test("a company whose slot was taken while a filter hid it gets another", () => {
  const { nodes, links } = market(), layout = new Layout();
  const without = (hidden: RegExp) => sceneOf(nodes.filter(({ id }) => !hidden.test(id)), links);
  layout.setScene(without(/^leaf0-5\d$/), { fresh: true });
  layout.setScene(without(/^leaf0-[0-9]$/));
  layout.setScene(sceneOf(nodes, links));
  run(layout);
  const slots = nodes.filter(({ id }) => id.startsWith("leaf0")).map(({ slot }) => slot!.index);
  assert.equal(new Set(slots).size, 60);
  assert.equal(overlapping(nodes), 0);
});
