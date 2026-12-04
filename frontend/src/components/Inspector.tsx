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
export const groupTitle = (snap: Snapshot, group: Community) => labelIn(snap, group.central[0]);

function Guide({ viewer }: { viewer: Viewer }) {
  const snap = viewer.snapshot();
  const selected = viewer.ui.community === null ? undefined : groupOf(snap, viewer.ui.community);
  if (selected) {
    const meta = new Map(snap.nodes.map((node) => [node.id, node]));
    const external = snap.edges.filter((edge) => {
      const source = meta.get(edge.source)?.colour, target = meta.get(edge.target)?.colour;
      return (source === selected.colour || target === selected.colour) && source !== target;
    }).length;
    const central = selected.central.flatMap((id) => {
      const node = viewer.scene.byId.get(id);
      return node ? [node] : [];
    });
    return <>
      <div className="note-heading"><h1>{groupTitle(snap, selected)}</h1>
        <p>A network community grouped from the currently selected relationship types.</p></div>
      <div className="note-actions"><Button variant="outline" size="sm" onClick={() => viewer.setCommunity(selected.colour)}>
        Return to full graph</Button></div>
      <div className="note-body">
        <dl className="facts"><dt>Companies</dt><dd>{selected.size}</dd><dt>External links</dt><dd>{external}</dd>
          <dt>Industry coverage</dt><dd>{`${selected.with_industry} of ${selected.size}`}</dd></dl>
        {selected.industries.length > 0 && <><h2>Common industries</h2><p>{selected.industries.slice(0, 4)
          .map(([industry, count]) => `${industry} (${count})`).join(", ")}.</p></>}
        {central.length > 0 && <><h2>Leading companies</h2><ul className="link-list">{central.map((node) =>
          <li key={node.id}><button type="button" onClick={() => viewer.pin({ kind: "node", data: node })}>
            <span className="name">{node.label}</span><span className="count">{plural(node.degree, "link")}</span>
          </button></li>)}</ul></>}
      </div>
    </>;
  }
  const cards = [
    ["01", "Choose a period", "Use the timeline to select a year or range."],
    ["02", "Inspect the graph", "Hover to preview. Click to keep the details open."],
    ["03", "Read the evidence", "Select a link to see its filing quote."],
    ["04", "Use the keyboard", "Focus the graph, then use the arrow keys to browse companies and Enter to pin one."],
  ];
  return (
    <>
      <div className="note-heading"><h1>Explore company links</h1>
        <p>Relationships found in SEC filings, with quotes from the source.</p></div>
      <div className="note-body">
        {cards.map(([n, title, text]) => <div className="guide-card" key={n}><span>{n}</span><div><b>{title}</b><p>{text}</p></div></div>)}
        <p className="guide-note">Node colours group companies in the same network community. Open <b>Legend</b> to learn more.</p>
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
  const index = viewer.snapshotIndex();
  const before = index > 0 ? viewer.data.snapshots[index - 1] : null;
  const earlier = (colour: number) => { const old = before && groupOf(before, colour); return old ? groupTitle(before, old) : "an earlier community"; };
  const industries = group.industries.length
    ? `The SEC records an industry for ${group.with_industry} of ${group.size} members. The most common are `
      + `${group.industries.map(([name, n]) => `${name} (${n})`).join(", ")}.`
    : "The SEC does not record an industry for any member.";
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
      <h2>Network community<small>{`${group.size} members`}</small></h2>
      <p>{industries}</p>
      <p>{`The most connected members are ${group.central.map((id) => labelIn(snap, id)).join(", ")}.`}</p>
      {group.links.length ? <ul className="link-list">{group.links.map(linkItem)}</ul> : null}
      {before ? <><h2>Previous period<small>{day(before.cutoff)}</small></h2><ul className="lineage">{lineage}</ul></> : null}
      {split.length ? <><p>Other members from the previous community moved to these groups.</p><ul className="lineage">{split}</ul></> : null}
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
      <p>These relationships were reported without company names, so they are not drawn on the graph.</p>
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
        <p>{node.kind === "issuer" ? "This company files with the SEC. Its links come from its own annual reports."
          : "This company is named in another company's annual report. Similar spellings may appear as separate nodes."}</p></div>
      <div className="note-meta">
        <span className="meta-primary">{group ? groupTitle(snap, group) : "No current supply links"}</span>
        <span className="meta-text">{`${plural(node.degree, "link")} shown`}</span>
        <span className="meta-text">{node.id}</span>
      </div>
      <div className="note-actions"><Button variant="outline" size="sm"
        onClick={() => viewer.focusNode(viewer.ui.focusedNode === node.id ? null : node)}>
        {viewer.ui.focusedNode === node.id ? "Return to full graph" : "Focus on this company"}</Button></div>
      <div className="note-body">
        {sections.length ? sections : <p>No matching links are shown.</p>}
        <CommunitySection viewer={viewer} node={node} />
        <UnnamedSection viewer={viewer} node={node} />
      </div>
    </>
  );
}

function GraphBrowser({ viewer, hidden }: { viewer: Viewer; hidden: boolean }) {
  const nodes = [...viewer.scene.nodes].sort((a, b) => Number(b.kind === "issuer") - Number(a.kind === "issuer")
    || b.degree - a.degree || a.label.localeCompare(b.label));
  const edges = [...viewer.scene.edges].sort((a, b) => nodeName(viewer, a.source).localeCompare(nodeName(viewer, b.source))
    || nodeName(viewer, a.target).localeCompare(nodeName(viewer, b.target)));
  const pinnedNode = viewer.ui.pinned?.kind === "node" ? viewer.ui.pinned.data.id : "";
  const pinnedEdge = viewer.ui.pinned?.kind === "edge" ? String(viewer.ui.pinned.data.id) : "";
  return <section id="utility-browse" className="utility-pane graph-browser-body" role="tabpanel"
    aria-labelledby="utility-browse-tab" hidden={hidden}>
      <p>These controls provide a keyboard-accessible alternative to selecting items on the canvas.</p>
      <label><span>{`Companies (${nodes.length})`}</span><select size={Math.min(7, Math.max(2, nodes.length))} value={pinnedNode}
        onChange={(event) => { const node = viewer.scene.byId.get(event.currentTarget.value); if (node) viewer.pin({ kind: "node", data: node }); }}>
        <option value="" disabled>Select a company</option>
        {nodes.map((node) => <option key={node.id} value={node.id}>{`${node.label} · ${plural(node.degree, "link")}`}</option>)}
      </select></label>
      <label><span>{`Relationships (${edges.length})`}</span><select size={Math.min(7, Math.max(2, edges.length))} value={pinnedEdge}
        onChange={(event) => { const edge = viewer.scene.edgeById.get(Number(event.currentTarget.value)); if (edge) viewer.pin({ kind: "edge", data: edge }); }}>
        <option value="" disabled>Select a relationship</option>
        {edges.map((edge) => <option key={edge.id} value={edge.id}>{`${nodeName(viewer, edge.source)} ${DIRECTED.has(edge.type) ? "to" : "and"} ${nodeName(viewer, edge.target)} · ${TYPE_LABEL[edge.type] || edge.type} · ${edge.status}`}</option>)}
      </select></label>
  </section>;
}

function ClaimCard({ viewer, id }: { viewer: Viewer; id: number }) {
  const claim = viewer.data.claims[String(id)];
  if (!claim) return <div className="claim">This claim is not available on this page.</div>;
  const doc: Partial<FilingDocument> = viewer.data.documents[claim.document_id] || {};
  const check = claim.source_check === 1 ? <span className="check-pass">Source checked</span>
    : claim.source_check === 0 ? <span className="check-fail">Source check failed</span> : <span>Not checked</span>;
  // The claim's own document (the 10-K, or the EX-21 for a subsidiary row), opened at its quote by a text fragment the
  // build checked against the saved copy. Only sec.gov addresses are linked, and the directive is already encoded.
  const file = (doc.files || [])[claim.file!] || { url: doc.url, type: doc.form };
  const base = typeof file.url === "string" && file.url.startsWith("https://www.sec.gov/") ? file.url.split("#")[0] : null;
  const href = base && claim.fragment && /^text=[A-Za-z0-9%._~,-]+$/.test(claim.fragment) ? `${base}#:~:${claim.fragment}` : base;
  const label = !base ? null : !claim.fragment ? "Open filing ↗"
    : claim.located ? "Open quoted passage ↗" : "Open filing ↗ (quote not checked)";
  const title = !claim.fragment ? "Open the filing from the beginning."
    : claim.located ? "Open the filing with this quote highlighted."
    : "Open the filing. The quote may not be highlighted.";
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
        {claim.exposure && <span>{`Exposure ${claim.exposure}`}</span>}{check}
        {doc.accession && <span>{doc.accession}</span>}
        {href && <a href={href} title={title} target="_blank" rel="noopener noreferrer"
          className={claim.fragment && !claim.located ? "unchecked" : undefined}>{label}</a>}</div>
    </Card>
  );
}

function EdgePanel({ viewer, edge }: { viewer: Viewer; edge: RangedEdge }) {
  const { data, claimTime } = viewer;
  const caveats: Record<string, string> = {
    stale: `No filing confirmed this link in the ${data.stale_after_days} days before this date. It may have ended without being reported.`,
    ended: "A filing says this link ended. Check the quote for context.",
    conflicted: "The filings contain both a current confirmation and a denial.",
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
          : edge.type === "owns" ? `${source} lists ${target} as a subsidiary in Exhibit 21.`
          : edge.type === "competes_with" ? `${source} names ${target} as a competitor. This is not a supply link.`
          : `${source} names ${target} as a partner. This is not a supply link.`}</p>
      </div>
      <div className="note-body">
        {caveats[edge.status] && <p className="caveat">{caveats[edge.status]}</p>}
        <dl className="facts">{facts.map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{v}</dd></Fragment>)}</dl>
        {ranged && <p className="provenance">{`Shown as at ${cutoff}, using filings available by then.`}</p>}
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
  const [utilityOpen, setUtilityOpen] = useState(false);
  const [utilityTab, setUtilityTab] = useState<"summary" | "browse">("summary");
  const active = ui.pinned || ui.hover;
  const expanded = Boolean(active) || sheetOpen;
  const pinnedShown = Boolean(ui.pinned && keyOf(active) === keyOf(ui.pinned));
  const eyebrow = !active ? "Graph guide" : active.kind === "node" ? (active.data.kind === "issuer" ? "Filer" : "Counterparty")
    : (TYPE_LABEL[active.data.type] || active.data.type);
  const shownClaims = scene.edges.reduce((sum, edge) => sum + edge.range.length, 0);
  const shownTypes = [...ui.types].map((type) => TYPE_LABEL[type] || type).join(", ");
  const shownStatuses = ui.statuses ? [...ui.statuses].join(" and ") : "all";
  const toggleSheet = () => {
    if (!expanded) { setSheetOpen(true); return; }
    viewer.pin(null);
    viewer.setHover(null);
    setSheetOpen(false);
  };
  const showUtility = (tab: "summary" | "browse") => {
    setUtilityTab(tab);
    setUtilityOpen(true);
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
      <footer className={`stats${utilityOpen ? " is-open" : ""}`} id="stats">
        <div className="utility-tabs" role="tablist" aria-label="Graph information">
          <button type="button" id="utility-summary-tab" role="tab" aria-selected={utilityTab === "summary"}
            aria-controls="utility-summary" onClick={() => showUtility("summary")}>Graph summary</button>
          <button type="button" id="utility-browse-tab" role="tab" aria-selected={utilityTab === "browse"}
            aria-controls="utility-browse" onClick={() => showUtility("browse")}>Browse graph as lists</button>
          <button type="button" className="utility-toggle" aria-label={utilityOpen ? "Collapse graph information" : "Expand graph information"}
            aria-expanded={utilityOpen} aria-controls="utility-content" onClick={() => setUtilityOpen((open) => !open)}>
            <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
          </button>
        </div>
        <div className="utility-content" id="utility-content" hidden={!utilityOpen}>
          <section id="utility-summary" className="utility-pane graph-summary-body" role="tabpanel"
            aria-labelledby="utility-summary-tab" hidden={utilityTab !== "summary"}>
          <div className="stats-grid">
            <span><b>{String(scene.nodes.length)}</b><small>Companies</small></span>
            <span><b>{String(scene.edges.length)}</b><small>Links shown</small></span>
            <span><b>{String(shownClaims)}</b><small>Filing statements</small></span>
          </div>
          <p className="stats-cutoff"><span>Knowable at</span><time dateTime={viewer.snapshot().cutoff}>
            {day(viewer.snapshot().cutoff)}</time></p>
          <p className="stats-copy">{`Showing ${shownStatuses} links for ${shownTypes || "no relationship types"}.`}</p>
          </section>
          <GraphBrowser viewer={viewer} hidden={utilityTab !== "browse"} />
        </div>
      </footer>
    </aside>
  );
}
