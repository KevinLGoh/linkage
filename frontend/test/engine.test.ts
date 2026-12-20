import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import type { Highlight, Item, Snapshot } from "../src/types.ts";

registerHooks({ resolve: (specifier, context, next) =>
  next(/^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });
const { GraphEngine } = await import("../src/engine/engine.ts");
const { buildScene } = await import("../src/engine/scene.ts");

test("solid nodes stay visible and the selected name and ticker form a clickable label", (t) => {
  const snapshot: Snapshot = { cutoff: "2026-01-01T00:00:00Z", communities_by: "", communities: [], nodes: [
    { id: "a", label: "Example Corp", ticker: "EX", kind: "issuer", community: 0, colour: 0 },
    { id: "b", label: "Supplier", kind: "counterparty", community: 0, colour: 0 },
  ], edges: [{ id: 1, source: "b", target: "a", type: "supplies_to", status: "active", evidence_count: 1,
    exposure: null, valid_from: null, valid_to: null, last_confirmed_at: null, claims: [1] }] };
  const { scene } = buildScene(snapshot, { types: new Set(["supplies_to"]), statuses: null, minimumEvidence: 1,
    scope: "all", changedEdges: null, start: null, focus: null, community: null }, new Map(), new Map());
  const highlight: Highlight = { pinned: { kind: "node", data: scene.byId.get("a")! }, hover: null, query: "",
    found: null, labelDensity: "key", community: null };
  const texts: { text: string; x: number; y: number }[] = [];
  const fills: { shape: string; x: number; y: number; colour: string }[] = [];
  let shape: { shape: string; x: number; y: number } | null = null;
  const noop = () => {};
  const ctx = {
    fillStyle: "", strokeStyle: "", globalAlpha: 1, beginPath() { shape = null; },
    roundRect(x: number, y: number, width: number, height: number) { shape = { shape: "square", x: x + width / 2, y: y + height / 2 }; },
    arc(x: number, y: number) { shape = { shape: "circle", x, y }; },
    fill() { if (shape) fills.push({ ...shape, colour: this.fillStyle }); },
    fillText(text: string, x: number, y: number) { texts.push({ text, x, y }); },
    measureText: (text: string) => ({ width: text.length * 6 }),
    setTransform: noop, clearRect: noop, save: noop, restore: noop, translate: noop, scale: noop, stroke: noop,
    moveTo: noop, lineTo: noop, quadraticCurveTo: noop, closePath: noop, setLineDash: noop,
  };
  const bounds = () => ({ width: 600, height: 400, left: 0, top: 0 });
  const listeners = new Map<string, (event: Partial<PointerEvent>) => void>();
  const canvas = { parentElement: { getBoundingClientRect: bounds }, getBoundingClientRect: bounds, getContext: () => ctx,
    classList: { add: noop, remove: noop, toggle: noop }, setPointerCapture: noop,
    addEventListener: (type: string, fn: (event: Partial<PointerEvent>) => void) => listeners.set(type, fn) };
  const frames: FrameRequestCallback[] = [];
  const globals = {
    window: { devicePixelRatio: 1, matchMedia: () => ({ matches: true }) },
    document: { fonts: { ready: Promise.resolve() } },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (callback: FrameRequestCallback) => frames.push(callback), cancelAnimationFrame: noop,
  };
  const restore: (() => void)[] = [];
  let engine: InstanceType<typeof GraphEngine> | undefined;
  t.after(() => {
    engine?.destroy();
    for (const reset of restore) reset();
  });
  for (const [key, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    restore.push(() => { if (previous) Object.defineProperty(globalThis, key, previous); else Reflect.deleteProperty(globalThis, key); });
  }
  let picked: Item | null = null;
  engine = new GraphEngine(canvas as unknown as HTMLCanvasElement, highlight, { hover: noop, pick: (item) => { picked = item; } });
  engine.setScene(scene, 0, true);
  Object.assign(scene.byId.get("a")!, { x: 0, y: 0 });
  Object.assign(scene.byId.get("b")!, { x: 120, y: 40 });
  engine.setCamera({ x: 220, y: 150, scale: 1 }, false);
  frames.shift()!(performance.now());

  assert.deepEqual(texts.map(({ text }) => text), ["Example Corp", "EX", "Supplier"]);
  assert.ok(fills.some((fill) => fill.shape === "square" && fill.x === 0 && fill.y === 0 && fill.colour === "#5b8cff"));
  assert.ok(fills.some((fill) => fill.shape === "circle" && fill.x === 120 && fill.y === 40 && fill.colour === "#5b8cff"));
  const label = texts[0];
  assert.ok(label.x > 0);
  const click = (x: number, y: number) => {
    const position = { clientX: x + 220, clientY: y + 150, pointerId: 1, pointerType: "mouse" };
    listeners.get("pointerdown")!({ ...position, type: "pointerdown" });
    listeners.get("pointerup")!({ ...position, type: "pointerup" });
    return picked;
  };
  assert.equal(click(label.x + 1, label.y)?.data.id, "a");
  assert.equal(click(120, 40)?.data.id, "b");
});
