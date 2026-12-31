import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { CompanyLibrary } from "../company-library";
import type { Payload } from "../types";
import { COMPACT_LAYOUT, useViewer, Viewer, type Layout } from "../viewer";
import { CompanyFocus } from "./CompanyFocus";
import { CompanyPicker } from "./CompanyPicker";
import { DisplayControls, EmptyState, GraphCanvas, Introduction, Legend, ZoomControls } from "./GraphPane";
import { Inspector } from "./Inspector";
import { ListBrowser } from "./ListBrowser";
import { Shortcuts } from "./Shortcuts";
import { Topbar } from "./Topbar";

/** Keys typed here belong to the control, not to the page's shortcuts. */
const ownsKeys = (element: Element | null) => Boolean(element && (["INPUT", "SELECT", "TEXTAREA"].includes(element.tagName)
  || (element as HTMLElement).isContentEditable || element.closest('[role="listbox"], dialog[open]')));

export function App({ data }: { data: Payload }) {
  const [viewer] = useState(() => new Viewer(data));
  const [library] = useState(() => new CompanyLibrary());
  const app = useRef<HTMLElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const canvas = useSyncExternalStore(viewer.subscribe, () => !viewer.showsCompanyFocus);
  const listsOpen = useSyncExternalStore(viewer.subscribe, () => viewer.panels["lists.open"] === true);
  const openLists = () => {
    viewer.setPanels({ "lists.open": true });
    // Not on mount, since undo can also open the lists and must not move focus into the field.
    // On a phone the field would bring up the keyboard over the list.
    const target = window.matchMedia(COMPACT_LAYOUT).matches ? "lists-rows" : "lists-filter";
    requestAnimationFrame(() => document.getElementById(target)?.focus());
  };
  const closeLists = () => { viewer.closeLists(); document.getElementById("lists-button")?.focus(); };
  const changeLayout = (layout: Layout) => { if (!viewer.setLayout(layout)) setPickerOpen(true); };

  useLayoutEffect(() => {
    const element = app.current;
    const header = element?.querySelector(".topbar");
    const dock = element?.querySelector(".information-dock");
    if (!element || !header || !dock) return;
    const measure = () => {
      element.style.setProperty("--viewer-header-height", `${header.getBoundingClientRect().height}px`);
      element.style.setProperty("--viewer-dock-height", `${dock.getBoundingClientRect().height}px`);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(header);
    observer.observe(dock);
    return () => observer.disconnect();
  }, []);

  useEffect(() => () => viewer.stopPlay(), [viewer]);
  useEffect(() => viewer.listenHistory(), [viewer]);
  useEffect(() => { if (listsOpen) viewer.listsOpened(); }, [viewer, listsOpen]);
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
      if (document.querySelector("dialog[open]")) return;
      const active = document.activeElement;
      if (command && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "z") {
        const editing = active?.matches('input:not([type="range"], [type="checkbox"]), textarea') || (active as HTMLElement | null)?.isContentEditable;
        if (!editing && viewer.canUndo()) { event.preventDefault(); viewer.undo(); }
        return;
      }
      if (ownsKeys(active)) return;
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
        e: () => changeLayout(viewer.ui.focus ? "network" : "focus"),
        x: () => viewer.expand(),
        l: () => { if (viewer.panels["lists.open"]) viewer.closeLists(); else openLists(); },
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
    <main className="app-shell" ref={app}>
      <section className={listsOpen ? "graph-shell lists-open" : "graph-shell"} aria-label="Company relationships">
        <Topbar viewer={viewer} search={search} listsOpen={listsOpen} onLists={() => (listsOpen ? closeLists() : openLists())}
          onLayout={changeLayout} />
        <div className="graph-stage">
          {canvas ? <>
            <GraphCanvas viewer={viewer} />
            <HintWhileIdle viewer={viewer} />
            <div className="graph-corner">
              <DisplayControls viewer={viewer} onShortcuts={() => setShortcutsOpen(true)} />
              <Legend viewer={viewer} />
            </div>
            <ZoomControls viewer={viewer} />
            <EmptyState viewer={viewer} />
          </> : <div className="relationship-view" id="relationship-view" data-keep-scroll="focus" tabIndex={-1}>
            <Introduction />
            <CompanyFocus viewer={viewer} onPick={() => setPickerOpen(true)} />
          </div>}
          {listsOpen && <ListBrowser viewer={viewer} library={library} onClose={closeLists} />}
        </div>
      </section>
      <Inspector viewer={viewer} library={library} />
      <Announcer viewer={viewer} />
      <Shortcuts open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      {pickerOpen && <CompanyPicker viewer={viewer} onClose={() => setPickerOpen(false)} />}
    </main>
  );
}

/** The first-load hint, which gives way once something is selected or explored. */
function HintWhileIdle({ viewer }: { viewer: Viewer }) {
  const { ui } = useViewer(viewer);
  return ui.selection || ui.focus ? null : <Introduction network />;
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
      <section className="graph-shell unbuilt-shell" aria-label="Company link network">
        <div className="empty-state"><h2>No data in this page.</h2>
          <p>This is the viewer's template. Build a page with <code>python -m linkgraph.store.view</code>, which fills in the graph.</p></div>
      </section>
    </main>
  );
}
