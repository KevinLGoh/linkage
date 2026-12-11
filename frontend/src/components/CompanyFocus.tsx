import { useMemo, useState } from "react";
import { DIRECTED, TYPE_LABEL } from "../data";
import { companyPairs, type CompanyPair } from "../relationship-view";
import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";
import { Select } from "./ui/select";

function useRelationship(viewer: Viewer) {
  const { ui, scene } = useViewer(viewer);
  const types = viewer.data.types.filter((type) => ui.types.has(type));
  const type = ui.layoutType && ui.types.has(ui.layoutType) ? ui.layoutType : types[0];
  const pairs = useMemo(() => companyPairs(scene.edges, type), [scene, type]);
  const selector = types.length > 1 && <Select aria-label="Relationship in this layout" value={type}
    onChange={(event) => viewer.setLayoutType(event.currentTarget.value)}>
    {types.map((item) => <option key={item} value={item}>{TYPE_LABEL[item] || item}</option>)}
  </Select>;
  return { type, pairs, selector };
}

const status = (pair: CompanyPair) => pair.statuses.length === 1 ? pair.statuses[0] : "mixed";
const statements = (count: number) => `${count} filing ${count === 1 ? "statement" : "statements"}`;
const kind = (type: string) => type === "competes_with" ? "Competitors" : type === "partners_with" ? "Partners" : "Connections";

function usePairSelection(viewer: Viewer, pairs: Map<string, CompanyPair>) {
  const [choice, setChoice] = useState<string>();
  const options = choice ? pairs.get(choice) : undefined;
  const active = viewer.ui.pinned?.kind === "edge" ? viewer.ui.pinned.data.id : undefined;
  const isPicked = (pair: CompanyPair) => options === pair || pair.edges.some((edge) => edge.id === active);
  const open = (pair: CompanyPair, company: string) => {
    if (pair.edges.length > 1) setChoice(choice === pair.key ? undefined : pair.key);
    else { setChoice(undefined); viewer.select({ kind: "edge", data: pair.edges[0] }, company); }
  };
  return { options, isPicked, open, close: () => setChoice(undefined) };
}

function PairEvidence({ pair, viewer, company, onClose }: { pair: CompanyPair; viewer: Viewer; company: string; onClose(): void }) {
  return <section className="pair-evidence" aria-label="Filing evidence for this pair">
    <div><strong>{viewer.label(pair.source)} · {viewer.label(pair.target)}</strong>
      <Button variant="ghost" size="sm" onClick={onClose}>Close</Button></div>
    <ul>{pair.edges.map((edge) => <li key={edge.id}>
      <Button variant="outline" size="sm" onClick={() => viewer.select({ kind: "edge", data: edge }, company)}>
        <span>{DIRECTED.has(edge.type) ? viewer.label(edge.source) : `Filed by ${viewer.label(edge.source)}`}</span>
        <small>{edge.status} · {statements(edge.range.length)}</small>
      </Button>
    </li>)}</ul>
  </section>;
}

interface Point { pair: CompanyPair; id: string; x: number; y: number; side: "left" | "right" | "centre" }
const PLOT_LIMIT = 12;
const FLOW_LIMIT = PLOT_LIMIT / 2;
const KEY_STATUSES = [
  { status: "active", label: "Active", line: "Solid line" },
  { status: "stale", label: "Stale", line: "Dashed line" },
  { status: "other", label: "Other statuses", line: "Dotted line" },
];

export function CompanyFocus({ viewer, onPick }: { viewer: Viewer; onPick(): void }) {
  const { ui } = useViewer(viewer);
  const { type, pairs, selector } = useRelationship(viewer);
  const selection = usePairSelection(viewer, pairs);
  const company = ui.focus!.id;
  const all = [...pairs.values()].sort((a, b) => b.statements - a.statements || a.key.localeCompare(b.key));
  const directed = DIRECTED.has(type);
  const incoming = all.filter((pair) => pair.target === company);
  const outgoing = all.filter((pair) => pair.source === company);
  const groups = directed ? [
    { title: type === "owns" ? "Parents" : "Suppliers", pairs: incoming },
    { title: type === "owns" ? "Subsidiaries" : "Customers", pairs: outgoing },
  ] : [{ title: kind(type), pairs: all }];
  const other = (pair: CompanyPair) => pair.source === company ? pair.target : pair.source;
  const radial = all.slice(0, PLOT_LIMIT).map((pair, index, visible): Point => {
    const angle = (index / visible.length - .25) * 2 * Math.PI;
    const side = Math.cos(angle);
    return { pair, id: other(pair), x: 50 + 27 * side, y: 50 + 32 * Math.sin(angle),
      side: Math.abs(side) < .22 ? "centre" : side > 0 ? "right" : "left" };
  });
  const flow = (list: CompanyPair[], side: "left" | "right"): Point[] => list.slice(0, FLOW_LIMIT)
    .map((pair, index, visible) => ({ pair, id: other(pair), x: side === "left" ? 15 : 85,
      y: visible.length === 1 ? 50 : 16 + (68 * index) / (visible.length - 1), side }));
  const points = directed ? [...flow(incoming, "left"), ...flow(outgoing, "right")] : radial;
  const accent = type === "competes_with" ? "competition" : type === "partners_with" ? "partnership" : "supply";
  return <section className={`focus-view ${accent}`} aria-label="Company focus">
    <div className="relation-heading"><div><h2>{viewer.label(company)}</h2>
      {all.length > 0 && <p>{groups.map((group) => `${group.pairs.length} ${group.title.toLowerCase()}`).join(" · ")}</p>}</div>
      <div className="relation-actions">{selector}<Button variant="outline" size="sm" onClick={onPick}>Change company</Button>
        <Button variant="ghost" size="sm" disabled={!viewer.canExpand()} onClick={() => viewer.expand()}>Expand neighbours</Button></div>
    </div>
    {!all.length ? <p className="relation-empty">No links for this company match the selected relationships, filters and period.</p> : <>
      {selection.options && <PairEvidence pair={selection.options} viewer={viewer} company={company} onClose={selection.close} />}
      <div className="relation-scroll" tabIndex={0} aria-label="Connection diagram">
        <div className={`focus-plot ${directed ? "focus-flow" : "focus-radial"}`}>
          {directed && <div className="flow-labels" aria-hidden="true"><span>{groups[0].title}</span><span>{groups[1].title}</span></div>}
          <svg className="focus-wires" viewBox="0 0 1000 360" preserveAspectRatio="none" aria-hidden="true">
            {points.map(({ pair, x, y, side }, index) => {
              const endY = y * 3.6;
              const curveY = 180 + (endY - 180) * .17 + (endY === 180 ? index % 2 : 0);
              const path = !directed ? `M 500 180 L ${x * 10} ${endY}` : side === "left"
                ? `M 255 ${endY} C 330 ${endY}, 349 ${curveY}, 426 ${curveY}`
                : `M 570 ${curveY} C 650 ${curveY}, 664 ${endY}, 742 ${endY}`;
              const arrowX = side === "left" ? 426 : 742;
              const arrowY = side === "left" ? curveY : endY;
              return <g key={`${pair.key}:${side}`} data-status={status(pair)} data-picked={selection.isPicked(pair)}>
                <path d={path} />{directed && <path className="focus-arrow" d={`M ${arrowX - 8} ${arrowY - 4} L ${arrowX} ${arrowY} L ${arrowX - 8} ${arrowY + 4}`} />}
              </g>;
            })}
          </svg>
          <span className="focus-centre" title={viewer.label(company)}>{viewer.scene.byId.get(company)?.ticker || viewer.label(company)}</span>
          {points.map(({ pair, id, x, y, side }) => <Button key={`${pair.key}:${side}`} variant="outline" size="sm" className={`focus-company ${side}`}
            style={{ left: `${x}%`, top: `${y}%` }} title={viewer.label(id)} aria-label={`${viewer.label(id)}, ${pair.statuses.join(" and ")}, ${statements(pair.statements)}`}
            aria-pressed={selection.isPicked(pair)} onClick={() => selection.open(pair, company)}>{viewer.label(id)}</Button>)}
        </div>
      </div>
      <div className="focus-key">
        <ul className="focus-key-statuses" aria-label="Connection statuses">
          {KEY_STATUSES.map(({ status, label, line }) => <li key={status}>
            <svg data-status={status} viewBox="0 0 27 12" role="img" aria-label={line}><path d="M0 6H27" /></svg>
            {label}
          </li>)}
        </ul>
        {directed && <span className="focus-key-direction">
          {type === "owns" ? "Owner" : "Supplier"}
          <svg viewBox="0 0 20 12" aria-hidden="true"><path d="M0 6H19M14 3L19 6L14 9" /></svg>
          <span className="visually-hidden"> to </span>
          {type === "owns" ? "Subsidiary" : "Customer"}
        </span>}
        {points.length < all.length && <span className="focus-key-count">{points.length} of {all.length} links drawn</span>}
      </div>
      <details className="focus-connections"><summary>All connections ({all.length})</summary>
        <div>{groups.filter((group) => group.pairs.length).map((group) => <section key={group.title}>
          <h3>{group.title}</h3><ul>{group.pairs.map((pair) => <li key={pair.key}>
            <Button variant="ghost" size="sm" aria-pressed={selection.isPicked(pair)} onClick={() => selection.open(pair, company)}>
              <span>{viewer.label(other(pair))}</span><small>{pair.statuses.join(" and ")} · {statements(pair.statements)}</small>
            </Button>
          </li>)}</ul>
        </section>)}</div>
      </details>
    </>}
  </section>;
}

