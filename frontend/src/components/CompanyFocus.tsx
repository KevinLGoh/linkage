import { useEffect, useId, useMemo, useState, type KeyboardEvent } from "react";
import { DIRECTED, staleMeaning, statusesText, statusLabel, TYPE_LABEL } from "../data";
import { namedByLabel, namesLabel, namingView } from "../naming";
import { usePanel } from "../panels";
import { companyPairs, type CompanyPair } from "../relationship-view";
import { useViewer, type Viewer } from "../viewer";
import { plural } from "./panel-parts";
import { KeptDetails } from "./ui/kept-details";
import { Button } from "./ui/button";

const status = (pair: CompanyPair) => pair.statuses.length === 1 ? pair.statuses[0] : "mixed";
const statusOrder = (pair: CompanyPair) => pair.statuses.includes("active") ? 0 : pair.statuses.includes("stale") ? 1 : 2;
const statements = (count: number) => `${count} filing ${count === 1 ? "statement" : "statements"}`;
const kind = (type: string) => type === "competes_with" ? "Competitors" : type === "partners_with" ? "Partners" : "Connections";
const otherCompany = (pair: CompanyPair, company: string) => pair.source === company ? pair.target : pair.source;
const PORTRAIT_FOCUS = "(max-width: 760px) and (orientation: portrait)";

function usePairSelection(viewer: Viewer, pairs: Map<string, CompanyPair>) {
  const [choice, setChoice] = usePanel<string | undefined>(viewer, "focus.pair", undefined);
  const options = choice ? pairs.get(choice) : undefined;
  const active = viewer.ui.pinned?.kind === "edge" ? viewer.ui.pinned.data.id : undefined;
  const isPicked = (pair: CompanyPair) => options === pair || pair.edges.some((edge) => edge.id === active);
  const open = (pair: CompanyPair, company: string) => {
    if (pair.edges.length > 1) setChoice(choice === pair.key ? undefined : pair.key);
    else { viewer.select({ kind: "edge", data: pair.edges[0] }, company); setChoice(undefined, false); }
  };
  return { options, isPicked, open, close: () => setChoice(undefined) };
}

function PairEvidence({ pair, viewer, company, onClose }: { pair: CompanyPair; viewer: Viewer; company: string; onClose(): void }) {
  return <section className="pair-evidence" aria-label="Filing evidence for this pair">
    <div><strong>{viewer.label(pair.source)} and {viewer.label(pair.target)}</strong>
      <Button variant="ghost" size="sm" onClick={onClose}>Close</Button></div>
    <ul>{pair.edges.map((edge) => <li key={edge.id}>
      <Button variant="outline" size="sm" onClick={() => viewer.select({ kind: "edge", data: edge }, company)}>
        <span>{DIRECTED.has(edge.type) ? viewer.label(edge.source) : `Filed by ${viewer.label(edge.source)}`}</span>
        <small>{statusLabel(edge.status)}, {statements(edge.range.length)}</small>
      </Button>
    </li>)}</ul>
  </section>;
}

interface ConnectionGroup { title: string; pairs: CompanyPair[] }

function PortraitConnections({ groups, viewer, company, type, selection }: {
  type: string; groups: ConnectionGroup[]; viewer: Viewer; company: string; selection: ReturnType<typeof usePairSelection>;
}) {
  const id = useId();
  const [tab] = usePanel<{ index: number; edgeId?: number } | undefined>(viewer, `focus.side:${type}`, undefined);
  const edgeId = viewer.ui.pinned?.kind === "edge" ? viewer.ui.pinned.data.id : undefined;
  const selectedGroup = groups.findIndex((group) => group.pairs.some((pair) => pair.edges.some((edge) => edge.id === edgeId)));
  const active = tab && tab.edgeId === edgeId ? tab.index : selectedGroup >= 0 ? selectedGroup : groups.findIndex((group) => group.pairs.length);
  const hasTabs = groups.length > 1;
  const tabId = (index: number) => `${id}-side-${index}`;
  const panelId = (index: number) => `${id}-connections-${index}`;
  const changeTab = (index: number) => {
    if (index === active) return;
    viewer.setPanels({ "focus.pair": undefined, [`focus.side:${type}`]: { index, edgeId } });
  };
  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.metaKey || event.ctrlKey) return;
    const next = { ArrowLeft: (active + groups.length - 1) % groups.length, ArrowRight: (active + 1) % groups.length,
      Home: 0, End: groups.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    event.stopPropagation();
    changeTab(next);
    document.getElementById(tabId(next))?.focus();
  };
  const companyLabel = viewer.label(company);

  return <div className="focus-portrait">
    {hasTabs && <div className="focus-side-tabs" role="tablist" aria-label="Connection direction" onKeyDown={onTabKey}>
      {groups.map(({ title, pairs }, index) => <Button key={title} variant="ghost" role="tab" id={tabId(index)}
        tabIndex={active === index ? 0 : -1} aria-selected={active === index} aria-controls={panelId(index)} onClick={() => changeTab(index)}>
        {title} <span>{pairs.length}</span>
      </Button>)}
    </div>}
    {groups.map(({ title, pairs }, index) => <section key={title} id={panelId(index)} className="focus-side-panel"
      role={hasTabs ? "tabpanel" : undefined} aria-labelledby={hasTabs ? tabId(index) : `${id}-heading`}
      hidden={index !== active} tabIndex={pairs.length ? undefined : 0}>
      {index === active && <>
        <div className="focus-side-heading"><h3 id={`${id}-heading`}>{title}</h3>
          {hasTabs && <p>{index === 0 ? title : companyLabel} <span aria-hidden="true">→</span>
            <span className="visually-hidden"> to </span> {index === 0 ? companyLabel : title}</p>}</div>
        {pairs.length ? <ul className="focus-side-rows">{pairs.map((pair) => <li key={pair.key}>
          <Button variant="outline" className="focus-side-row" data-status={status(pair)} aria-pressed={selection.isPicked(pair)}
            aria-expanded={pair.edges.length > 1 ? selection.options === pair : undefined} onClick={() => selection.open(pair, company)}>
            <span className="focus-side-company">{viewer.label(otherCompany(pair, company))}</span>
            <small>{pair.statuses.map(statusLabel).join(" and ")}</small><span className="focus-side-arrow" aria-hidden="true">›</span>
          </Button>
          {selection.options === pair && <PairEvidence pair={pair} viewer={viewer} company={company} onClose={selection.close} />}
        </li>)}</ul> : <p className="relation-empty">No {title.toLowerCase()} match the current filters and period.</p>}
      </>}
    </section>)}
  </div>;
}

/** The focused type's links split by whose filing states them; a row opens the pair's evidence, as the other lists do. */
function FocusNaming({ viewer, company, type, pairs, selection }: {
  viewer: Viewer; company: string; type: string; pairs: CompanyPair[]; selection: ReturnType<typeof usePairSelection>;
}) {
  const { scene, data } = viewer;
  const view = namingView(company, scene.edges.filter((edge) => edge.type === type), data.claims,
    (id) => scene.byId.get(id)?.kind === "issuer", (id) => viewer.label(id));
  if (!view.names.length && !view.namedBy.length) return null;
  const pairWith = new Map(pairs.map((pair) => [otherCompany(pair, company), pair]));
  const name = viewer.label(company);
  const sides = [
    { title: "Names", rows: view.names, describe: namesLabel, note: (other: string) => `${other} has filings here but does not name ${name} back.` },
    { title: "Named by", rows: view.namedBy, describe: namedByLabel, note: (other: string) => `${name} does not name ${other} back.` },
  ].filter((side) => side.rows.length);
  return <KeptDetails viewer={viewer} slot="focus.naming" className="focus-connections focus-naming">
    <summary>Names {view.names.length}, named by {view.namedBy.length}</summary>
    <div>{sides.map((side) => <section key={side.title}>
      <h3>{side.title}</h3><ul>{side.rows.map((row) => {
        const pair = pairWith.get(row.other), other = viewer.label(row.other);
        return <li key={row.other}>
          <Button variant="ghost" size="sm" disabled={!pair} aria-pressed={pair ? selection.isPicked(pair) : undefined}
            onClick={() => pair && selection.open(pair, company)}>
            <span>{other}</span>
            <small>{row.oneSided && <b className="form-tag" title={side.note(other)}>One-sided</b>}
              {`${side.describe(row)} (${statements(row.statements)})`}</small>
          </Button>
        </li>;
      })}</ul></section>)}</div>
  </KeptDetails>;
}

interface Point { pair: CompanyPair; id: string; x: number; y: number; side: "left" | "right" | "centre" }
const PLOT_LIMIT = 12;
const FLOW_LIMIT = PLOT_LIMIT / 2;
const KEY_STATUSES = [
  { status: "active", label: "Active", line: "Solid line" },
  { status: "stale", label: statusLabel("stale"), line: "Dashed line" },
  { status: "other", label: "Other statuses", line: "Dotted line" },
];

export function CompanyFocus({ viewer, onPick }: { viewer: Viewer; onPick(): void }) {
  const { ui, scene, focusRelationshipType } = useViewer(viewer);
  const type = focusRelationshipType ?? "";
  const pairs = useMemo(() => companyPairs(scene.edges, type), [scene, type]);
  const selection = usePairSelection(viewer, pairs);
  const [portrait, setPortrait] = useState(() => window.matchMedia(PORTRAIT_FOCUS).matches);
  useEffect(() => {
    const media = window.matchMedia(PORTRAIT_FOCUS);
    const update = () => setPortrait(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, []);
  const company = ui.focus!.id;
  // Current links come first, so the diagram never leaves one out for a link no recent filing confirms.
  const all = [...pairs.values()].sort((a, b) => statusOrder(a) - statusOrder(b) || b.statements - a.statements || a.key.localeCompare(b.key));
  const directed = DIRECTED.has(type);
  const incoming = all.filter((pair) => pair.target === company);
  const outgoing = all.filter((pair) => pair.source === company);
  const groups = directed ? [
    { title: type === "owns" ? "Parents" : "Suppliers", pairs: incoming },
    { title: type === "owns" ? "Subsidiaries" : "Customers", pairs: outgoing },
  ] : [{ title: kind(type), pairs: all }];
  const recent = all.filter((pair) => pair.statuses.includes("active")).length;
  const unconfirmed = all.filter((pair) => statusOrder(pair) === 1).length;
  const others = all.length - recent - unconfirmed;
  const breakdown = [`${recent} active`, unconfirmed && `${unconfirmed} not confirmed recently`, others && `${others} with another status`]
    .filter(Boolean).join(", ");
  const otherTypes = [...new Set((viewer.scene.adjacency.get(company) ?? []).map((edge) => edge.type))].filter((other) => other !== type);
  const [allOpen, setAllOpen] = usePanel(viewer, "focus.all", false);
  const other = (pair: CompanyPair) => otherCompany(pair, company);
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
      {all.length > 0 && <>
        <p>{groups.map((group) => plural(group.pairs.length, group.title.toLowerCase().slice(0, -1))).join(" and ")}
          {ui.from !== null && ` in filings from ${viewer.rangeLabel()}`}: {breakdown}</p>
        {unconfirmed > 0 && <p className="relation-note">{staleMeaning(viewer.data.stale_after_days)}</p>}</>}</div>
      <div className="relation-actions">{all.length > 0 && !portrait && <Button variant="outline" size="sm" aria-expanded={allOpen}
          onClick={() => {
            setAllOpen(!allOpen);
            if (!allOpen) requestAnimationFrame(() => document.getElementById("all-connections")?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
          }}>{allOpen ? "Hide list" : `List all ${all.length}`}</Button>}
        <Button variant="outline" size="sm" onClick={onPick}>Change company</Button>
        <Button variant="ghost" size="sm" disabled={!viewer.canExpand()} onClick={() => viewer.expand()}>Expand neighbours</Button></div>
    </div>
    {!all.length ? <div className="relation-empty"><p>{viewer.scene.byId.has(company)
      ? `No “${TYPE_LABEL[type] || type}” links match the filters and period.`
      : viewer.reach(company) === "period" ? `No filing names this company in ${viewer.rangeLabel()}.`
      : "The current filters hide this company’s links."}</p>
      {otherTypes.map((other) => <Button key={other} variant="outline" size="sm" onClick={() => viewer.setLayoutType(other)}>
        Show “{TYPE_LABEL[other] || other}”</Button>)}
      {!viewer.scene.byId.has(company) && <Button variant="outline" size="sm" onClick={() => viewer.showCompany(company)}>
        Change the view to show {viewer.label(company)}</Button>}</div>
      : portrait ? <PortraitConnections key={JSON.stringify([company, type])} groups={groups} viewer={viewer} company={company} type={type} selection={selection} /> : <>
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
          <span className="focus-centre" title={viewer.label(company)}><span>{viewer.label(company)}</span></span>
          {points.map(({ pair, id, x, y, side }) => <Button key={`${pair.key}:${side}`} variant="outline" size="sm" className={`focus-company ${side}`}
            style={{ left: `${x}%`, top: `${y}%` }} title={viewer.label(id)} aria-label={`${viewer.label(id)}, ${statusesText(pair.statuses)}, ${statements(pair.statements)}`}
            aria-pressed={selection.isPicked(pair)} onClick={() => selection.open(pair, company)}><span>{viewer.label(id)}</span></Button>)}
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
      <div id="all-connections"><KeptDetails viewer={viewer} slot="focus.all" className="focus-connections"><summary>All connections ({all.length})</summary>
        <div>{groups.filter((group) => group.pairs.length).map((group) => <section key={group.title}>
          <h3>{group.title}</h3><ul>{group.pairs.map((pair) => <li key={pair.key}>
            <Button variant="ghost" size="sm" aria-pressed={selection.isPicked(pair)} onClick={() => selection.open(pair, company)}>
              <span>{viewer.label(other(pair))}</span><small>{statusesText(pair.statuses)}, {statements(pair.statements)}</small>
            </Button>
          </li>)}</ul>
        </section>)}</div>
      </KeptDetails></div>
    </>}
    {all.length > 0 && <FocusNaming viewer={viewer} company={company} type={type} pairs={all} selection={selection} />}
  </section>;
}

