import { Fragment, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import type { CompanyLibrary } from "../company-library";
import { claimKindLabel, claimMethodLabel, clamp, colourOf, companyInitials, companyLogo, day, DIRECTED, filedCompanyDetails, staleMeaning, statusesText, TYPE_LABEL } from "../data";
import type { FilingDocument, RangedEdge, SceneNode, Unnamed } from "../types";
import { namedByLabel, namesLabel, namingView, sentence, type Naming, type NamingView } from "../naming";
import { ownedBy } from "../owners";
import { usePanel } from "../panels";
import { COMPACT_LAYOUT, useViewer, type Viewer } from "../viewer";
import { KeptDetails } from "./ui/kept-details";
import { ChangesPanel } from "./ChangesPanel";
import { CommunityPanel, CompanyCommunity, RelationshipCommunity } from "./CommunityPanel";
import { CompanyActions } from "./CompanyLibrary";
import { ExposurePanel } from "./ExposurePanel";
import { companies, filingLink, groupOf, groupTitle, nodeName, plural } from "./panel-parts";
import { Timeline } from "./Timeline";
import { Button } from "./ui/button";
import { Card } from "./ui/card";
import { StatusBadge } from "./ui/status-badge";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

const tabs = ["Summary", "Connections", "Changes", "Exposure", "Evidence", "Community"] as const;
type Tab = typeof tabs[number];
type DockSize = "collapsed" | "standard" | "expanded";
const dockHeight = (size: Exclude<DockSize, "collapsed">, viewportHeight: number) => {
  if (window.matchMedia(COMPACT_LAYOUT).matches) {
    const taken = [".topbar", ".dock-bottom"].reduce((sum, part) => sum + (document.querySelector<HTMLElement>(part)?.offsetHeight ?? 0), 0);
    const full = Math.max(0, viewportHeight - taken);
    return size === "standard" ? Math.min(clamp(viewportHeight * .38, 180, 340), full) : full;
  }
  const available = Math.max(0, viewportHeight - (size === "standard" ? 300 : 290) - 51);
  const preferred = size === "standard"
    ? clamp(viewportHeight * .38, 220, 440)
    : clamp(viewportHeight * .62, 420, 720);
  return Math.min(preferred, available);
};
const iconPaths = {
  Summary: "M5 3h7l4 4v10H5zM12 3v5h4M8 11h5m-5 3h5",
  Connections: "M10 7v4m-5 2 5-2 5 2M7.5 5a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0ZM2.5 15a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0Zm10 0a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0Z",
  Changes: "M4 4v12h12M7 13l3-3 2 2 4-5",
  Exposure: "M10 3a7 7 0 1 0 7 7h-7zM12 2v6h6a6 6 0 0 0-6-6Z",
  Evidence: "M4 3h8l4 4v10H4zM12 3v5h4M7 11h6m-6 3h4",
  Community: "M12 7a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0ZM5 16v-1a4.5 4.5 0 0 1 9 0v1m1-11a2.5 2.5 0 0 1 0 4.5m1 2a4 4 0 0 1 2 3.5v1",
};
const DockIcon = ({ name }: { name: Tab }) => <svg className="dock-icon" viewBox="0 0 20 20" aria-hidden="true"><path d={iconPaths[name]} /></svg>;
function CompanyMark({ node, logo }: { node: SceneNode; logo?: string }) {
  const [failed, setFailed] = useState(false);
  return <span className="company-mark" aria-hidden="true" style={{ "--company-colour": colourOf(node) } as CSSProperties}>
    {logo && !failed ? <img src={logo} alt="" onError={() => setFailed(true)} /> : companyInitials(node.label)}
  </span>;
}
/** A company the selected one links to: its name opens the company, the rest opens the relationship and its evidence. */
function LinkRow({ viewer, edge, otherId, originId }: { viewer: Viewer; edge: RangedEdge; otherId: string; originId: string }) {
  const count = viewer.ui.from === null ? plural(edge.evidence_count, "statement") : `${plural(edge.range.length, "statement")} in ${viewer.rangeLabel()}`;
  const name = nodeName(viewer, otherId);
  return (
    <li className="link-row"><button type="button" className="company-link" title={`Select ${name}`} onClick={() => viewer.selectCompany(otherId)}>
      <span className="name">{name}</span></button>
      <button type="button" className="evidence-link" aria-label={`Relationship with ${name}: ${statusesText([edge.status])}, ${count}`}
        onClick={() => viewer.pin({ kind: "edge", data: edge }, originId)}>
        <StatusBadge status={edge.status} /><span className="count">{count}</span><span aria-hidden="true">›</span></button></li>
  );
}

function UnnamedSection({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  // As with evidence: filed by the cutoff shown, and in a year range not before its start.
  const cutoff = Date.parse(viewer.snapshot().cutoff);
  const from = viewer.ui.from === null ? null : Date.parse(viewer.data.snapshots[viewer.ui.from].cutoff);
  const filed = (u: Unnamed) => Date.parse(viewer.data.documents[u.document_id]?.available_at || "");
  const seen = (viewer.data.unnamed || []).filter((u) => u.issuer === node.id && filed(u) <= cutoff && (from === null || filed(u) >= from));
  if (!seen.length) return null;
  const newestFirst = [...seen].sort((x, y) => y.document_id.localeCompare(x.document_id) || x.label.localeCompare(y.label));
  return (
    <>
      <h2>Unnamed counterparties<small>{String(seen.length)}</small></h2>
      <p>These relationships were reported without company names, so they are not drawn on the graph.</p>
      <ul className="link-list">{newestFirst.map((u, i) => (
        <li key={i}><b>{u.label}</b> <small>{`${u.role}, ${u.document_id}${u.exposure ? `, ${u.exposure}` : ""}`}</small></li>))}</ul>
    </>
  );
}

const SHOWN_NAMINGS = 6;

function NamingList({ viewer, title, rows, describe, oneSidedTitle }: {
  viewer: Viewer; title: string; rows: Naming[]; describe(row: Naming): string; oneSidedTitle(name: string): string;
}) {
  const [all, setAll] = usePanel(viewer, `inspector.naming:${title}`, false);
  if (!rows.length) return null;
  const shown = all ? rows : rows.slice(0, SHOWN_NAMINGS);
  return <section className="connection-group naming-group">
    <h3>{title}<small>{rows.length}</small></h3>
    <ul className="link-list">{shown.map((row) => {
      const name = nodeName(viewer, row.other);
      return <li key={row.other}><button type="button" title={`Select ${name}`} onClick={() => viewer.selectCompany(row.other)}>
        <span className="name">{name}</span>
        {row.oneSided && <span className="form-tag" title={oneSidedTitle(name)}>One-sided</span>}
        <span className="count">{`${describe(row)} (${plural(row.statements, "statement")})`}</span></button></li>;
    })}</ul>
    {rows.length > SHOWN_NAMINGS && <button type="button" className="text-toggle" aria-expanded={all} onClick={() => setAll(!all)}>
      {all ? "Show fewer" : `Show all ${rows.length}`}</button>}
  </section>;
}

/** Who the company's own filings name, and whose filings name it: direct and indirect information side by side. */
function NamingSection({ viewer, node, view }: { viewer: Viewer; node: SceneNode; view: NamingView }) {
  const withFilings = view.names.filter((row) => viewer.scene.byId.get(row.other)?.kind === "issuer").length;
  return <>
    <h2>Names and named by</h2>
    <p>{node.kind === "issuer"
      ? `Companies ${node.label}’s own filings name, and companies whose filings name ${sentence(node.label)} Ownership is left out.`
      : `${node.label} has no filings in the graph, so every link here comes from other companies’ filings.`}</p>
    {view.names.length > 0 && <p className="provenance">
      {`${withFilings} of ${view.names.length} named companies have filings of their own here, so only they can name ${node.label} back.`}</p>}
    <div className="naming-columns">
      <NamingList viewer={viewer} title="Names" rows={view.names} describe={namesLabel}
        oneSidedTitle={(name) => `${name} has filings here but does not name ${node.label} back in the links shown.`} />
      <NamingList viewer={viewer} title="Named by" rows={view.namedBy}
        describe={namedByLabel}
        oneSidedTitle={(name) => `${node.label} does not name ${name} back in the links shown.`} />
    </div>
    {!view.names.length && !view.namedBy.length && <p>No filing in the links shown says who named whom.</p>}
  </>;
}

/** Company names, each a button when the company is in the view. */
function CompanyLinks({ viewer, companies }: { viewer: Viewer; companies: { id?: string; name: string }[] }) {
  return companies.map(({ id, name }, i) => <Fragment key={id ?? name}>{i > 0 && "; "}
    {id && viewer.scene.byId.has(id) ? <button type="button" className="text-toggle" onClick={() => viewer.selectCompany(id)}>
      {viewer.label(id)}</button> : name}</Fragment>);
}

type Group = [string, (e: RangedEdge) => boolean, (e: RangedEdge) => string];

function NodePanel({ viewer, node, tab, onTab, library }: {
  viewer: Viewer; node: SceneNode; tab: Tab; onTab(tab: Tab): void; library: CompanyLibrary;
}) {
  const groups: Group[] = [
    ["Customers", (e) => e.type === "supplies_to" && e.source === node.id, (e) => e.target],
    ["Suppliers", (e) => e.type === "supplies_to" && e.target === node.id, (e) => e.source],
    ["Subsidiaries", (e) => e.type === "owns" && e.source === node.id, (e) => e.target],
    ["Parents", (e) => e.type === "owns" && e.target === node.id, (e) => e.source],
    ["Competitors", (e) => e.type === "competes_with", (e) => (e.source === node.id ? e.target : e.source)],
    ["Partners", (e) => e.type === "partners_with", (e) => (e.source === node.id ? e.target : e.source)],
  ];
  const mine = viewer.scene.adjacency.get(node.id) || [];
  const naming = namingView(node.id, mine, viewer.data.claims, (id) => viewer.scene.byId.get(id)?.kind === "issuer",
    (id) => nodeName(viewer, id));
  const connections = groups.flatMap(([title, test, other]) => {
    const list = mine.filter(test)
      .sort((x, y) => Number(y.status === "active") - Number(x.status === "active") || y.range.length - x.range.length || nodeName(viewer, other(x)).localeCompare(nodeName(viewer, other(y))));
    return list.length ? [{ title, list, other }] : [];
  });
  const snap = viewer.snapshot();
  const cik = node.cik || (node.id.startsWith("cik:") ? node.id.slice(4) : null);
  const latestFiling = mine.flatMap((edge) => edge.range).reduce<FilingDocument | undefined>((latest, id) => {
    const doc = viewer.data.documents[viewer.data.claims[String(id)]?.document_id];
    return doc && (!latest || Date.parse(doc.available_at) > Date.parse(latest.available_at)) ? doc : latest;
  }, undefined);
  const latestUrl = filingLink(latestFiling?.url);
  if (tab === "Changes") return <ChangesPanel viewer={viewer} node={node} />;
  if (tab === "Exposure") return <ExposurePanel viewer={viewer} node={node} />;
  if (tab === "Community") return <CompanyCommunity viewer={viewer} node={node} />;

  const reference = cik ? viewer.data.company_reference?.[cik] : undefined;
  const filed = cik ? filedCompanyDetails(viewer.data, cik, snap.cutoff) : undefined;
  const office = filed?.office?.profile?.office;
  const filedListings = filed?.exchange?.profile?.listings;
  const listings = filedListings ?? reference?.listings ?? [];
  const exchanges = [...new Set(listings.map(([, exchange]) => exchange.trim()).filter(Boolean))];

  const owner = viewer.data.owners?.[node.id];
  const owned = ownedBy(viewer.data, node.id);
  const succession = viewer.successionOf(node.id);

  const overview = <section className="note-body company-overview">
      <h2>Company overview</h2>
      <dl className="facts">
        <dt>Company</dt><dd>{node.label}</dd>
        {node.full_name && <><dt>Full name</dt><dd>{node.full_name}</dd></>}
        {succession && <><dt>Taken over</dt><dd><CompanyLinks viewer={viewer} companies={[succession]} /> took its place on the market in a filing of {day(succession.date)}. Links here come from before that.</dd></>}
        {node.spellings && <><dt>Also written as</dt>
          <dd>{[...node.spellings, ...(node.more_spellings ? [`${node.more_spellings} more`] : [])].join("; ")}</dd></>}
        {owner && <><dt>Current owner (GLEIF)</dt><dd><CompanyLinks viewer={viewer} companies={[owner]} /></dd></>}
        {owned.length > 0 && <><dt>Currently owns (GLEIF)</dt><dd><CompanyLinks viewer={viewer} companies={owned} /></dd></>}
        {node.ticker && <><dt>Ticker</dt><dd>{node.ticker}</dd></>}
        {cik && <><dt>CIK</dt><dd>{cik}</dd></>}
        {(office || reference?.office) && <><dt>{office ? "Headquarters" : "Business office (SEC reference)"}</dt><dd>{office || reference?.office}</dd></>}
        {exchanges.length > 0 && <><dt>{filedListings ? "Exchange" : "Exchange (SEC reference)"}</dt>
          <dd>{exchanges.join(", ")}</dd></>}
        {reference?.industry && <><dt>Industry (SEC reference)</dt><dd>{reference.industry}</dd></>}
        {(naming.names.length > 0 || naming.namedBy.length > 0) && <>
          {node.kind === "issuer" && <><dt>Names in its filings</dt><dd>{companies(naming.names.length)}</dd></>}
          <dt>Named in filings by</dt><dd>{companies(naming.namedBy.length)}</dd></>}
        {latestFiling && <><dt>Latest linked filing</dt><dd>{latestFiling.form || "SEC filing"}, {day(latestFiling.published_at)}</dd></>}
      </dl>
      <div className="dock-actions">
        {latestUrl && <a className="ui-button ui-button-sm" href={latestUrl} target="_blank" rel="noopener noreferrer">Open linked SEC filing ↗</a>}
        <CompanyActions viewer={viewer} library={library} company={{ id: node.id, name: node.label }} />
      </div>
      <p>{node.kind === "issuer" ? "This company’s annual reports are included in the graph."
        : "This company’s links come from other companies’ annual reports."}</p>
      <div className="dock-actions company-explore-actions">
        {viewer.ui.focus?.id === node.id ? <>
          <Button variant="outline" size="sm" disabled={!viewer.canExpand()} onClick={() => viewer.expand()}
            title={viewer.canExpand() ? "Reach one more link out (X)" : "Exploration reaches at most three links out"}>Expand neighbours</Button>
          <Button variant="ghost" size="sm" onClick={() => viewer.returnToFullGraph()}>Return to full graph</Button>
        </> : <Button variant="outline" size="sm" onClick={() => viewer.explore(node.id)} title="Show only this company and its links (E)">
          Explore connections</Button>}
      </div>
    </section>;
  const links = <section className="note-body">
    {tab === "Connections" && <NamingSection viewer={viewer} node={node} view={naming} />}
    {tab === "Connections" && connections.length > 0 && <h2>By relationship</h2>}
    {tab === "Summary" && <h2>Key relationships</h2>}
    {connections.length ? <div className={tab === "Summary" ? "key-relationships" : undefined}>{connections.map(({ title, list, other }) => <section className="connection-group" key={title}>
      <h3>{title}<small>{list.length}</small></h3>
      <ul className="link-list">{(tab === "Summary" ? list.slice(0, 3) : list).map((edge) =>
        <LinkRow key={edge.id} viewer={viewer} edge={edge} otherId={other(edge)} originId={node.id} />)}</ul>
      {tab === "Summary" && list.length > 3 && <Button variant="ghost" size="sm" onClick={() => onTab("Connections")}>
        View all {list.length} {title.toLowerCase()}</Button>}
    </section>)}</div> : <p>No matching links are shown.</p>}
    {tab === "Connections" && <UnnamedSection viewer={viewer} node={node} />}
  </section>;
  return tab === "Summary" ? <div className="dock-columns">{overview}{links}</div> : links;
}

/** Says why the selection is missing from this view, and offers to bring it back. */
function HiddenPanel({ viewer }: { viewer: Viewer }) {
  const selection = viewer.ui.selection!;
  const id = selection.kind === "node" ? selection.id : null;
  const company = id === null ? null : viewer.label(id);
  const reason = id === null ? "The selected relationship has no evidence in this period, or the filters hide it."
    : viewer.reach(id) === "period" ? `${company} has no filing evidence in ${viewer.rangeLabel()}.`
    : `${company} has no links that the current filters or exploration show.`;
  return <>
    <div className="note-heading"><h1>{company ?? "Selected relationship"}</h1><p>{`Not shown in this view. ${reason}`}</p></div>
    <div className="note-actions">
      {id !== null && <Button variant="outline" size="sm" onClick={() => viewer.showCompany(id)}>Change the view to show {company}</Button>}
      <Button variant="ghost" size="sm" onClick={() => viewer.select(null)}>Clear selection</Button>
    </div>
  </>;
}

function ClaimCard({ viewer, id }: { viewer: Viewer; id: number }) {
  const claim = viewer.data.claims[String(id)];
  if (!claim) return <div className="claim">This claim is not available on this page.</div>;
  const doc: Partial<FilingDocument> = viewer.data.documents[claim.document_id] || {};
  const check = claim.source_check === 1 ? <span className="check-pass">✓ Source checked</span>
    : claim.source_check === 0 ? <span className="check-fail">Source check failed</span> : <span>Not checked</span>;
  // The claim's own document (the 10-K, or the EX-21 for a subsidiary row), opened at its quote by a text fragment the
  // build checked against the saved copy. Only sec.gov addresses are linked, and the directive is already encoded.
  const file = (doc.files || [])[claim.file!] || { url: doc.url, type: doc.form };
  const base = filingLink(file.url);
  const href = base && claim.fragment && /^text=[A-Za-z0-9%._~,-]+$/.test(claim.fragment) ? `${base}#:~:${claim.fragment}` : base;
  const label = !base ? null : !claim.fragment ? "Open filing ↗"
    : claim.located ? "Open quoted passage ↗" : "Open filing ↗ (quote not checked)";
  const title = !claim.fragment ? "Open the filing from the beginning."
    : claim.located ? "Open the filing with this quote highlighted."
    : "Open the filing. The quote may not be highlighted.";
  return (
    <Card className="claim" id={`claim-${id}`}>
      <div className="claim-head">
        <span className="claim-icon"><DockIcon name="Evidence" /></span>
        <div>
          <div className="claim-title"><b>{doc.company || claim.raw_issuer || claim.document_id}</b>
            <span className="form-tag">{file.type || doc.form || "Filing"}</span></div>
          <div className="claim-meta">
            {doc.published_at && <time dateTime={doc.published_at}>{day(doc.published_at)}</time>}
            {doc.accession && <span>{doc.accession}</span>}
            <span className={`kind k-${claim.kind}`}>{claimKindLabel(claim.kind)}</span>
          </div>
        </div>
        <div className="claim-check">{check}</div>
      </div>
      <blockquote>{claim.quote}</blockquote>
      <div className="claim-foot">
        {claim.raw_counterparty && <span>{`Named as “${claim.raw_counterparty}”`}</span>}
        {claim.exposure && <span>{`Share or amount: ${claim.exposure}`}</span>}
        {claim.method && <span>{claimMethodLabel(claim.method)}</span>}
        {claim.source_status && claim.source_status !== "current" && <span>{claim.source_status}</span>}
        {href && <a href={href} title={title} target="_blank" rel="noopener noreferrer"
          className={claim.fragment && !claim.located ? "unchecked" : undefined}>{label}</a>}</div>
    </Card>
  );
}

function FilingTimeline({ viewer, edge, compact = false }: { viewer: Viewer; edge: RangedEdge; compact?: boolean }) {
  const dates = new Map<string, { count: number; claims: number[] }>();
  for (const id of edge.range) {
    const doc = viewer.data.documents[viewer.data.claims[String(id)]?.document_id];
    if (!doc?.available_at) continue;
    const date = doc.available_at.slice(0, 10);
    const entry = dates.get(date) ?? { count: 0, claims: [] };
    entry.count += 1;
    entry.claims.push(id);
    dates.set(date, entry);
  }
  if (!dates.size) return compact ? null : <p>No dated evidence in this view.</p>;
  const entries = [...dates].sort(([a], [b]) => b.localeCompare(a));
  const statementCount = entries.reduce((total, [, entry]) => total + entry.count, 0);
  const openEvidence = (id: number) => {
    requestAnimationFrame(() => requestAnimationFrame(() => {
      document.getElementById(`claim-${id}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }));
  };
  return <section className={`filing-history${compact ? " relationship-strip" : ""}`} aria-label="Relationship timeline">
    <header className="filing-timeline-header">
      <div className="filing-timeline-heading">
        <h2 className="filing-timeline-title">Relationship timeline</h2>
        <StatusBadge status={edge.status} />
      </div>
      <div className="filing-timeline-meta">
        <span className="filing-timeline-summary">
          {plural(entries.length, "filing date")}, {plural(statementCount, "statement")}
        </span>
      </div>
    </header>
    {edge.status === "stale" && <p className="filing-stale-note">
      <span className="filing-stale-icon" aria-hidden="true">!</span>
      <span>{`No filing for ${viewer.data.stale_after_days} days`}</span>
    </p>}
    <ol className="filing-timeline" aria-label="Filing dates, newest first" tabIndex={entries.length > 5 ? 0 : undefined}>
      {entries.map(([date, entry], index) => {
      const milestone = index === 0 ? "Last reported" : "";
      return <li key={date}>
        <button type="button" className="filing-date-card" onClick={() => openEvidence(entry.claims[0])}
          aria-label={`${milestone ? `${milestone}, ` : ""}${day(date)}, ${plural(entry.count, "filing statement")}. Open evidence.`}>
          <span className="filing-date-primary">
            <time dateTime={date}>{day(date)}</time>
            {milestone && <span className="filing-milestone-label">{milestone}</span>}
          </span>
          <span className="filing-statement-count">{plural(entry.count, "statement")}</span>
          <span className="filing-date-chevron" aria-hidden="true">›</span>
        </button>
      </li>;
    })}</ol>
  </section>;
}

function EdgePanel({ viewer, edge, tab, onTab }: { viewer: Viewer; edge: RangedEdge; tab: Tab; onTab(tab: Tab): void }) {
  const { data, claimTime } = viewer;
  const caveats: Record<string, string> = {
    stale: `No filing confirmed this link in the ${data.stale_after_days} days before this date. It may have ended without being reported.`,
    ended: "A filing says this link ended. Check the quote for context.",
    conflicted: "The filings contain both a current confirmation and a denial.",
  };
  const newestFirst = (ids: number[]) => [...ids].sort((x, y) => (claimTime.get(y) || 0) - (claimTime.get(x) || 0) || x - y);
  const claims = newestFirst(edge.range);
  const shown = new Set(edge.range);
  const earlier = newestFirst(edge.claims.filter((id) => !shown.has(id)));
  const ranged = viewer.ui.from !== null;
  const cutoff = day(viewer.snapshot().cutoff);
  const facts = ([["Type", TYPE_LABEL[edge.type] || edge.type], ["Status", <StatusBadge status={edge.status} />],
    ["Share or amount", edge.exposure], ["Valid from", edge.valid_from], ["Valid to", edge.valid_to]] as
    [string, ReactNode][]).filter(([, value]) => value);
  const filingDates = new Set(claims.flatMap((id) => {
    const available = data.documents[data.claims[String(id)]?.document_id]?.available_at;
    return available ? [available.slice(0, 10)] : [];
  }));
  const lastReported = [...filingDates].sort().at(-1);
  const evidenceFacts = ([["Filing statements", claims.length], ["Filing dates", filingDates.size],
    ["Last reported", lastReported && day(lastReported)]] as [string, ReactNode][]).filter(([, value]) => value !== undefined);
  const endpoints = [...new Set([edge.source, edge.target])];
  if (tab === "Community") return <RelationshipCommunity viewer={viewer} edge={edge} />;
  if (tab === "Connections") return <div className="dock-columns">{endpoints.map((id) => <section className="note-body" key={id}>
    <h2>{viewer.label(id)}</h2>
    <Button variant="outline" size="sm" onClick={() => viewer.selectCompany(id)}>Open company details</Button>
    <Button variant="ghost" size="sm" onClick={() => viewer.explore(id)}>Explore connections</Button>
  </section>)}</div>;

  if (tab === "Summary") return <div className="dock-columns relationship-columns">
      <section className="note-body">
        <h2>Relationship details</h2>
        {caveats[edge.status] && <p className="caveat">{caveats[edge.status]}</p>}
        <dl className="facts">{facts.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}</dl>
        <p className="provenance">{`Shown as at ${cutoff}, using SEC filings available by then.`}</p>
      </section>
      <section className="note-body relationship-evidence-overview">
        <h2>Evidence at a glance</h2>
        <dl className="facts">{evidenceFacts.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}</dl>
        <Button variant="outline" size="sm" onClick={() => onTab("Evidence")}>View SEC filing evidence</Button>
      </section>
    </div>;

  return <div className="dock-columns relationship-columns relationship-evidence-columns">
      <FilingTimeline viewer={viewer} edge={edge} compact />
      <section className="note-body relationship-evidence-card">
        <h2>SEC filing evidence<small>{ranged ? `${plural(claims.length, "statement")} in ${viewer.rangeLabel()}` : `${plural(claims.length, "statement")} visible at ${cutoff}`}</small></h2>
        {claims.map((id) => <ClaimCard key={id} viewer={viewer} id={id} />)}
        {earlier.length > 0 && <KeptDetails viewer={viewer} slot="inspector.earlier-claims" className="earlier">
          <summary>{`${plural(earlier.length, "earlier statement")}, filed before the range`}</summary>
          {earlier.map((id) => <ClaimCard key={id} viewer={viewer} id={id} />)}
        </KeptDetails>}
      </section>
    </div>;
}

const sizes = ["collapsed", "standard", "expanded"] as const;

function GraphSummary({ viewer }: { viewer: Viewer }) {
  const { ui, scene } = useViewer(viewer);
  const summary = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(summary);
  const cutoff = viewer.snapshot().cutoff;
  const shownTypes = [...viewer.relationshipTypes].map((type) => TYPE_LABEL[type] || type).join(", ");
  return <details className="dock-graph-summary" ref={summary} data-dismiss-on-escape>
    <summary title="Graph summary" aria-label="Graph summary">{scene.nodes.length} {scene.nodes.length === 1 ? "company" : "companies"} <span aria-hidden="true">ⓘ</span></summary>
    <div className="dock-stats">
      <dl className="facts">
        <dt>Companies shown</dt><dd>{scene.nodes.length} of {viewer.snapshot().nodes.length}</dd>
        <dt>Links shown</dt><dd>{scene.edges.length}</dd>
        <dt>Filing statements</dt><dd>{scene.edges.reduce((sum, edge) => sum + edge.range.length, 0)}</dd>
        <dt>Knowable at</dt><dd><time dateTime={cutoff}>{day(cutoff)}</time></dd>
      </dl>
      <p>{staleMeaning(viewer.data.stale_after_days)}</p>
      <p>Showing {ui.statuses ? statusesText(ui.statuses) : "all"} links for {shownTypes || "no relationship types"}.</p>
    </div>
  </details>;
}

export function Inspector({ viewer, library }: { viewer: Viewer; library: CompanyLibrary }) {
  const { ui, version } = useViewer(viewer);
  const active = ui.pinned;
  const community = ui.community === null ? undefined : groupOf(viewer.snapshot(), ui.community);
  const selectionKey = ui.selection ? `${ui.selection.kind}:${ui.selection.id}` : `community:${ui.community}`;
  const compactLayout = ui.focus && window.matchMedia(COMPACT_LAYOUT).matches;
  // Company focus already shows its company, so the panel waits below the diagram until something else is selected.
  const showsItself = viewer.showsCompanyFocus && ui.selection?.kind === "node" && ui.selection.id === ui.focus?.id;
  const defaultSize = ui.selection?.kind === "edge" ? "expanded"
    : compactLayout || showsItself ? "collapsed" : ui.selection || ui.community !== null ? "standard" : "collapsed";
  const defaultTab = ui.selection?.kind === "edge" ? "Evidence" : "Summary";
  // A chosen size stands only while the default it replaced does, so a new selection or layout opens at its own size.
  const chosen = viewer.panels["inspector.size"] as { size: DockSize; over: DockSize } | undefined;
  const size = chosen?.over === defaultSize ? chosen.size : defaultSize;
  const tab = (viewer.panels["inspector.tab"] as Tab | undefined) ?? defaultTab;
  const [dragHeight, setDragHeight] = useState<number>();
  const panel = useRef<HTMLDivElement>(null);
  const openButton = useRef<HTMLButtonElement>(null);
  const resizeHandle = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y: number; height: number } | null>(null);

  const expanded = size !== "collapsed";
  const resize = (next: DockSize, restoreFocus = false) => {
    if (next !== size) viewer.setPanels({ "inspector.size": { size: next, over: defaultSize } });
    if (next === "collapsed" && restoreFocus) requestAnimationFrame(() => openButton.current?.focus());
  };
  const changeTab = (next: Tab) => {
    if (next === tab) return;
    viewer.setPanels({ "inspector.tab": next, ...(next === "Evidence" && size !== "expanded"
      ? { "inspector.size": { size: "expanded", over: defaultSize } } : {}) });
  };
  // A company's links already lead to their quotes, so only a relationship has an Evidence tab.
  // A relationship's own timeline and figures are on its Evidence tab, so Changes and Exposure are for companies.
  const shownTabs: readonly Tab[] = tabs.filter((name) => active?.kind === "edge" ? name !== "Changes" && name !== "Exposure" : name !== "Evidence");
  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const current = shownTabs.indexOf(tab);
    const next = { ArrowLeft: shownTabs[(current + shownTabs.length - 1) % shownTabs.length],
      ArrowRight: shownTabs[(current + 1) % shownTabs.length], Home: shownTabs[0], End: shownTabs[shownTabs.length - 1] }[event.key];
    if (!next || event.altKey || event.metaKey || event.ctrlKey) return;
    event.preventDefault();
    event.stopPropagation();
    changeTab(next);
    document.getElementById(`dock-tab-${next}`)?.focus();
  };
  const onResizeKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = sizes.indexOf(size);
    const next = { ArrowUp: sizes[Math.min(step + 1, 2)], ArrowDown: sizes[Math.max(step - 1, 0)],
      Home: sizes[0], End: sizes[2] }[event.key];
    if (!next) return;
    event.preventDefault();
    event.stopPropagation();
    resize(next, true);
  };
  const pointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !panel.current) return;
    drag.current = { y: event.clientY, height: panel.current.offsetHeight };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const pointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    setDragHeight(clamp(drag.current.height + drag.current.y - event.clientY, 0, dockHeight("expanded", window.innerHeight)));
  };
  const stopDrag = () => { drag.current = null; setDragHeight(undefined); };
  const pointerUp = (event: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    const delta = drag.current.y - event.clientY;
    if (Math.abs(delta) > 24) {
      const height = drag.current.height + delta;
      const standard = dockHeight("standard", window.innerHeight);
      const full = dockHeight("expanded", window.innerHeight);
      resize(height < standard / 2 ? "collapsed" : height < (standard + full) / 2 ? "standard" : "expanded", true);
    }
    stopDrag();
  };

  const edge = active?.kind === "edge" ? active.data : null;
  const node = active?.kind === "node" ? active.data : null;
  const nodeLabel = ui.selection?.kind === "node" ? viewer.label(ui.selection.id) : null;
  const arrow = edge && DIRECTED.has(edge.type) ? "→" : "↔";
  const title = edge ? `${viewer.label(edge.source)} ${arrow} ${viewer.label(edge.target)}`
    : nodeLabel ?? (ui.selection ? "Selected relationship" : community ? groupTitle(viewer.snapshot(), community) : "");
  const meta = node ? `${plural(node.degree, "link")} ${viewer.showsCompanyFocus ? "of all types in this view" : "shown"}` : edge ? TYPE_LABEL[edge.type] || edge.type : ui.selection ? "Not shown" : "";
  const style = dragHeight === undefined ? undefined : { "--dock-drag-height": `${dragHeight}px` } as CSSProperties;

  return <aside className={`information-dock dock-${size}`} aria-label="Graph details" style={style}>
    <div className="dock-detail" id="dock-details" ref={panel} hidden={!expanded}>
      <header className="dock-header">
        <div className="dock-heading">
          {node ? <CompanyMark key={node.id} node={node} logo={companyLogo(viewer.data.company_logos, node.id)} />
            : <span className="dock-heading-icon"><DockIcon name={edge ? "Connections" : "Summary"} /></span>}
          <h1>{edge ? <>
            <button type="button" onClick={() => viewer.selectCompany(edge.source)}>{viewer.label(edge.source)}</button>
            <span className="dock-arrow"> {arrow} </span>
            <button type="button" onClick={() => viewer.selectCompany(edge.target)}>{viewer.label(edge.target)}</button>
          </> : title}</h1>
          {edge && <StatusBadge status={edge.status} />}
          {meta && <span className="dock-meta">{meta}</span>}
        </div>
        <div ref={resizeHandle} className="dock-resize" role="separator" aria-label="Details height" aria-orientation="horizontal" tabIndex={0}
          aria-valuemin={0} aria-valuemax={2} aria-valuenow={sizes.indexOf(size)} aria-valuetext={size}
          onKeyDown={onResizeKey} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}
          onPointerCancel={stopDrag} onLostPointerCapture={stopDrag}><span /></div>
        <div className="dock-actions">
          <Button variant="ghost" size="sm" className="dock-size-toggle" onClick={() => resize(size === "expanded" ? "standard" : "expanded")}
            aria-label={size === "expanded" ? "Reduce details height" : "Expand details height"}>{size === "expanded" ? "Reduce" : "Expand"}</Button>
          <Button variant="ghost" size="icon" className="dock-close" aria-label="Collapse details"
            onClick={() => resize("collapsed", true)}>×</Button>
        </div>
      </header>
      {active && <div className="dock-tabs" role="tablist" aria-label="Selection details" onKeyDown={onTabKey}>
        {shownTabs.map((name) => <button key={name} id={`dock-tab-${name}`} type="button" role="tab"
          tabIndex={tab === name ? 0 : -1} aria-selected={tab === name} aria-controls="dock-panel"
          onClick={() => changeTab(name)}><DockIcon name={name} />
          {name === "Connections" ? "Links" : name === "Exposure" ? "Shares" : edge && name === "Summary" ? "Overview" : name}</button>)}
      </div>}
      <div className="dock-panel" id="dock-panel" data-keep-scroll="inspector" role={active ? "tabpanel" : undefined}
        aria-labelledby={active ? `dock-tab-${tab}` : undefined} tabIndex={active ? 0 : undefined}>
        {expanded && <Fragment key={`${selectionKey}@${version}:${tab}`}>
          {edge ? <EdgePanel viewer={viewer} edge={edge} tab={tab} onTab={changeTab} />
            : node ? <NodePanel viewer={viewer} library={library} node={node} tab={tab} onTab={(next) => {
              changeTab(next);
              document.getElementById(`dock-tab-${next}`)?.focus();
            }} />
            : ui.selection ? <HiddenPanel viewer={viewer} /> : <CommunityPanel viewer={viewer} />}
        </Fragment>}
      </div>
    </div>
    <div className="dock-bottom">
      {!expanded && (ui.selection || community) && <button type="button" ref={openButton}
        className={`ui-button ui-button-ghost dock-open${ui.selection ? " has-selection" : ""}`} aria-expanded={false} aria-controls="dock-details"
        onClick={() => {
          resize(tab === "Evidence" ? "expanded" : "standard");
          requestAnimationFrame(() => resizeHandle.current?.focus());
        }}>
        {node ? <CompanyMark node={node} logo={companyLogo(viewer.data.company_logos, node.id)} />
          : ui.selection && <span className="dock-selection-icon" aria-hidden="true"><DockIcon name={edge ? "Connections" : "Summary"} /></span>}
        <b>{title}</b>{meta && !viewer.showsCompanyFocus && <span className="dock-meta">{meta}</span>}
        {ui.selection && <span className="dock-open-label">Open details</span>}<span className="dock-chevron" aria-hidden="true">⌃</span>
      </button>}
      <Timeline viewer={viewer} collapseOnOpen={expanded} />
      <GraphSummary viewer={viewer} />
    </div>
  </aside>;
}
