import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import type { SceneNode, Snapshot } from "../src/types.ts";

registerHooks({ resolve: (specifier, context, next) =>
  next(/^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });
const { buildScene, shownLinks } = await import("../src/engine/scene.ts");

const link = (id: number, source: string, target: string) => ({ id, source, target, type: "supplies_to", status: "active",
  evidence_count: 1, exposure: null, valid_from: null, valid_to: null, last_confirmed_at: null, claims: [id] });
const snapshot = { cutoff: "2026-01-01T00:00:00Z", communities_by: "", communities: [],
  nodes: ["a", "b", "c"].map((id) => ({ id, label: id, kind: "issuer", community: null, colour: null })),
  edges: [link(1, "a", "b"), link(2, "b", "c"), link(3, "c", "a")] } as Snapshot;
const { scene } = buildScene(snapshot, { types: new Set(["supplies_to"]), statuses: null, minimumEvidence: 1, scope: "all",
  changedEdges: null, start: null, focus: null, community: null }, new Map(), new Map<string, SceneNode>());
const ids = (selected: Parameters<typeof shownLinks>[1]) => shownLinks(scene, selected).map(({ id }) => id).sort();

test("a company's spellings are those of the cutoff shown", () => {
  const cache = new Map<string, SceneNode>();
  const at = (spellings?: string[]) => buildScene({ ...snapshot, nodes: snapshot.nodes.map((node) =>
    node.id === "a" ? { ...node, spellings } : node) }, { types: new Set(["supplies_to"]), statuses: null, minimumEvidence: 1,
    scope: "all", changedEdges: null, start: null, focus: null, community: null }, new Map(), cache).scene.byId.get("a")!;
  assert.deepEqual(at(["A Corp"]).spellings, ["A Corp"]);
  assert.equal(at().spellings, undefined);
});

test("links are drawn only for the company or link in question", () => {
  assert.deepEqual(ids(null), []);
  assert.deepEqual(ids({ kind: "node", data: scene.byId.get("a")! }), [1, 3]);
  assert.deepEqual(ids({ kind: "edge", data: scene.edgeById.get(2)! }), [2]);
});
