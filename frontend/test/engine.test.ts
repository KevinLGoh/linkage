import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test, type TestContext } from "node:test";
import type { Highlight, Item, Snapshot } from "../src/types.ts";

registerHooks({ resolve: (specifier, context, next) =>
  next(/^\.{1,2}\//.test(specifier) && !specifier.endsWith(".ts") ? `${specifier}.ts` : specifier, context) });
const { GraphEngine } = await import("../src/engine/engine.ts");
const { buildScene } = await import("../src/engine/scene.ts");

/** An engine on a stub canvas that records what it draws, with company "a" selected when `pinned`. */
function setup(t: TestContext, pinned: boolean) {
  const snapshot: Snapshot = { cutoff: "2026-01-01T00:00:00Z", communities_by: "", communities: [], nodes: [
    { id: "a", label: "Example Corp", ticker: "EX", kind: "issuer", community: 0, colour: 0 },
    { id: "b", label: "Supplier", kind: "counterparty", community: 0, colour: 0 },
  ], edges: [{ id: 1, source: "b", target: "a", type: "supplies_to", status: "active", evidence_count: 1,
    exposure: null, valid_from: null, valid_to: null, last_confirmed_at: null, claims: [1] }] };
  const { scene } = buildScene(snapshot, { types: new Set(["supplies_to"]), statuses: null, minimumEvidence: 1,
    scope: "all", changedEdges: null, start: null, focus: null, community: null }, new Map(), new Map());
  const highlight: Highlight = { pinned: pinned ? { kind: "node", data: scene.byId.get("a")! } : null, hover: null, query: "",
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
    font: "", measureText(text: string) { return { width: text.length * 0.55 * Number(/([\d.]+)px/.exec(this.font)![1]) }; },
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
  t.after(() => {
    engine.destroy();
    for (const reset of restore) reset();
  });
  for (const [key, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    restore.push(() => { if (previous) Object.defineProperty(globalThis, key, previous); else Reflect.deleteProperty(globalThis, key); });
  }
  let picked: Item | null = null;
  const engine = new GraphEngine(canvas as unknown as HTMLCanvasElement, highlight, { hover: noop, pick: (item) => { picked = item; } });
  engine.setScene(scene, 0, true);
  const draw = () => { texts.length = 0; fills.length = 0; frames.shift()!(performance.now()); };
  const send = (type: string, x: number, y: number) =>
    listeners.get(type)!({ clientX: x, clientY: y, pointerId: 1, pointerType: "mouse", type });
  const click = (x: number, y: number) => {
    picked = null;
    send("pointerdown", x, y);
    send("pointerup", x, y);
    return picked as Item | null;
  };
  return { engine, scene, texts, fills, draw, send, click };
}

test("solid nodes stay visible and the selected name and ticker form a clickable label", (t) => {
  const { engine, scene, texts, fills, draw, click } = setup(t, true);
  Object.assign(scene.byId.get("a")!, { x: 0, y: 0 });
  Object.assign(scene.byId.get("b")!, { x: 120, y: 40 });
  engine.setCamera({ x: 220, y: 150, scale: 1 }, false);
  draw();

  assert.deepEqual(texts.map(({ text }) => text), ["Example Corp", "EX", "Supplier"]);
  assert.ok(fills.some((fill) => fill.shape === "square" && fill.x === 0 && fill.y === 0 && fill.colour === "#5b8cff"));
  assert.ok(fills.some((fill) => fill.shape === "circle" && fill.x === 120 && fill.y === 40 && fill.colour === "#5b8cff"));
  const label = texts[0];
  assert.ok(label.x > 0);
  assert.equal(click(label.x + 221, label.y + 150)?.data.id, "a");
  assert.equal(click(340, 190)?.data.id, "b");
});

test("a label stays under the pointer when hovering enlarges it", (t) => {
  const { engine, scene, texts, draw, send, click } = setup(t, false);
  const a = scene.byId.get("a")!;
  // The last screen position leaves room for the small label on its right, but not for the enlarged one.
  for (const screenX of [100, 300, 490]) for (let i = 0; i < 150; i++) {
    const scale = 0.8 + i * 0.0071;
    Object.assign(a, { x: i * 0.37 - 20, y: 31 - i * 0.53 });
    Object.assign(scene.byId.get("b")!, { x: a.x - 900, y: a.y - 900 });
    const camera = { x: screenX - a.x * scale, y: 200 - a.y * scale, scale };
    for (const along of [-3, 36, 73]) {
      engine.setCamera(camera, false);
      send("pointermove", 5, 395);
      draw();
      const label = texts.find(({ text }) => text === "Example Corp")!;
      const x = label.x * scale + camera.x + along, y = label.y * scale + camera.y;
      send("pointermove", x, y);
      draw();
      send("pointermove", x, y);
      assert.equal(click(x, y)?.data.id, "a", `at scale ${scale}, screen x ${screenX}, ${along}px along the name`);
    }
  }
});

test("a label does not cover the square of another named company", (t) => {
  const { engine, scene, texts, draw } = setup(t, false);
  Object.assign(scene.byId.get("a")!, { x: 0, y: 0 });
  // Close enough for a label on the right of "a" to hide it.
  Object.assign(scene.byId.get("b")!, { x: 60, y: 0, kind: "issuer" });
  engine.setCamera({ x: 220, y: 150, scale: 1 }, false);
  draw();

  assert.deepEqual(texts.map(({ text }) => text).sort(), ["Example Corp", "Supplier"]);
  const label = texts.find(({ text }) => text === "Example Corp")!;
  assert.ok(label.x + 72 < 50 || Math.abs(label.y) > 18, `label drawn at ${label.x}, ${label.y}`);
});

test("a hovered company is named even when the selected one's label is in the way", (t) => {
  const { engine, scene, texts, draw, send } = setup(t, true);
  Object.assign(scene.byId.get("a")!, { x: 0, y: 0 });
  // Squeezed into the view's corner, beside the selected company's label.
  Object.assign(scene.byId.get("b")!, { x: -14, y: 24 });
  engine.setCamera({ x: 24, y: 370, scale: 1 }, false);
  draw();
  assert.ok(!texts.some(({ text }) => text === "Supplier"));
  send("pointermove", 10, 394);
  draw();
  assert.ok(texts.some(({ text }) => text === "Supplier"));
});
