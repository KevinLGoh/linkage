import { byDay, changeCounts, companyChanges, COUNTED, describeChange, type Change, type CountedKind } from "../changes";
import { day } from "../data";
import { usePanel } from "../panels";
import type { RangedEdge, SceneNode } from "../types";
import type { Viewer } from "../viewer";
import { nodeName, openRelationship, plural, ResultScope } from "./panel-parts";
import { Button } from "./ui/button";

const SHOWN_CHANGES = 40;
const SIDES = [["all", "All filings"], ["own", "Its filings"], ["others", "Others’ filings"]] as const;
const COUNT_LABEL: Record<CountedKind, [one: string, many: string]> = {
  first_named: ["first report", "first reports"],
  ended: ["relationship reported as ended", "relationships reported as ended"],
  exposure: ["change in stated exposure", "changes in stated exposure"],
};

function ChangeEvent({ viewer, node, change }: { viewer: Viewer; node: SceneNode; change: Change }) {
  const other = nodeName(viewer, change.other);
  const open = () => {
    const edge = viewer.scene.edgeById.get(change.edgeId);
    if (edge) openRelationship(viewer, edge, node.id, change.claim);
  };
  return <li className={`change-event k-${change.kind}`}>
    <div className="change-head">
      <button type="button" className="text-toggle change-company" onClick={() => viewer.selectCompany(change.other)}>{other}</button>
      {change.kind === "stale" && <span className="form-tag">No recent confirmation</span>}
    </div>
    <p className="change-text">{describeChange(change, node.label, other, viewer.data.stale_after_days)}</p>
    <p className="change-source">
      {change.side && <span>{`Reported by ${change.side === "own" ? node.label : other}`}</span>}
      <button type="button" className="text-toggle" onClick={open}
        aria-label={change.claim === null ? `View relationship with ${other}` : `View quote about ${other}`}>
        {change.claim === null ? "View relationship" : "View quote"}</button>
    </p>
  </li>;
}

/** What filings reported about a company's relationships, by date, newest first. */
export function ChangesPanel({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  const [side] = usePanel<typeof SIDES[number][0]>(viewer, "inspector.side", "all");
  const [kind] = usePanel<CountedKind | null>(viewer, "inspector.change-kind", null);
  const [repeats] = usePanel(viewer, "inspector.confirmations", false);
  const [limit, setLimit] = usePanel(viewer, "inspector.limit", SHOWN_CHANGES);
  const { data, ui } = viewer;
  const start = ui.from === null ? null : Date.parse(data.snapshots[ui.from].cutoff);
  const changesOf = (edges: RangedEdge[]) => companyChanges(node.id, edges, data.claims, viewer.claimTime,
    { start, staleAfterDays: data.stale_after_days }).filter((change) => side === "all" || change.side === side);
  const all = changesOf(viewer.scene.adjacency.get(node.id) || []);
  const counts = changeCounts(all);
  const hiddenEndings = changeCounts(changesOf(viewer.linksHiddenByStatus(node.id))).ended;
  const shown = all.filter((change) => kind ? change.kind === kind : repeats || change.kind !== "confirmed");
  const choose = (values: Record<string, unknown>) => viewer.setPanels({ ...values, "inspector.limit": SHOWN_CHANGES });
  return <section className="note-body changes-panel">
    <h2>Changes in {node.label}’s relationships</h2>
    <ResultScope viewer={viewer} nodeId={node.id} types={data.types.filter((type) => type !== "owns")} />
    <div className="change-counts" role="group" aria-label="Filter the timeline">
      {COUNTED.map((name) => <button key={name} type="button" className={`change-count k-${name}`} aria-pressed={kind === name}
        onClick={() => choose({ "inspector.change-kind": kind === name ? null : name })}>
        <b>{counts[name]}</b><span>{COUNT_LABEL[name][counts[name] === 1 ? 0 : 1]}</span></button>)}
    </div>
    {hiddenEndings > 0 && <p className="hidden-endings">
      {`The status filter hides ${plural(hiddenEndings, "relationship")} reported as ended. `}
      <button type="button" className="text-toggle" onClick={() => viewer.setStatuses("")}>Show all statuses</button></p>}
    <div className="changes-controls" role="group" aria-label="Whose filings">
      {SIDES.map(([value, label]) => <Button key={value} variant="ghost" size="sm" aria-pressed={side === value}
        onClick={() => side !== value && choose({ "inspector.side": value })}>{label}</Button>)}
      <label className="changes-toggle"><input type="checkbox" checked={repeats && !kind}
        onChange={(event) => choose({ "inspector.confirmations": event.target.checked, "inspector.change-kind": null })} />
        Show repeat statements</label>
    </div>
    {byDay(shown.slice(0, limit)).map(({ date, changes }) => <section className="change-day" key={date}>
      <h3><time dateTime={date}>{day(date)}</time></h3>
      <ol className="change-list">{changes.map((change) =>
        <ChangeEvent key={`${change.edgeId}:${change.kind}:${change.claim ?? change.time}`} viewer={viewer} node={node} change={change} />)}</ol>
    </section>)}
    {!shown.length && <p>No matching changes in the links shown for this period.</p>}
    {shown.length > limit && <Button variant="ghost" size="sm" onClick={() => setLimit(limit + SHOWN_CHANGES)}>
      {`Show ${Math.min(SHOWN_CHANGES, shown.length - limit)} more of ${shown.length - limit}`}</Button>}
  </section>;
}
