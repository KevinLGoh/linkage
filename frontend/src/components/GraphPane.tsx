import { useEffect, useRef, useState } from "react";
import { GraphEngine } from "../engine/engine";
import { DIRECTED, keyOf, NO_COMMUNITY, relationshipLabel, staleMeaning, STATUS_STROKE, swatchColour, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { groupNames } from "./panel-parts";
import { Button } from "./ui/button";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

/** The canvas, with an engine that lives as long as it is mounted. */
export function GraphCanvas({ viewer }: { viewer: Viewer }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const preview = useRef<HTMLDivElement>(null);
  const { ui } = useViewer(viewer);
  // A hovered company already gets its name and ticker drawn beside it, so only links need the card.
  const hovered = ui.hover?.kind !== "edge" || keyOf(ui.hover) === keyOf(ui.pinned) ? null : ui.hover;
  useEffect(() => {
    const shell = canvas.current!.parentElement!;
    const dock = shell.closest(".app-shell")?.querySelector<HTMLElement>(".information-dock");
    const measure = () => {
      const height = shell.clientHeight;
      const top = height >= 220 ? 62 : 16;
      const dockStyle = dock && getComputedStyle(dock);
      const fixedDock = dockStyle?.position === "fixed";
      // The lists cover the graph and hide the sheet, so a refit now would leave the selection behind the sheet later.
      if (fixedDock && dockStyle.display === "none") return;
      const bottom = dock && fixedDock ? dock.getBoundingClientRect().height + 12 : 16;
      viewer.setInsets(Math.max(0, Math.min(top, height - 48)), Math.max(16, Math.min(bottom, height - 48)));
    };
    measure();
    const insets = new ResizeObserver(measure);
    insets.observe(shell);
    if (dock) insets.observe(dock);
    let hoverTimer = 0;
    const engine = new GraphEngine(canvas.current!, viewer.ui, {
      hover: (item) => {
        window.clearTimeout(hoverTimer);
        if (!item) viewer.setHover(null);
        else hoverTimer = window.setTimeout(() => viewer.setHover(item), 120);
      },
      pick: (item) => viewer.togglePin(item),
    });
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
      {hovered && <>
        <b>{viewer.label(hovered.data.source)} {DIRECTED.has(hovered.data.type) ? "→" : "↔"} {viewer.label(hovered.data.target)}</b>
        <span>{relationshipLabel(hovered.data)}</span></>}
    </div>
    <span className="visually-hidden" id="graph-help">Drag to pan. Pinch with two fingers or use the mouse wheel to zoom. Hover to preview, and tap or click to select.
      Press question mark for help and keyboard shortcuts, or use Browse as lists to reach every company and relationship without the canvas.</span></>;
}

/** Zoom and fit, kept apart from the display options so it can sit in its own corner like a map's controls. */
export function ZoomControls({ viewer }: { viewer: Viewer }) {
  return (
    <div className="graph-toolbar graph-zoom" role="group" aria-label="Zoom">
      <Button variant="ghost" size="icon" id="zoom-in" title="Zoom in (+)" aria-label="Zoom in" onClick={() => viewer.zoomBy(1.25)}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 4v12M4 10h12" /></svg></Button>
      <Button variant="ghost" size="icon" id="zoom-out" title="Zoom out (−)" aria-label="Zoom out" onClick={() => viewer.zoomBy(0.8)}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10h12" /></svg></Button>
      <Button variant="ghost" size="icon" id="fit" title="Fit graph (0)" aria-label="Fit graph" onClick={() => viewer.fit()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" /></svg></Button>
    </div>
  );
}

export function DisplayControls({ viewer, onHelp }: { viewer: Viewer; onHelp(): void }) {
  const { ui } = useViewer(viewer);
  return (
    <div className="graph-toolbar graph-display" role="group" aria-label="Display">
      <Button variant="ghost" size="icon" title={ui.labelDensity === "key" ? "Show more labels" : "Show key labels only"}
        aria-label={ui.labelDensity === "key" ? "Show more labels" : "Show key labels only"} aria-pressed={ui.labelDensity === "more"}
        onClick={() => viewer.toggleLabelDensity()}><span className="label-icon" aria-hidden="true">Aa</span></Button>
      <Button variant="ghost" size="icon" title="Help (?)" aria-label="Help"
        onClick={onHelp}><span className="label-icon" aria-hidden="true">?</span></Button>
    </div>
  );
}

const savedHintState = () => {
  try { return localStorage.getItem("linkage:readability-hint") === "dismissed"; } catch { return false; }
};

/** What the page is, until dismissed. Over the network it also says how to read it. */
export function Introduction({ network = false }: { network?: boolean }) {
  const [dismissed, setDismissed] = useState(savedHintState);
  if (dismissed) return null;
  const dismiss = () => {
    setDismissed(true);
    try { localStorage.setItem("linkage:readability-hint", "dismissed"); } catch { /* File URLs may deny storage. */ }
  };
  return <aside className={network ? "graph-hint" : "graph-hint focus-introduction"} aria-label="Introduction"><div>
    <b>See who supplies, competes with and partners with whom, as companies state it in their SEC filings</b>
    <span>{network ? "Select a company to see its links. Companies of one colour trade with the same circle of firms."
      : "Select a link to read the filing quote behind it, or open Network to see every company."}</span></div>
    <Button variant="ghost" size="icon" aria-label="Dismiss introduction" onClick={dismiss}>×</Button></aside>;
}

export function Legend({ viewer }: { viewer: Viewer }) {
  const { scene } = useViewer(viewer);
  const legend = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(legend);
  const snap = viewer.snapshot();
  const shownColours = new Set(scene.nodes.map((node) => node.colour));
  const visible = (snap.communities || []).filter((group) => shownColours.has(group.colour)).sort((a, b) => b.size - a.size);
  const statuses = ["active", "stale", "ended", "conflicted", "proposed"];
  const statusLabel: Record<string, string> = { active: "Active supply link", stale: "Supply link not confirmed recently", ended: "Ended link",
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
            each year. Each group is named by its two most connected companies. Select one to isolate it.</p>
          <div className="legend-list legend-communities">{visible.map((group) => <button type="button" key={group.colour}
            className={viewer.ui.community === group.colour ? "active" : undefined} aria-pressed={viewer.ui.community === group.colour}
            onClick={() => viewer.setCommunity(group.colour)}>
            <i className="legend-swatch" style={{ background: swatchColour(group.colour) }} />
            <b>{groupNames(snap, group).slice(0, 2).join(" and ")}</b><small>{`${group.size} companies`}</small></button>)}
            {shownColours.has(null) && <span><i className="legend-swatch" style={{ background: NO_COMMUNITY }} />
              <b>No group</b><small>Too few links to group</small></span>}
          </div>
        </section>
        <section className="legend-section">
          <h3>Link styles</h3>
          <p>{staleMeaning(viewer.data.stale_after_days)}</p>
          <p>Select a company to see its links, or hover over one to preview them. While a company is selected, hovering over another shows only the links they share. Colour shows status or relationship type. Line patterns distinguish non-supply links.</p>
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
