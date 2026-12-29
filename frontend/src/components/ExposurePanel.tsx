import { day } from "../data";
import { byMetric, exposureCsv, exposureView, shareText, type ExposureRow, type ExposureView, type Metric } from "../exposure";
import { usePanel } from "../panels";
import type { SceneNode } from "../types";
import type { Viewer } from "../viewer";
import { filingLink, nodeName, openRelationship, ResultScope } from "./panel-parts";
import { Button } from "./ui/button";
import { KeptDetails } from "./ui/kept-details";

const ONE_STEP_ROWS = 3;
const METRIC_TITLE: Record<Metric, string> = { revenue: "Revenue", receivables: "Receivables", purchases: "Purchases", other: "Other measures" };
type Side = "own" | "others";
const isoOf = (time: number) => new Date(time).toISOString().slice(0, 10);

function companyExposure(viewer: Viewer, id: string): ExposureView {
  const { data, ui } = viewer;
  return exposureView(id, viewer.scene.adjacency.get(id) || [], data.claims, viewer.claimTime, data.unnamed || [],
    (doc) => Date.parse(data.documents[doc]?.available_at ?? ""), (other) => nodeName(viewer, other),
    { start: ui.from === null ? null : Date.parse(data.snapshots[ui.from].cutoff), cutoff: Date.parse(viewer.snapshot().cutoff) });
}

/** One stated share. `reporter` is the filer whose total it is a share of, and `role` says what it calls the other party. */
function ExposureFigure({ viewer, node, row, reporter, role }: {
  viewer: Viewer; node: SceneNode; row: ExposureRow; reporter: string; role: string;
}) {
  const { figure } = row, date = isoOf(row.time);
  const doc = viewer.data.documents[row.document];
  const url = filingLink(doc?.url), source = `${reporter}, ${doc?.form || "SEC filing"}`;
  const edge = row.claim === null ? undefined
    : (viewer.scene.adjacency.get(node.id) || []).find((link) => link.range.includes(row.claim!));
  return <li className={`exposure-row${figure.atLeast ? " threshold" : ""}`}>
    <span className="exposure-bar" aria-hidden="true"><i style={{ width: `${Math.min(100, figure.value)}%` }} /></span>
    <span className="exposure-name">{row.label}</span>
    <span className="exposure-share" title={`As stated: “${figure.text}”`}>{shareText(figure, reporter)}
      {figure.atLeast && <span className="form-tag">Threshold</span>}</span>
    <span className="exposure-note">
      <span>{role}</span>
      <span>Filed <time dateTime={date}>{day(date)}</time></span>
      {url ? <a href={url} target="_blank" rel="noopener noreferrer">{source} ↗</a> : <span>{source}</span>}
      {edge && <button type="button" className="text-toggle" aria-label={`View quote about ${row.label}`}
        onClick={() => openRelationship(viewer, edge, node.id, row.claim)}>View quote</button>}
      {row.also?.length ? <span>{`The same filing also states ${row.also.map((value) => `${value}%`).join(", ")}`}</span> : null}
      {row.repeats?.length ? <span title={`The same share, stated without a name:\n${row.repeats.map((text) => `“${text}”`).join("\n")}`}>
        {`Stated ${row.repeats.length + 1} times`}</span> : null}
    </span>
  </li>;
}

/** Shares grouped by what they are a share of. On the company's own side it is the reporter; otherwise each row's filer is. */
function ExposureGroups({ viewer, node, rows, side }: { viewer: Viewer; node: SceneNode; rows: ExposureRow[]; side: Side }) {
  return byMetric(rows).map(([metric, group]) => <section className="exposure-group" key={metric}>
    <h3>{METRIC_TITLE[metric]}</h3>
    <ul className="exposure-list">{group.map((row, index) => <ExposureFigure key={`${row.label}:${row.document}:${index}`}
      viewer={viewer} node={node} row={row} reporter={side === "own" ? node.label : row.label}
      role={side === "own" ? row.role.charAt(0).toUpperCase() + row.role.slice(1) : `Calls ${node.label} a ${row.role}`} />)}</ul>
  </section>);
}

function OwnExposure({ viewer, node, view }: { viewer: Viewer; node: SceneNode; view: ExposureView }) {
  if (!view.latest) return <p>{`${node.label}’s filings state no shares in the links and period shown.`}</p>;
  const counterparties = [...new Set(view.latest.rows.flatMap((row) => row.other ?? []))].flatMap((id) => {
    const other = viewer.scene.byId.get(id);
    const theirs = other?.kind === "issuer" ? companyExposure(viewer, id).latest : null;
    return other && theirs ? [{ other, rows: theirs.rows.slice(0, ONE_STEP_ROWS) }] : [];
  });
  return <>
    <p>{`Each figure is a share of ${node.label}’s own total, from its latest filing with figures.`}</p>
    <ExposureGroups viewer={viewer} node={node} rows={view.latest.rows} side="own" />
    {view.earlier.length > 0 && <KeptDetails viewer={viewer} slot="inspector.earlier-figures" className="earlier">
      <summary>{`Earlier figures (${view.earlier.length})`}</summary>
      <p>Counterparties with no figure in the latest filing.</p>
      <ExposureGroups viewer={viewer} node={node} rows={view.earlier} side="own" />
    </KeptDetails>}
    {counterparties.length > 0 && <KeptDetails viewer={viewer} slot="inspector.counterparty-exposures" className="earlier">
      <summary>{`Counterparties’ own exposures (${counterparties.length})`}</summary>
      <p>{`The largest shares each counterparty reports for itself. They cannot be multiplied by ${node.label}’s figures.`}</p>
      {counterparties.map(({ other, rows }) => <section className="connection-group" key={other.id}>
        <h3>{`Reported by ${other.label}`}</h3>
        <ExposureGroups viewer={viewer} node={other} rows={rows} side="own" />
      </section>)}
    </KeptDetails>}
  </>;
}

/** The shares filings state between a company and its customers and suppliers, split by whose total each is a share of. */
export function ExposurePanel({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  const view = companyExposure(viewer, node.id);
  const [side, setSide] = usePanel<Side>(viewer, "inspector.exposure-side", !view.latest && view.others.length ? "others" : "own");
  const download = () => {
    const url = URL.createObjectURL(new Blob([exposureCsv(node.label, view, isoOf)], { type: "text/csv" }));
    const link = Object.assign(document.createElement("a"), { href: url,
      download: `${node.label.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "").toLowerCase() || "company"}-exposure.csv` });
    link.click();
    URL.revokeObjectURL(url);
  };
  const sides: [Side, string, number][] = [["own", "Reported by this company", view.latest?.rows.length ?? 0],
    ["others", "Reported by counterparties", view.others.length]];
  const thresholds = (side === "own" ? view.latest?.rows ?? [] : view.others).some((row) => row.figure.atLeast);
  return <section className="note-body exposure-panel">
    <h2>Stated exposure</h2>
    <ResultScope viewer={viewer} nodeId={node.id} types={["supplies_to"]} />
    <div className="changes-controls" role="group" aria-label="Whose exposure">
      {sides.map(([value, label, count]) => <Button key={value} variant="ghost" size="sm" aria-pressed={side === value}
        onClick={() => setSide(value)}>{`${label} (${count})`}</Button>)}
    </div>
    {side === "own" ? <OwnExposure viewer={viewer} node={node} view={view} />
      : view.others.length ? <>
        <p>{`Each figure is a share of the reporting counterparty’s own total, not of ${node.label}’s.`}</p>
        <ExposureGroups viewer={viewer} node={node} rows={view.others} side="others" />
      </> : <p>{`No counterparty states a share for ${node.label} in the links and period shown.`}</p>}
    {thresholds && <p className="provenance">A threshold such as “10% or more” is the least the share can be, not an exact figure.</p>}
    {(view.latest || view.others.length > 0) && <div className="dock-actions">
      <Button variant="outline" size="sm" onClick={download}>Download CSV</Button></div>}
  </section>;
}
