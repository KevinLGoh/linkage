import { useEffect, useRef } from "react";
import { GraphEngine } from "../engine/engine";
import { NO_COMMUNITY, STATUS_STROKE, swatchColour, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { groupTitle } from "./Inspector";
import { Button } from "./ui/button";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

/** The canvas, with an engine that lives as long as it is mounted. */
export function GraphCanvas({ viewer }: { viewer: Viewer }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    // The header and the timeline float over the canvas, so the graph is fitted into the band between them, measured
    // rather than assumed since both wrap and the timeline collapses.
    const shell = canvas.current!.parentElement!;
    const measure = () => {
      const box = shell.getBoundingClientRect();
      const topbar = shell.querySelector(".topbar"), timeline = shell.querySelector(".timeline");
      const top = topbar ? Math.max(150, Math.round(topbar.getBoundingClientRect().bottom - box.top + 16)) : 150;
      const bottom = timeline ? Math.round(box.bottom - timeline.getBoundingClientRect().top + 16) : 120;
      viewer.setInsets(top, bottom);
    };
    measure();
    const insets = new ResizeObserver(measure);
    for (const element of [shell, shell.querySelector(".topbar"), shell.querySelector(".timeline")]) if (element) insets.observe(element);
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
  return <canvas id="graph" ref={canvas} className="graph-canvas"
    aria-label="Company link network. Hover a company or link to read it; click to pin." />;
}

export function Toolbar({ viewer }: { viewer: Viewer }) {
  return (
    <div className="graph-toolbar" aria-label="Graph controls">
      <Button variant="ghost" size="icon" id="zoom-in" title="Zoom in" aria-label="Zoom in" onClick={() => viewer.zoomBy(1.25)}>+</Button>
      <Button variant="ghost" size="icon" id="zoom-out" title="Zoom out" aria-label="Zoom out" onClick={() => viewer.zoomBy(0.8)}>−</Button>
      <Button variant="ghost" size="icon" id="fit" title="Fit graph" aria-label="Fit graph" onClick={() => viewer.fit()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" /></svg></Button>
    </div>
  );
}

export function Legend({ viewer }: { viewer: Viewer }) {
  const { scene } = useViewer(viewer);
  const legend = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(legend);
  const snap = viewer.snapshot();
  const shownColours = new Set(scene.nodes.map((node) => node.colour));
  const top = (snap.communities || []).filter((group) => shownColours.has(group.colour)).slice(0, 6);
  const statuses = ["active", "stale", "ended", "conflicted", "proposed"];
  const statusLabel: Record<string, string> = { active: "Active supply link", stale: "Stale supply link", ended: "Ended link",
    conflicted: "Conflicting evidence", proposed: "Proposed link" };
  const relationshipTypes = ["competes_with", "partners_with", "owns"].filter((type) => viewer.data.types.includes(type));
  return (
    <details className="legend" id="legend" ref={legend}>
      <summary>Legend</summary>
      <div className="legend-panel">
        <section className="legend-section">
          <h3>Node colours</h3>
          <p>Companies with the same colour belong to the same network community.</p>
          <div className="legend-list">{top.map((group) => <span key={group.colour}>
            <i className="legend-swatch" style={{ background: swatchColour(group.colour) }} />
            <b>{groupTitle(snap, group)}</b><small>{`${group.size} companies`}</small></span>)}
            {shownColours.has(null) && <span><i className="legend-swatch" style={{ background: NO_COMMUNITY }} />
              <b>No community</b><small>Not assigned</small></span>}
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
      <p id="empty-text">{ui.from !== null ? "No link of the chosen types and statuses has a claim filed in these years."
        : "No link of the chosen types and statuses was public by this cutoff."}</p></div>
  );
}
