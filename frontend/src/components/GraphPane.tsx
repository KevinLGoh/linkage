import { useEffect, useRef } from "react";
import { GraphEngine } from "../engine/engine";
import { swatchColour } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { groupTitle } from "./Inspector";

/** The canvas, with an engine that lives as long as it is mounted. */
export function GraphCanvas({ viewer }: { viewer: Viewer }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const engine = new GraphEngine(canvas.current!, viewer.ui, {
      hover: (item) => viewer.setHover(item),
      pick: (item) => viewer.togglePin(item),
    });
    viewer.attach(engine);
    return () => { viewer.detach(engine); engine.destroy(); };
  }, [viewer]);
  return <canvas id="graph" ref={canvas} className="graph-canvas"
    aria-label="Company link network. Hover a company or link to read it; click to pin." />;
}

export function Toolbar({ viewer }: { viewer: Viewer }) {
  return (
    <div className="graph-toolbar" aria-label="Graph controls">
      <button type="button" id="zoom-in" title="Zoom in" aria-label="Zoom in" onClick={() => viewer.zoomBy(1.25)}>+</button>
      <button type="button" id="zoom-out" title="Zoom out" aria-label="Zoom out" onClick={() => viewer.zoomBy(0.8)}>−</button>
      <button type="button" id="fit" title="Fit graph" aria-label="Fit graph" onClick={() => viewer.fit()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" /></svg></button>
    </div>
  );
}

export function Legend({ viewer }: { viewer: Viewer }) {
  const { scene } = useViewer(viewer);
  const snap = viewer.snapshot();
  const shownColours = new Set(scene.nodes.map((node) => node.colour));
  const top = (snap.communities || []).filter((group) => shownColours.has(group.colour)).slice(0, 6);
  return (
    <div className="legend" id="legend" aria-hidden="true">
      <div className="legend-row">{top.map((group) => <span key={group.colour}>
        <i className="dot" style={{ background: swatchColour(group.colour) }} />{`${groupTitle(snap, group)} · ${group.size}`}</span>)}</div>
      <div className="legend-row">{["active", "stale", "ended", "conflicted"].map((s) => <span key={s} className={`s-${s}`}>
        <i className="stroke" style={s === "stale" ? { borderTopStyle: "dashed" } : undefined} />{s}</span>)}</div>
    </div>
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
