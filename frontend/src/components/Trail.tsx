import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";

/**
 * Back and Forward through earlier selections, the trail from the full graph to what is selected, and the two ways out:
 * Clear selection keeps the view, Start over resets everything. Shown only once there is somewhere to go back to.
 */
export function Trail({ viewer }: { viewer: Viewer }) {
  const { ui } = useViewer(viewer);
  if (!ui.selection && !ui.focus && !viewer.canGoBack()) return null;
  const steps: { key: string; label: string; go?: () => void }[] = [{ key: "full", label: "Full graph", go: () => viewer.showFullGraph() }];
  if (ui.focus) {
    const id = ui.focus.id;
    steps.push({ key: `focus:${id}`, label: `${viewer.label(id)}${ui.focus.hops > 1 ? ` · ${ui.focus.hops} links out` : ""}`,
      go: () => viewer.selectCompany(id) });
  }
  if (ui.selection?.kind === "edge" && ui.origin && ui.origin !== ui.focus?.id) {
    const id = ui.origin;
    steps.push({ key: `origin:${id}`, label: viewer.label(id), go: () => viewer.selectCompany(id) });
  }
  if (ui.selection) {
    const edge = ui.pinned?.kind === "edge" ? ui.pinned.data : null;
    // The details panel already names both ends, so a link step names only the end the trail has not reached yet.
    const reached = ui.origin ?? ui.focus?.id;
    const other = edge && reached ? (edge.source === reached ? edge.target : edge.target === reached ? edge.source : null) : null;
    const label = ui.selection.kind === "node" ? viewer.label(ui.selection.id) : other ? `Link with ${viewer.label(other)}` : "Link";
    if (!(ui.selection.kind === "node" && ui.selection.id === ui.focus?.id))
      steps.push({ key: "selected", label: ui.pinned ? label : `${label} (hidden)` });
  }
  // The last step is where the view is, so it is not a link.
  steps[steps.length - 1].go = undefined;
  return (
    <div className="trail" role="navigation" aria-label="Selection trail">
      <span className="trail-history">
        <Button variant="ghost" size="icon" aria-label="Back to the previous selection" title="Back (Alt+←)" disabled={!viewer.canGoBack()}
          onClick={() => viewer.back()}>‹</Button>
        <Button variant="ghost" size="icon" aria-label="Forward to the next selection" title="Forward (Alt+→)" disabled={!viewer.canGoForward()}
          onClick={() => viewer.forward()}>›</Button>
      </span>
      <ol>{steps.map((step) => <li key={step.key}>{step.go
        ? <button type="button" onClick={step.go}>{step.label}</button>
        : <span aria-current="location">{step.label}</span>}</li>)}</ol>
      <span className="trail-actions">
        {ui.selection && <Button variant="ghost" size="sm" onClick={() => viewer.select(null)} title="Clear selection (Esc)">Clear selection</Button>}
        <Button variant="ghost" size="sm" onClick={() => viewer.startOver()}
          title="Clear the selection, filters, period and search">
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10a6 6 0 1 0 2-4.5M4 3.5V7h3.5" /></svg>Start over</Button>
      </span>
      {ui.notice && <p className="trail-notice">{ui.notice}</p>}
    </div>
  );
}
