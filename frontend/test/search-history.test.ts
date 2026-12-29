import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { beforeEach, test } from "node:test";
import type { Payload } from "../src/types.ts";

// The viewer's own imports leave out the extension, which Vite adds and Node does not, and only its hooks use React.
const react = "data:text/javascript,export const useCallback = 0, useState = 0, useSyncExternalStore = 0;";
registerHooks({ resolve: (specifier, context, next) => next(specifier === "react" ? react
  : /^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });

let onPop: (event: { state: unknown }) => void = () => {};
/** A synchronous stand-in for the browser's history. */
const browser = {
  states: [null] as unknown[], at: 0,
  get state() { return this.states[this.at]; },
  pushState(state: unknown) { this.states.splice(++this.at, Infinity, state); },
  replaceState(state: unknown) { this.states[this.at] = state; },
  go(by: number) { if (this.at + by in this.states) { this.at += by; onPop({ state: this.state }); } },
  back() { this.go(-1); },
};
Object.assign(globalThis, {
  location: { hash: "", pathname: "/", search: "", href: "/" },
  history: browser,
  window: { addEventListener: (_: string, listener: typeof onPop) => { onPop = listener; }, removeEventListener() {} },
  document: { querySelectorAll: () => [] },
  localStorage: { getItem: () => null, setItem() {} },
  requestAnimationFrame: (run: () => void) => { run(); return 0; },
});
const { Viewer } = await import("../src/viewer.ts");

const nodes = ["maker", "apple"].map((id) => ({ id, label: id.toUpperCase(), kind: "issuer" as const, community: null, colour: null }));
const data = {
  types: ["supplies_to"], community_types: ["supplies_to"], legal_forms: [], companies: nodes.map((node) => ({ ...node, degree: 1, aliases: [] })),
  snapshots: [{ cutoff: "2026-01-01T00:00:00Z", communities_by: "", communities: [], nodes, edges: [] }],
  claims: {}, claim_blocks: [], failures: [], stale_after_days: 1, documents: {},
} satisfies Payload;

let viewer: InstanceType<typeof Viewer>;
let closed: number;
const open = () => viewer.searchOpened(() => { closed += 1; viewer.searchClosed(); });
const selected = () => viewer.ui.selection?.id;

beforeEach(() => {
  browser.states = [null]; browser.at = 0; closed = 0;
  viewer = new Viewer(data);
  viewer.listenHistory();
  viewer.selectCompany("maker");
});

test("back closes the search and keeps the selection, then leaves the step", () => {
  open();
  browser.back();
  assert.deepEqual([closed, selected()], [1, "maker"]);
  browser.back();
  assert.equal(selected(), undefined);
});

test("a company picked from the search is one back from the step before", () => {
  open();
  viewer.selectCompany("apple");
  viewer.searchClosed();
  browser.back();
  assert.deepEqual([closed, selected()], [0, "maker"]);
});

test("a search closed another way costs no extra back and is not pushed twice", () => {
  open();
  viewer.searchClosed();
  open();
  viewer.searchClosed();
  assert.equal(browser.states.length, 3);
  browser.back();
  assert.deepEqual([closed, selected()], [0, undefined]);
});

test("forward after back closed the search keeps the step and its undo", () => {
  open();
  browser.back();
  browser.go(1);
  assert.equal(selected(), "maker");
  assert.equal(viewer.canUndo(), true);
  browser.back();
  assert.equal(selected(), undefined);
});
