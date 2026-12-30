import { day } from "../data";
import { byMetric, exposureCsv, exposureView, needsWording, splitQuote, type ExposureRow, type ExposureView, type Metric } from "../exposure";
import { usePanel } from "../panels";
import type { SceneNode } from "../types";
import type { Viewer } from "../viewer";
import { filingLink, nodeName, openRelationship, ResultScope } from "./panel-parts";
import { Button } from "./ui/button";
import { KeptDetails } from "./ui/kept-details";

const ONE_STEP_ROWS = 3;
const possessive = (name: string) => `${name}${/s$/i.test(name) ? "’" : "’s"}`;
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const METRIC_TITLE: Record<Metric, string> = { revenue: "Revenue", receivables: "Receivables", purchases: "Purchases", other: "Other measures" };
type Side = "own" | "others";
const isoOf = (time: number) => new Date(time).toISOString().slice(0, 10);

function companyExposure(viewer: Viewer, id: string): ExposureView {
  const { data, ui } = viewer;
  return exposureView(id, viewer.scene.adjacency.get(id) || [], data.claims, viewer.claimTime, data.unnamed || [],
    (doc) => Date.parse(data.documents[doc]?.available_at ?? ""), (other) => nodeName(viewer, other),
    { start: ui.from === null ? null : Date.parse(data.snapshots[ui.from].cutoff), cutoff: Date.parse(viewer.snapshot().cutoff) });
}

/** One stated share, which opens to its quote. `reporter` is the filer, and `role` says what it calls the other party. */
function ExposureFigure({ viewer, node, row, slot, reporter, role }: {
  viewer: Viewer; node: SceneNode; row: ExposureRow; slot: string; reporter: string; role: string;
}) {
  const { figure } = row, date = isoOf(row.time);
  const doc = viewer.data.documents[row.document];
  const url = filingLink(doc?.url), source = `${reporter} ${doc?.form || "SEC filing"}`;
  const edge = row.claim === null ? undefined
    : (viewer.scene.adjacency.get(node.id) || []).find((link) => link.range.includes(row.claim!));
  // Some of these are a whole group, such as every customer abroad, so the name must not suggest one company.
  const name = row.nameless ? "Not named in filing" : row.label;
  const wording = needsWording(figure), quoted = splitQuote(row.quote, figure);
  return <li className={`exposure-row${figure.bounded ? " bounded" : ""}`}>
    <KeptDetails viewer={viewer} slot={slot} className="exposure-details">
      <summary>
        <span className="exposure-name">{name}</span>
        <span className="exposure-share">{sentence(figure.amount)}</span>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
        {wording && <span className="exposure-wording">{`Recorded as “${figure.text}”`}</span>}
      </summary>
      <div className="exposure-evidence">
        {row.quote && <blockquote>“{quoted ? <>{quoted[0]}<b>{quoted[1]}</b>{quoted[2]}</> : row.quote}”</blockquote>}
        {!quoted && !wording && <p>{`Recorded as “${figure.text}”`}</p>}
        <p>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{source} ↗</a> : source}
          , filed <time dateTime={date}>{day(date)}</time>, {role}</p>
        {row.also?.length ? <p>{`The same filing also states ${row.also.map((value) => `${value}%`).join(", ")}`}</p> : null}
        {row.repeats?.length ? <p title={`The same share, stated without a name:\n${row.repeats.map((text) => `“${text}”`).join("\n")}`}>
          {`Stated ${row.repeats.length + 1} times`}</p> : null}
        {edge && <button type="button" className="text-toggle" aria-label={`View relationship with ${name}`}
          onClick={() => openRelationship(viewer, edge, node.id, row.claim)}>View relationship</button>}
      </div>
    </KeptDetails>
  </li>;
}

/** Shares grouped by what they are a share of. On the company's own side it is the reporter; otherwise each row's filer is. */
function ExposureGroups({ viewer, node, rows, side, slot }: {
  viewer: Viewer; node: SceneNode; rows: ExposureRow[]; side: Side; slot: string;
}) {
  const owner = side === "own" ? possessive(node.label) : "each company’s own";
  return byMetric(rows).map(([metric, group]) => <section className="exposure-group" key={metric}>
    <header><h3>{METRIC_TITLE[metric]}</h3>
      <span>{metric === "other" ? "Shares of different or unstated totals" : `Share of ${owner} ${metric}`}</span></header>
    <ul className="exposure-list">{group.map((row) => {
      const id = `${row.document}:${row.claim ?? row.label}:${metric}`;
      return <ExposureFigure key={id} slot={`${slot}.${id}`} viewer={viewer} node={node} row={row}
        reporter={side === "own" ? node.label : row.label}
        role={side === "own" ? sentence(row.role) : `calls ${node.label} a ${row.role}`} />;
    })}</ul>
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
    <ExposureGroups viewer={viewer} node={node} rows={view.latest.rows} side="own" slot="inspector.exposure-latest" />
    {view.earlier.length > 0 && <KeptDetails viewer={viewer} slot="inspector.earlier-figures" className="earlier">
      <summary>{`Earlier figures (${view.earlier.length})`}</summary>
      <p>Counterparties with no figure in the latest filing.</p>
      <ExposureGroups viewer={viewer} node={node} rows={view.earlier} side="own" slot="inspector.exposure-earlier" />
    </KeptDetails>}
    {counterparties.length > 0 && <KeptDetails viewer={viewer} slot="inspector.counterparty-exposures" className="earlier">
      <summary>{`Counterparties’ own exposures (${counterparties.length})`}</summary>
      <p>{`The largest shares each counterparty reports for itself. They cannot be multiplied by ${node.label}’s figures.`}</p>
      {counterparties.map(({ other, rows }) => <section className="connection-group" key={other.id}>
        <h3>{`Reported by ${other.label}`}</h3>
        <ExposureGroups viewer={viewer} node={other} rows={rows} side="own" slot={`inspector.exposure-of.${other.id}`} />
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
  return <section className="note-body exposure-panel">
    <h2>Stated exposure</h2>
    <ResultScope viewer={viewer} nodeId={node.id} types={["supplies_to"]} />
    <div className="changes-controls" role="group" aria-label="Whose exposure">
      {sides.map(([value, label, count]) => <Button key={value} variant="ghost" size="sm" aria-pressed={side === value}
        onClick={() => setSide(value)}>{`${label} (${count})`}</Button>)}
    </div>
    {side === "own" ? <OwnExposure viewer={viewer} node={node} view={view} />
      : view.others.length ? <ExposureGroups viewer={viewer} node={node} rows={view.others} side="others" slot="inspector.exposure-others" /> : <p>{`No counterparty states a share for ${node.label} in the links and period shown.`}</p>}
    {(view.latest || view.others.length > 0) && <div className="dock-actions">
      <Button variant="outline" size="sm" onClick={download}>Download CSV</Button></div>}
  </section>;
}
