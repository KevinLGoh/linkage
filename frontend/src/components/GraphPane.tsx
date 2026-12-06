import { useEffect, useRef, useState } from "react";
import { GraphEngine } from "../engine/engine";
import { DIRECTED, keyOf, NO_COMMUNITY, relationshipLabel, STATUS_STROKE, swatchColour, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { groupTitle } from "./Inspector";
import { Button } from "./ui/button";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

/** The canvas, with an engine that lives as long as it is mounted. */
export function GraphCanvas({ viewer }: { viewer: Viewer }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const preview = useRef<HTMLDivElement>(null);
  const { ui } = useViewer(viewer);
  const hovered = keyOf(ui.hover) === keyOf(ui.pinned) ? null : ui.hover;
  useEffect(() => {
    const shell = canvas.current!.parentElement!;
    const topbar = shell.querySelector(".topbar");
    const dock = shell.parentElement?.querySelector<HTMLElement>(".information-dock");
    const measure = () => {
      const height = shell.clientHeight;
      const headerHeight = topbar?.getBoundingClientRect().height ?? 64;
      shell.style.setProperty("--graph-header-height", `${headerHeight}px`);
      const top = Math.max(height >= 280 ? 126 : 0, headerHeight + 18);
      const fixedDock = dock && getComputedStyle(dock).position === "fixed" && !dock.classList.contains("dock-collapsed");
      const bottom = fixedDock ? dock.getBoundingClientRect().height + 12 : 16;
      viewer.setInsets(Math.max(0, Math.min(top, height - 48)), Math.max(16, Math.min(bottom, height - 48)));
    };
    measure();
    const insets = new ResizeObserver(measure);
    insets.observe(shell);
    if (topbar) insets.observe(topbar);
    if (dock) insets.observe(dock);
    let hoverTimer = 0;
    const engine = new GraphEngine(canvas.current!, viewer.ui, {
      hover: (item) => {
        window.clearTimeout(hoverTimer);
        if (!item) viewer.setHover(null);
        else hoverTimer = window.setTimeout(() => viewer.setHover(item), 120);
      },
      pick: (item) => viewer.togglePin(item),
    }, viewer.data.company_logos);
    viewer.attach(engine);
    return () => { insets.disconnect(); window.clearTimeout(hoverTimer); viewer.detach(engine); engine.destroy(); };
  }, [viewer]);
  return <><canvas id="graph" ref={canvas} className="graph-canvas" tabIndex={0} aria-describedby="graph-help"
    onPointerMove={(event) => {
      const box = event.currentTarget.getBoundingClientRect();
      preview.current?.style.setProperty("--pointer-x", `${event.clientX - box.left}px`);
      preview.current?.style.setProperty("--pointer-y", `${event.clientY - box.top}px`);
    }}
    aria-label="Company link network. Arrow keys move to the nearest company in that direction and Enter selects it." />
    <div ref={preview} className="graph-preview" aria-hidden="true" hidden={!hovered}>
      {hovered?.kind === "node" && <><b>{hovered.data.label}</b><span>{hovered.data.degree} links shown</span></>}
      {hovered?.kind === "edge" && <>
        <b>{viewer.label(hovered.data.source)} {DIRECTED.has(hovered.data.type) ? "→" : "↔"} {viewer.label(hovered.data.target)}</b>
        <span>{relationshipLabel(hovered.data)}</span></>}
    </div>
    <span className="visually-hidden" id="graph-help">Drag to pan and use the mouse wheel to zoom. Hover to preview, and click to select.
      Press question mark for keyboard shortcuts, or use Browse as lists to reach every company and relationship without the canvas.</span></>;
}

export function Toolbar({ viewer, onShortcuts }: { viewer: Viewer; onShortcuts(): void }) {
  const { ui } = useViewer(viewer);
  const canFocus = ui.pinned?.kind === "node" || Boolean(ui.focus);
  const focusLabel = ui.focus ? "Return to full graph (E)" : canFocus ? "Explore the selected company's connections (E)"
    : "Explore connections: select a company first";
  return (
    <div className="graph-toolbar" aria-label="Graph controls">
      <Button variant="ghost" size="icon" id="zoom-in" title="Zoom in (+)" aria-label="Zoom in" onClick={() => viewer.zoomBy(1.25)}>+</Button>
      <Button variant="ghost" size="icon" id="zoom-out" title="Zoom out (−)" aria-label="Zoom out" onClick={() => viewer.zoomBy(0.8)}>−</Button>
      <Button variant="ghost" size="icon" id="fit" title="Fit graph (0)" aria-label="Fit graph" onClick={() => viewer.fit()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" /></svg></Button>
      <Button variant="ghost" size="icon" className="toolbar-group" title={ui.labelDensity === "key" ? "Show more labels" : "Show key labels only"}
        aria-label={ui.labelDensity === "key" ? "Show more labels" : "Show key labels only"} aria-pressed={ui.labelDensity === "more"}
        onClick={() => viewer.toggleLabelDensity()}><span className="label-icon" aria-hidden="true">Aa</span></Button>
      <Button variant="ghost" size="icon" title={focusLabel} aria-label={focusLabel} aria-pressed={Boolean(ui.focus)}
        aria-disabled={!canFocus} onClick={() => viewer.toggleFocus()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3"/><path d="M10 2v3M10 15v3M2 10h3M15 10h3" /></svg></Button>
      <Button variant="ghost" size="icon" className="toolbar-group" title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts"
        onClick={onShortcuts}><span className="label-icon" aria-hidden="true">?</span></Button>
    </div>
  );
}

const savedHintState = () => {
  try { return localStorage.getItem("linkage:readability-hint") === "dismissed"; } catch { return false; }
};

export function GraphHint() {
  const [dismissed, setDismissed] = useState(savedHintState);
  if (dismissed) return null;
  const dismiss = () => {
    setDismissed(true);
    try { localStorage.setItem("linkage:readability-hint", "dismissed"); } catch { /* File URLs may deny storage. */ }
  };
  return <aside className="graph-hint" aria-label="Graph instructions"><div><b>Select a company to explore its links</b>
    <span>Search by name, browse the lists, or click a node. Press ? for keyboard shortcuts.</span></div>
    <Button variant="ghost" size="icon" aria-label="Dismiss graph instructions" onClick={dismiss}>×</Button></aside>;
}

export function Legend({ viewer }: { viewer: Viewer }) {
  const { scene } = useViewer(viewer);
  const legend = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(legend);
  const snap = viewer.snapshot();
  const shownColours = new Set(scene.nodes.map((node) => node.colour));
  const visible = (snap.communities || []).filter((group) => shownColours.has(group.colour)).sort((a, b) => b.size - a.size);
  const statuses = ["active", "stale", "ended", "conflicted", "proposed"];
  const statusLabel: Record<string, string> = { active: "Active supply link", stale: "Stale supply link", ended: "Ended link",
    conflicted: "Conflicting evidence", proposed: "Proposed link" };
  const relationshipTypes = ["competes_with", "partners_with", "owns"].filter((type) => viewer.data.types.includes(type));
  return (
    <details className="legend" id="legend" ref={legend} data-dismiss-on-escape>
      <summary>Legend</summary>
      <div className="legend-panel">
        <section className="legend-section">
          <h3>Company shapes</h3>
          <p><i className="node-shape issuer" /> Square companies are filers whose own reports are loaded. <i className="node-shape counterparty" /> Circular companies are named in those reports, and some of them also file with the SEC.</p>
        </section>
        <section className="legend-section">
          <h3>Node colours</h3>
          <p>Companies with the same colour buy from and sell to the same circle of firms. The groups are worked out again for
            each year. Each group is named after its most central company. Select one to isolate it.</p>
          <div className="legend-list">{visible.map((group) => <button type="button" key={group.colour}
            className={viewer.ui.community === group.colour ? "active" : undefined} aria-pressed={viewer.ui.community === group.colour}
            onClick={() => viewer.setCommunity(group.colour)}>
            <i className="legend-swatch" style={{ background: swatchColour(group.colour) }} />
            <b>{groupTitle(snap, group)}</b><small>{`${group.size} companies`}</small></button>)}
            {shownColours.has(null) && <span><i className="legend-swatch" style={{ background: NO_COMMUNITY }} />
              <b>No group</b><small>Too few links to group</small></span>}
          </div>
        </section>
        <section className="legend-section">
          <h3>Link styles</h3>
          <p>Colour shows status or relationship type. Line patterns distinguish non-supply links.</p>
          <div className="legend-link-grid">{statuses.map((status) => <span key={status}>
            <i className="stroke" style={{ color: STATUS_STROKE[status], borderTopStyle: status === "stale" ? "dashed" : undefined }} />
            {statusLabel[status]}</span>)}
            {relationshipTypes.map((type) => <span key={type}>
              <i className="stroke" style={{ color: TYPE_STROKE[type],
                borderTopStyle: type === "competes_with" ? "dashed" : type === "partners_with" ? "dotted" : undefined }} />
              {TYPE_LABEL[type] || type}</span>)}
          </div>
        </section>
      </div>
    </details>
  );
}

export function EmptyState({ viewer }: { viewer: Viewer }) {
  const { ui, scene } = useViewer(viewer);
  return (
    <div className="empty-state" id="empty" hidden={scene.nodes.length > 0}><h2>Nothing to show.</h2>
      <p id="empty-text">{ui.from !== null ? "No link matching the chosen filters has a claim filed in these years."
        : "No link matching the chosen filters was public by this cutoff."}</p>
      <span className="empty-actions">
        <Button variant="outline" size="sm" onClick={() => viewer.resetFilters()}>Reset graph filters</Button>
        {ui.focus && <Button variant="ghost" size="sm" onClick={() => viewer.returnToFullGraph()}>Return to full graph</Button>}
      </span></div>
  );
}
