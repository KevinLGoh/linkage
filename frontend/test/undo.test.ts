import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import type { Payload } from "../src/types.ts";

// The viewer's own imports leave out the extension, which Vite adds and Node does not, and only its hooks use React.
const react = "data:text/javascript,export const useCallback = 0, useState = 0, useSyncExternalStore = 0;";
registerHooks({ resolve: (specifier, context, next) => next(specifier === "react" ? react
  : /^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });
Object.assign(globalThis, {
  window: { matchMedia: () => ({ matches: false }) },
  location: { hash: "", pathname: "/", search: "", href: "/" },
  history: { state: null, pushState() {}, replaceState() {} },
  document: { querySelectorAll: () => [] },
  localStorage: { getItem: () => null, setItem() {} },
  requestAnimationFrame: (run: () => void) => { run(); return 0; },
});
const { Viewer } = await import("../src/viewer.ts");

const nodes = ["maker", "apple"].map((id) => ({ id, label: id.toUpperCase(), kind: "issuer" as const, community: null, colour: null }));
const data = {
  types: ["supplies_to"], community_types: ["supplies_to"], legal_forms: [], companies: nodes.map((node) => ({ ...node, degree: 1, aliases: [] })),
  snapshots: [{ cutoff: "2026-01-01T00:00:00Z", communities_by: "", communities: [], nodes, edges: [{ id: 1, source: "maker", target: "apple",
    type: "supplies_to", status: "active", evidence_count: 1, exposure: null, valid_from: null, valid_to: null, last_confirmed_at: null, claims: [1] }] }],
  claims: { 1: { document_id: "k", kind: "", quote: "" } }, claim_blocks: [{ k: [1] }], failures: [], stale_after_days: 1,
  documents: { k: { published_at: "2025-02-01", available_at: "2025-02-01" } },
} satisfies Payload;

test("undo returns to the previous company with its tab and dropdowns", () => {
  const viewer = new Viewer(data);
  viewer.selectCompany("maker");
  viewer.setPanels({ "inspector.tab": "Exposure" });
  viewer.setPanels({ "lists.open": true });
  viewer.setPanels({ "lists.sort": "name" });
  const before = viewer.panels;
  viewer.selectCompany("apple");
  assert.deepEqual(viewer.panels, { "lists.open": true, "lists.sort": "name" }, "a new company opens on its own default tab");
  viewer.undo();
  assert.equal(viewer.ui.selection?.id, "maker");
  assert.deepEqual(viewer.panels, before);
});

test("each tab or dropdown change is one step, and typing or an unchanged choice is none", () => {
  const viewer = new Viewer(data);
  viewer.setPanels({ "lists.text": "a" }, false);
  viewer.setPanels({ "lists.text": "a" });
  assert.equal(viewer.canUndo(), false);
  viewer.setPanels({ "lists.sort": "name" });
  viewer.setPanels({ "lists.kind": "issuer" });
  viewer.undo();
  assert.deepEqual(viewer.panels, { "lists.text": "a", "lists.sort": "name" });
  viewer.undo();
  assert.deepEqual(viewer.panels, { "lists.text": "a" });
  assert.equal(viewer.canUndo(), false);
});

test("lists closed and undone come back as they were", () => {
  const viewer = new Viewer(data);
  viewer.setPanels({ "lists.open": true, "lists.tab": "relationships" });
  viewer.closeLists();
  assert.deepEqual(viewer.panels, {});
  viewer.undo();
  assert.deepEqual(viewer.panels, { "lists.open": true, "lists.tab": "relationships" });
});

test("the page opens on its start company, unless the address names a view", () => {
  const opened = new Viewer({ ...data, start: "maker" });
  assert.deepEqual([opened.ui.focus, opened.ui.selection], [{ id: "maker", hops: 1 }, { kind: "node", id: "maker" }]);
  location.hash = "#company=apple";
  const linked = new Viewer({ ...data, start: "maker" });
  location.hash = "";
  assert.deepEqual([linked.ui.focus, linked.ui.selection?.id], [null, "apple"]);
  assert.equal(new Viewer({ ...data, start: "gone" }).ui.focus, null);
});

test("showing all links drops the opening status and type filters in one step", () => {
  const viewer = new Viewer({ ...data, types: ["supplies_to", "competes_with"] });
  viewer.showAllLinks();
  assert.equal(viewer.ui.statuses, null);
  assert.deepEqual([...viewer.ui.types], ["supplies_to", "competes_with"]);
  viewer.undo();
  assert.deepEqual([...viewer.ui.statuses!], ["active", "stale"]);
});
