import { Fragment, useState, type ReactNode } from "react";
import { day, DIRECTED, keyOf, swatchColour, TYPE_LABEL } from "../data";
import type { Community, FilingDocument, PayloadEdge, RangedEdge, SceneNode, Snapshot, Unnamed } from "../types";
import { useViewer, type Viewer } from "../viewer";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { Card } from "./ui/card";

const StatusBadge = ({ status }: { status: string }) => <Badge className={`badge s-${status}`}>{status}</Badge>;
const Swatch = ({ colour }: { colour: number }) => <i className="dot" style={{ background: swatchColour(colour) }} />;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

// Every community value comes from the snapshot; the page only looks them up by colour and names their members.
const groupOf = (snap: Snapshot, colour: number | null) => (snap.communities || []).find((group) => group.colour === colour);
const labelIn = (snap: Snapshot, id: string) => snap.nodes.find((node) => node.id === id)?.label || id.split(":").slice(1).join(":");
// The lead member comes first: in a one-industry corpus the commonest industry rarely tells communities apart.
export const groupTitle = (snap: Snapshot, group: Community) =>
  [labelIn(snap, group.central[0]), group.industries.length ? group.industries[0][0] : null].filter(Boolean).join(" · ");

function Guide({ viewer }: { viewer: Viewer }) {
  const snap = viewer.snapshot();
  const cards = [
    ["01", "Choose the years", "Pick Single year or Year range, then drag the handle, type years into the label, or press ← and →. "
      + "Only links with a claim filed in those years show, as knowable at the end of them."],
    ["02", "Read the evidence", "Hover a company or a link. A link lists every quoted claim visible at the cutoff, with its filing."],
    ["03", "Pin and follow", "Click to pin, then step through the years to watch one relationship start, go stale or end."],
  ];
  return (
    <>
      <div className="note-heading"><h1>Who supplied whom, and when it was known.</h1>
        <p>Links between companies extracted from 10-K filings, each backed by a quoted passage.</p></div>
      <div className="note-body">
        {cards.map(([n, title, text]) => <div className="guide-card" key={n}><span>{n}</span><div><b>{title}</b><p>{text}</p></div></div>)}
        <p className="provenance">{`Colours are communities found by ${snap.communities_by} on the active and stale customer and supplier `
          + "links at each cutoff, each pair counted once; counterparties named by one filer only join the community of the company that names them. "
          + "A colour follows the community most like it at the cutoff before. Communities are named after their filers' commonest SEC industry, "
          + "which describes them but never decides them. Filled rings mark the filers; plain dots are the counterparties they name. "
          + `Built ${day(viewer.data.generated_at)}.`}</p>
      </div>
    </>
  );
}

function LinkRow({ viewer, edge, otherId }: { viewer: Viewer; edge: RangedEdge; otherId: string }) {
  const count = viewer.ui.from === null ? plural(edge.evidence_count, "claim") : `${edge.range.length} in range`;
  return (
    <li><button type="button" onClick={() => viewer.pin({ kind: "edge", data: edge })}>
      <span className="name">{nodeName(viewer, otherId)}</span><StatusBadge status={edge.status} /><span className="count">{count}</span>
    </button></li>
  );
}

const nodeName = (viewer: Viewer, id: string) => viewer.scene.byId.get(id)?.label || id.split(":").slice(1).join(":");

function CommunitySection({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  const snap = viewer.snapshot();
  const group = node.colour === null || node.colour === undefined ? undefined : groupOf(snap, node.colour);
  if (!group) return null;
  const { index } = viewer.ui;
  const before = index > 0 ? viewer.data.snapshots[index - 1] : null;
  const earlier = (colour: number) => { const old = before && groupOf(before, colour); return old ? groupTitle(before, old) : "an earlier community"; };
  const industries = group.industries.length
    ? `${group.industries.map(([name, n]) => `${name} (${n})`).join(", ")}: the SEC industries of the ${group.with_industry} of its ${group.size} `
      + "members that have one. SEC gives each filer's present industry, not the one it had at this cutoff."
    : "None of its members has an SEC industry on file.";
  const linkItem = (id: number) => {
    const edge = viewer.scene.edgeById.get(id), row = (edge || snap.edges.find((e) => e.id === id)) as PayloadEdge;
    const text = `${labelIn(snap, row.source)} → ${labelIn(snap, row.target)}`;
    return (
      <li key={id}>{edge ? <button type="button" onClick={() => viewer.pin({ kind: "edge", data: edge })}>
        <span className="name">{text}</span><StatusBadge status={edge.status} /></button> : <span className="name">{text}</span>}</li>
    );
  };
  const lineage = group.from.map(([colour, n]) => <li key={colour}><Swatch colour={colour} />{`${n} from ${earlier(colour)}`}</li>);
  if (group.new) lineage.push(<li key="new">{`${group.new} in no community then`}</li>);
  const split = group.split_with.map(([colour, n]) => <li key={colour}><Swatch colour={colour} />
    {`${n} now in ${groupTitle(snap, groupOf(snap, colour)!)}`}</li>);
  return (
    <>
      <h2>Supply community<small>{`${group.size} members`}</small></h2>
      <p>{industries}</p>
      <p>{`Most connected inside it: ${group.central.map((id) => labelIn(snap, id)).join(", ")}.`}</p>
      {group.links.length ? <ul className="link-list">{group.links.map(linkItem)}</ul> : null}
      {before ? <><h2>At the cutoff before<small>{day(before.cutoff)}</small></h2><ul className="lineage">{lineage}</ul></> : null}
      {split.length ? <><p>Members of the community it drew most from are now also in:</p><ul className="lineage">{split}</ul></> : null}
    </>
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
      <p>Reported in its filings without a name, so no node or link is drawn for them.</p>
      <ul className="link-list">{newestFirst.map((u, i) => (
        <li key={i}><b>{u.label}</b> <small>{`${u.role}, ${u.document_id}${u.exposure ? `, ${u.exposure}` : ""}`}</small></li>))}</ul>
    </>
  );
}

type Group = [string, (e: RangedEdge) => boolean, (e: RangedEdge) => string];

function NodePanel({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  const groups: Group[] = [
    ["Customers", (e) => e.type === "supplies_to" && e.source === node.id, (e) => e.target],
    ["Suppliers", (e) => e.type === "supplies_to" && e.target === node.id, (e) => e.source],
    ["Subsidiaries", (e) => e.type === "owns" && e.source === node.id, (e) => e.target],
    ["Parents", (e) => e.type === "owns" && e.target === node.id, (e) => e.source],
    ["Competitors", (e) => e.type === "competes_with", (e) => (e.source === node.id ? e.target : e.source)],
    ["Partners", (e) => e.type === "partners_with", (e) => (e.source === node.id ? e.target : e.source)],
  ];
  const mine = viewer.scene.adjacency.get(node.id) || [];
  const sections = groups.flatMap(([title, test, other]) => {
    const list = mine.filter(test)
      .sort((x, y) => y.evidence_count - x.evidence_count || nodeName(viewer, other(x)).localeCompare(nodeName(viewer, other(y))));
    return list.length ? [<Fragment key={title}><h2>{title}<small>{String(list.length)}</small></h2>
      <ul className="link-list">{list.map((e) => <LinkRow key={e.id} viewer={viewer} edge={e} otherId={other(e)} />)}</ul></Fragment>] : [];
  });
  const snap = viewer.snapshot(), group = groupOf(snap, node.colour);
  return (
    <>
      <div className="note-heading"><h1>{node.label}</h1>
        <p>{node.kind === "issuer" ? "A filer in the corpus: its links come from its own 10-K filings."
          : "A counterparty named in a filer's 10-K. Name nodes are not matched to identifiers, so spellings of one firm can stay apart."}</p></div>
      <div className="note-meta">
        <span className="meta-primary">{group ? groupTitle(snap, group) : "No present supply link"}</span>
        <span className="meta-text">{`${plural(node.degree, "link")} shown`}</span>
        <span className="meta-text">{node.id}</span>
      </div>
      <div className="note-body">
        {sections.length ? sections : <p>No link of the chosen types is shown.</p>}
        <CommunitySection viewer={viewer} node={node} />
        <UnnamedSection viewer={viewer} node={node} />
      </div>
    </>
  );
}

function ClaimCard({ viewer, id }: { viewer: Viewer; id: number }) {
  const claim = viewer.data.claims[String(id)];
  if (!claim) return <div className="claim">{`Claim ${id} is not in this page.`}</div>;
  const doc: Partial<FilingDocument> = viewer.data.documents[claim.document_id] || {};
  const check = claim.source_check === 1 ? <span className="check-pass">source check passed</span>
    : claim.source_check === 0 ? <span className="check-fail">source check failed</span> : <span>source check not recorded</span>;
  // The claim's own document (the 10-K, or the EX-21 for a subsidiary row), opened at its quote by a text fragment the
  // build checked against the saved copy. Only sec.gov addresses are linked, and the directive is already encoded.
  const file = (doc.files || [])[claim.file!] || { url: doc.url, type: doc.form };
  const base = typeof file.url === "string" && file.url.startsWith("https://www.sec.gov/") ? file.url.split("#")[0] : null;
  const href = base && claim.fragment && /^text=[A-Za-z0-9%._~,-]+$/.test(claim.fragment) ? `${base}#:~:${claim.fragment}` : base;
  const label = !base ? null : !claim.fragment ? "Open filing on sec.gov ↗"
    : claim.located ? "Open passage on sec.gov ↗" : "Open on sec.gov ↗ (passage unchecked)";
  const title = !claim.fragment ? "This claim quotes no text on the page, so the link opens the document at its top."
    : claim.located ? "Opens the filing with this quote highlighted, in browsers that support text fragments."
    : "The quote was not found in the saved copy, so the browser may open the document at its top.";
  return (
    <Card className="claim">
      <div className="claim-head"><b>{doc.company || claim.raw_issuer || claim.document_id}</b>
        <span className={`kind k-${claim.kind}`}>{claim.kind}</span>
        <span>{`${file.type || doc.form || "filing"} · ${day(doc.published_at)}`}</span>
        {claim.method && <span>{`by ${claim.method}`}</span>}
        {claim.source_status && claim.source_status !== "current" && <span>{claim.source_status}</span>}</div>
      <blockquote>{claim.quote}</blockquote>
      <div className="claim-foot">
        {claim.raw_counterparty && <span>{`Named as “${claim.raw_counterparty}”`}</span>}
        {claim.exposure && <span>{`Exposure: ${claim.exposure}`}</span>}{check}
        {doc.accession && <span>{doc.accession}</span>}
        {href && <a href={href} title={title} target="_blank" rel="noopener noreferrer"
          className={claim.fragment && !claim.located ? "unchecked" : undefined}>{label}</a>}</div>
    </Card>
  );
}

function EdgePanel({ viewer, edge }: { viewer: Viewer; edge: RangedEdge }) {
  const { data, claimTime } = viewer;
  const caveats: Record<string, string> = {
    stale: `Not confirmed by a filing in the ${data.stale_after_days} days before this cutoff, so it may have lapsed unreported.`,
    ended: "Ended by a termination claim; read its quote before trusting it.",
    conflicted: "A negation and a present-tense confirmation are both visible at this cutoff.",
  };
  const directed = DIRECTED.has(edge.type);
  const newestFirst = (ids: number[]) => [...ids].sort((x, y) => (claimTime.get(y) || 0) - (claimTime.get(x) || 0) || x - y);
  const claims = newestFirst(edge.range);
  const shown = new Set(edge.range);
  const earlier = newestFirst(edge.claims.filter((id) => !shown.has(id)));
  const ranged = viewer.ui.from !== null;
  const cutoff = day(viewer.snapshot().cutoff);
  const facts = ([["Status", <StatusBadge status={edge.status} />], ["Evidence", `${plural(edge.evidence_count, "positive claim")}`],
    ["Exposure", edge.exposure], ["Valid from", edge.valid_from], ["Valid to", edge.valid_to], ["Last confirmed", day(edge.last_confirmed_at)]] as
    [string, ReactNode][]).filter(([, value]) => value);
  const source = nodeName(viewer, edge.source), target = nodeName(viewer, edge.target);
  return (
    <>
      <div className="note-heading">
        <h1><span>{source}</span><span className="arrow">{directed ? "→" : "↔"}</span><span>{target}</span></h1>
        <p>{edge.type === "supplies_to" ? `${source} supplies ${target}.`
          : edge.type === "owns" ? `${source} owns ${target}, by an Exhibit 21 list.`
          : `${TYPE_LABEL[edge.type] || edge.type}, as named in prose: this describes the industry, not the supply chain.`}</p>
      </div>
      <div className="note-body">
        {caveats[edge.status] && <p className="caveat">{caveats[edge.status]}</p>}
        <dl className="facts">{facts.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}</dl>
        {ranged && <p className="provenance">{`Status and counts are as knowable at ${cutoff}, from every filing to then.`}</p>}
        <h2>Evidence<small>{ranged ? `${claims.length} filed in ${viewer.rangeLabel()}` : `${claims.length} visible at ${cutoff}`}</small></h2>
        {claims.map((id) => <ClaimCard key={id} viewer={viewer} id={id} />)}
        {earlier.length > 0 && <details className="earlier">
          <summary>{`${plural(earlier.length, "earlier claim")}, filed before the range`}</summary>
          {earlier.map((id) => <ClaimCard key={id} viewer={viewer} id={id} />)}
        </details>}
      </div>
    </>
  );
}

export function Inspector({ viewer, collapsed, onCollapsedChange }: {
  viewer: Viewer; collapsed: boolean; onCollapsedChange(collapsed: boolean): void;
}) {
  const { ui, scene, version } = useViewer(viewer);
  const [sheetOpen, setSheetOpen] = useState(false);
  const active = ui.pinned || ui.hover;
  const expanded = Boolean(active) || sheetOpen;
  const pinnedShown = Boolean(ui.pinned && keyOf(active) === keyOf(ui.pinned));
  const eyebrow = !active ? "Graph guide" : active.kind === "node" ? (active.data.kind === "issuer" ? "Filer" : "Counterparty")
    : (TYPE_LABEL[active.data.type] || active.data.type);
  const shownClaims = scene.edges.reduce((sum, edge) => sum + edge.range.length, 0);
  const toggleSheet = () => {
    if (!expanded) { setSheetOpen(true); return; }
    viewer.pin(null);
    viewer.setHover(null);
    setSheetOpen(false);
  };
  return (
    <aside className={`${expanded ? "inspector active" : "inspector"}${collapsed ? " collapsed" : ""}`}
      id="inspector" aria-live="polite">
      <Button variant="ghost" className="sheet-handle" aria-label={expanded ? "Close details" : "Open graph guide"}
        aria-expanded={expanded} onClick={toggleSheet}><span></span><b>{active ? eyebrow : "Graph guide"}</b></Button>
      <div className="inspector-top"><div><span className="eyebrow" id="eyebrow">{eyebrow}</span>
        <span className={pinnedShown ? "status-dot is-pinned" : "status-dot"} id="pin-state" hidden={!active}>{pinnedShown ? "Pinned" : "Previewing"}</span></div>
        <div className="inspector-actions">
          <Button variant="ghost" size="icon" className="sidebar-toggle" title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}
            onClick={() => onCollapsedChange(!collapsed)}>
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d={collapsed ? "M12.5 4 6.5 10l6 6" : "M7.5 4l6 6-6 6"} /></svg>
          </Button>
          <Button variant="ghost" size="icon" className="icon-button" id="unpin" title="Clear pinned item" aria-label="Clear pinned item"
            hidden={!ui.pinned} onClick={() => viewer.togglePin(null)}>×</Button>
        </div></div>
      <div id="panel" className="panel">
        {/* Rebuilt only when the item shown or the scene changes, so a search or play keeps an open <details> and the scroll. */}
        <Fragment key={`${keyOf(active)}@${version}`}>
          {!active ? <Guide viewer={viewer} /> : active.kind === "node" ? <NodePanel viewer={viewer} node={active.data} />
            : <EdgePanel viewer={viewer} edge={active.data} />}
        </Fragment>
      </div>
      <footer className="stats" id="stats">
        <span><b>{String(scene.nodes.length)}</b>{" companies"}</span><span><b>{String(scene.edges.length)}</b>{" links"}</span>
        <span><b>{String(shownClaims)}</b>{" claims"}</span><span>{viewer.snapshot().communities_by.split(" ")[0]}</span>
      </footer>
    </aside>
  );
}
