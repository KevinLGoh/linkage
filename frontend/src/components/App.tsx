import { useEffect, useRef, useState } from "react";
import { CompanyLibrary } from "../company-library";
import type { Payload } from "../types";
import { useViewer, Viewer } from "../viewer";
import { EmptyState, GraphCanvas, GraphHint, Legend, Toolbar } from "./GraphPane";
import { Inspector } from "./Inspector";
import { ListBrowser } from "./ListBrowser";
import { Shortcuts } from "./Shortcuts";
import { Topbar } from "./Topbar";
import { Trail } from "./Trail";

/** Keys typed here belong to the control, not to the page's shortcuts. */
const ownsKeys = (element: Element | null) => Boolean(element && (["INPUT", "SELECT", "TEXTAREA"].includes(element.tagName)
  || (element as HTMLElement).isContentEditable || element.closest('[role="listbox"], dialog[open]')));

export function App({ data }: { data: Payload }) {
  const [viewer] = useState(() => new Viewer(data));
  const [library] = useState(() => new CompanyLibrary());
  const search = useRef<HTMLInputElement>(null);
  const [listsOpen, setListsOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const closeLists = () => { setListsOpen(false); document.getElementById("lists-button")?.focus(); };

  useEffect(() => () => viewer.stopPlay(), [viewer]);
  useEffect(() => viewer.listenHistory(), [viewer]);
  useEffect(() => {
    const closePopover = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || document.querySelector("dialog[open]")) return;
      const openPopover = "details[data-dismiss-on-escape][open]";
      const panel = document.activeElement?.closest<HTMLDetailsElement>(openPopover)
        ?? Array.from(document.querySelectorAll<HTMLDetailsElement>(openPopover)).at(-1);
      if (!panel) return;
      event.preventDefault();
      event.stopPropagation();
      panel.open = false;
      panel.querySelector<HTMLElement>(":scope > summary")?.focus();
    };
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
    // Dismiss popovers before Escape can reach the canvas or the page shortcuts.
    document.addEventListener("keydown", closePopover, true);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", closePopover, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [viewer]);

  return (
    <main className="app-shell">
      <section className={listsOpen ? "graph-shell lists-open" : "graph-shell"} aria-label="Company link network">
        <Topbar viewer={viewer} search={search} listsOpen={listsOpen} onLists={() => (listsOpen ? closeLists() : setListsOpen(true))} />
        <GraphCanvas viewer={viewer} />
        <HintWhileIdle viewer={viewer} />
        <Trail viewer={viewer} />
        {listsOpen && <ListBrowser viewer={viewer} library={library} onClose={closeLists} />}
        <Toolbar viewer={viewer} onShortcuts={() => setShortcutsOpen(true)} />
        <Legend viewer={viewer} />
        <EmptyState viewer={viewer} />
      </section>
      <Inspector viewer={viewer} library={library} />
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
