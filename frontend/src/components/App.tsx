import { useEffect, useRef, useState } from "react";
import { keyOf } from "../data";
import type { Payload } from "../types";
import { Viewer } from "../viewer";
import { EmptyState, GraphCanvas, GraphHint, Legend, Toolbar } from "./GraphPane";
import { Inspector } from "./Inspector";
import { Timeline } from "./Timeline";
import { Topbar } from "./Topbar";

const savedInspectorState = () => {
  try { return localStorage.getItem("linkage:inspector-collapsed") === "1"; } catch { return false; }
};

export function App({ data }: { data: Payload }) {
  const [viewer] = useState(() => new Viewer(data));
  const [inspectorCollapsed, setInspectorCollapsed] = useState(savedInspectorState);
  const search = useRef<HTMLInputElement>(null);

  useEffect(() => () => viewer.stopPlay(), [viewer]);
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
      const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName ?? "");
      if (typing) return;
      if (event.key === "/") { event.preventDefault(); search.current?.focus(); }
      else if (event.key === "Escape") viewer.pin(null);
      else if (event.key === "ArrowLeft" || event.key === "ArrowRight") { viewer.stopPlay(); viewer.step(event.key === "ArrowLeft" ? -1 : 1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [viewer]);

  return (
    <main className={inspectorCollapsed ? "app-shell inspector-collapsed" : "app-shell"}>
      <section className="graph-shell" aria-label="Company link network">
        <Topbar viewer={viewer} search={search} />
        <GraphCanvas viewer={viewer} />
        <GraphHint />
        <Toolbar viewer={viewer} />
        <Legend viewer={viewer} />
        <Timeline viewer={viewer} />
        <EmptyState viewer={viewer} />
      </section>
      <Inspector viewer={viewer} collapsed={inspectorCollapsed} onCollapsedChange={setInspectorCollapsed} />
    </main>
  );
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
