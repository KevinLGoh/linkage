import { useEffect, useRef, useState } from "react";
import { keyOf } from "../data";
import type { Payload } from "../types";
import { useViewer, Viewer } from "../viewer";
import { EmptyState, GraphCanvas, GraphHint, Legend, Toolbar } from "./GraphPane";
import { Inspector } from "./Inspector";
import { ListBrowser } from "./ListBrowser";
import { Shortcuts } from "./Shortcuts";
import { Timeline } from "./Timeline";
import { Topbar } from "./Topbar";
import { Trail } from "./Trail";

/** Keys typed here belong to the control, not to the page's shortcuts. */
const ownsKeys = (element: Element | null) => Boolean(element && (["INPUT", "SELECT", "TEXTAREA"].includes(element.tagName)
  || (element as HTMLElement).isContentEditable || element.closest('[role="listbox"], dialog[open]')));

const savedInspectorState = () => {
  try { return localStorage.getItem("linkage:inspector-collapsed") === "1"; } catch { return false; }
};

export function App({ data }: { data: Payload }) {
  const [viewer] = useState(() => new Viewer(data));
  const [inspectorCollapsed, setInspectorCollapsed] = useState(savedInspectorState);
  const search = useRef<HTMLInputElement>(null);
  const [listsOpen, setListsOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const closeLists = () => { setListsOpen(false); document.getElementById("lists-button")?.focus(); };

  useEffect(() => () => viewer.stopPlay(), [viewer]);
  useEffect(() => viewer.listenHistory(), [viewer]);
  // A newly pinned item opens a collapsed sidebar, since pinning asks to read it. Only a change of pin does, so collapsing
  // the sidebar again while the item stays pinned is respected. Subscribed here rather than through `useViewer`, which
  // would re-render the whole page on every hover.
  useEffect(() => {
    let shown = keyOf(viewer.ui.pinned);
    return viewer.subscribe(() => {
      const pinned = keyOf(viewer.ui.pinned);
      if (pinned && pinned !== shown) setInspectorCollapsed(false);
      shown = pinned;
    });
  }, [viewer]);
  useEffect(() => {
    try { localStorage.setItem("linkage:inspector-collapsed", inspectorCollapsed ? "1" : "0"); } catch { /* File URLs may deny storage. */ }
  }, [inspectorCollapsed]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const command = event.metaKey || event.ctrlKey;
      if (command && !event.altKey && event.key.toLowerCase() === "k") { event.preventDefault(); search.current?.focus(); return; }
      if (ownsKeys(document.activeElement) || document.querySelector("dialog[open]")) return;
      if (event.altKey && !command && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
        // At either end of the trail the browser's own Back and Forward take over.
        const back = event.key === "ArrowLeft";
        if (back ? viewer.canGoBack() : viewer.canGoForward()) { event.preventDefault(); if (back) viewer.back(); else viewer.forward(); }
        return;
      }
      if (command || event.altKey) return;
      const actions: Record<string, () => void> = {
        "/": () => search.current?.focus(),
        "?": () => setShortcutsOpen(true),
        Escape: () => viewer.select(null),
        ArrowLeft: () => { viewer.stopPlay(); viewer.step(-1); },
        ArrowRight: () => { viewer.stopPlay(); viewer.step(1); },
        ",": () => { viewer.stopPlay(); viewer.step(-1); },
        ".": () => { viewer.stopPlay(); viewer.step(1); },
        "[": () => viewer.stepRelationship(-1),
        "]": () => viewer.stepRelationship(1),
        e: () => viewer.toggleFocus(),
        x: () => viewer.expand(),
        l: () => setListsOpen((open) => !open),
        p: () => viewer.togglePlay(),
        "+": () => viewer.zoomBy(1.25), "=": () => viewer.zoomBy(1.25),
        "-": () => viewer.zoomBy(0.8), "0": () => viewer.fit(),
      };
      const action = actions[event.key.length === 1 ? event.key.toLowerCase() : event.key] ?? actions[event.key];
      if (!action) return;
      event.preventDefault();
      action();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [viewer]);

  return (
    <main className={inspectorCollapsed ? "app-shell inspector-collapsed" : "app-shell"}>
      <section className={listsOpen ? "graph-shell lists-open" : "graph-shell"} aria-label="Company link network">
        <Topbar viewer={viewer} search={search} listsOpen={listsOpen} onLists={() => (listsOpen ? closeLists() : setListsOpen(true))} />
        <GraphCanvas viewer={viewer} />
        <HintWhileIdle viewer={viewer} />
        <Trail viewer={viewer} />
        {listsOpen && <ListBrowser viewer={viewer} onClose={closeLists} />}
        <Toolbar viewer={viewer} onShortcuts={() => setShortcutsOpen(true)} />
        <Legend viewer={viewer} />
        <Timeline viewer={viewer} />
        <EmptyState viewer={viewer} />
      </section>
      <Inspector viewer={viewer} collapsed={inspectorCollapsed} onCollapsedChange={setInspectorCollapsed} />
      <Announcer viewer={viewer} />
      <Shortcuts open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </main>
  );
}

/** The first-load hint, which gives way once something is selected or explored. */
function HintWhileIdle({ viewer }: { viewer: Viewer }) {
  const { ui } = useViewer(viewer);
  return ui.selection || ui.focus ? null : <GraphHint />;
}

/** Tells screen readers about selection and exploration changes, never about hovers. */
function Announcer({ viewer }: { viewer: Viewer }) {
  const { ui } = useViewer(viewer);
  return <div className="visually-hidden" role="status">{ui.announcement}</div>;
}

/** Shown in place of the viewer when the page was opened before `page()` in view.py filled in its data. */
export function Unbuilt() {
  return (
    <main className="app-shell">
      <section className="graph-shell" aria-label="Company link network">
        <div className="empty-state"><h2>No data in this page.</h2>
          <p>This is the viewer's template. Build a page with <code>python -m linkgraph.store.view</code>, which fills in the graph.</p></div>
      </section>
    </main>
  );
}
