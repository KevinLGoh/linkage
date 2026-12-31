import { day } from "../data";
import { usePanel } from "../panels";
import type { Community, PayloadEdge, RangedEdge, SceneNode } from "../types";
import type { Viewer } from "../viewer";
import { companies, groupOf, groupTitle, labelIn, plural, possessive, Swatch } from "./panel-parts";
import { Button } from "./ui/button";
import { KeptDetails } from "./ui/kept-details";
import { StatusBadge } from "./ui/status-badge";

const SHOWN_INDUSTRIES = 4;
const COMPACT_ROWS = 3;

const industryText = (industries: Community["industries"]) => industries.map(([name, n]) => `${name} (${n})`).join(", ");

/** The commonest industries first, with the rest behind a toggle because a large community can span dozens. */
function IndustryList({ viewer, group }: { viewer: Viewer; group: Community }) {
  const [all, setAll] = usePanel(viewer, `inspector.industries:${group.colour}`, false);
  const hidden = group.industries.length - SHOWN_INDUSTRIES;
  return <>{`${industryText(all ? group.industries : group.industries.slice(0, SHOWN_INDUSTRIES))}${hidden > 0 && !all ? ", …" : "."}`}
    {hidden > 0 && <> <button type="button" className="text-toggle" aria-expanded={all} onClick={() => setAll(!all)}>
      {all ? "Show fewer" : `Show ${hidden} more`}</button></>}</>;
}

/** Shown when a community is isolated and nothing is selected. */
export function CommunityPanel({ viewer }: { viewer: Viewer }) {
  const snap = viewer.snapshot();
  const selected = groupOf(snap, viewer.ui.community);
  if (!selected) return null;
  const meta = new Map(snap.nodes.map((node) => [node.id, node]));
  const external = snap.edges.filter((edge) => {
    const source = meta.get(edge.source)?.colour, target = meta.get(edge.target)?.colour;
    return (source === selected.colour || target === selected.colour) && source !== target;
  }).length;
  const central = selected.central.flatMap((id) => viewer.scene.byId.get(id) ?? []);
  return <>
    <div className="note-heading"><h1>{groupTitle(snap, selected)}</h1><MembershipNote viewer={viewer} /></div>
    <div className="note-actions"><Button variant="outline" size="sm" onClick={() => viewer.setCommunity(selected.colour)}>
      Return to full graph</Button></div>
    <div className="note-body">
      <dl className="facts"><dt>Companies</dt><dd>{selected.size}</dd><dt>External links</dt><dd>{external}</dd>
        <dt>Industry coverage</dt><dd>{`${selected.with_industry} of ${selected.size}`}</dd></dl>
      {selected.industries.length > 0 && <><h2>Industries</h2><p><IndustryList viewer={viewer} group={selected} /></p></>}
      {central.length > 0 && <><h2>Leading companies</h2><ul className="link-list">{central.map((node) =>
        <li key={node.id}><button type="button" onClick={() => viewer.pin({ kind: "node", data: node })}>
          <span className="name">{node.label}</span><span className="count">{plural(node.degree, "link")}</span>
        </button></li>)}</ul></>}
    </div>
  </>;
}

const MembershipNote = ({ viewer, named = false }: { viewer: Viewer; named?: boolean }) =>
  <p>{`${named ? "Its most connected members are named here. " : ""}Companies are grouped by their supply links, whether or not confirmed recently, up to ${day(viewer.snapshot().cutoff)}.`}</p>;

function CommunityOverview({ viewer, group, title, compact = false }: { viewer: Viewer; group: Community; title: string; compact?: boolean }) {
  const snap = viewer.snapshot(), isolated = viewer.ui.community === group.colour;
  const rest = group.size - group.central.length;
  return <>
    <div className="community-lead">
      <h2>{title}</h2>
      <Button variant="outline" size="sm" onClick={() => isolated ? viewer.setCommunity(group.colour) : viewer.showCommunity(group.colour)}>
        {isolated ? "Show all communities" : "Show community on graph"}</Button>
    </div>
    <div className="community-label"><Swatch colour={group.colour} />
      <ul className="community-members" aria-label="Most connected members">{group.central.map((id) => <li key={id}>
        <button type="button" className="text-toggle" onClick={() => viewer.selectCompany(id)}>{labelIn(snap, id)}</button></li>)}
        {rest > 0 && <li>{`+ ${rest} more`}</li>}</ul></div>
    {!compact && <MembershipNote viewer={viewer} named />}
    <h3>Leading industries</h3>
    {group.industries.length ? <p>{compact ? `${industryText(group.industries.slice(0, COMPACT_ROWS))}. ` : <><IndustryList viewer={viewer} group={group} /><br /></>}
      <small>{`${group.with_industry} of ${companies(group.size)} ${group.with_industry === 1 ? "has" : "have"} industry data.`}</small></p>
      : <p>No member has industry data.</p>}
  </>;
}

function MembershipHistory({ viewer, group }: { viewer: Viewer; group: Community }) {
  const snap = viewer.snapshot(), index = viewer.snapshotIndex();
  if (index === 0) return null;
  const before = viewer.data.snapshots[index - 1];
  const earlier = (colour: number) => { const old = groupOf(before, colour); return old ? groupTitle(before, old) : "an earlier community"; };
  return <section>
    <h2>Compared with {day(before.cutoff)}</h2>
    <p>Where this community’s members were at the previous cutoff.</p>
    <ul className="lineage">
      {group.from.map(([colour, n]) => <li key={colour}><Swatch colour={colour} />{`${n} from ${earlier(colour)}`}</li>)}
      {group.new > 0 && <li>{`${group.new} in no community then`}</li>}
    </ul>
    {group.split_with.length > 0 && <><p>{`Other members of ${earlier(group.from[0][0])} are now in these communities.`}</p>
      <ul className="lineage">{group.split_with.map(([colour, n]) => <li key={colour}><Swatch colour={colour} />
        {`${n} now in ${groupTitle(snap, groupOf(snap, colour)!)}`}</li>)}</ul></>}
  </section>;
}

function KeyLinks({ viewer, group }: { viewer: Viewer; group: Community }) {
  const snap = viewer.snapshot();
  if (!group.links.length) return null;
  return <KeptDetails viewer={viewer} slot="inspector.community-links" className="earlier">
    <summary>{`Links between the most connected members (${group.links.length})`}</summary>
    <ul className="link-list">{group.links.map((id) => {
      const edge = viewer.scene.edgeById.get(id), row = (edge ?? snap.edges.find((other) => other.id === id)) as PayloadEdge;
      const text = `${labelIn(snap, row.source)} → ${labelIn(snap, row.target)}`;
      return <li key={id}>{edge ? <button type="button" onClick={() => viewer.pin({ kind: "edge", data: edge })}>
        <span className="name">{text}</span><StatusBadge status={edge.status} /></button> : <span className="name">{text}</span>}</li>;
    })}</ul>
  </KeptDetails>;
}

const NO_GROUP = "in no community at this cutoff, because it has too few supply links to group.";

/** The community a company belongs to at the cutoff, then where its members were at the one before. */
export function CompanyCommunity({ viewer, node }: { viewer: Viewer; node: SceneNode }) {
  const group = groupOf(viewer.snapshot(), node.colour);
  return <section className="note-body community-panel">
    {group ? <><CommunityOverview viewer={viewer} group={group} title={`${possessive(node.label)} community`} /><KeyLinks viewer={viewer} group={group} /></>
      : <><p>{`${node.label} is ${NO_GROUP}`}</p><MembershipNote viewer={viewer} /></>}
    {group && <MembershipHistory viewer={viewer} group={group} />}
  </section>;
}

/** One summary when both ends share a community, otherwise a compact one for each. */
export function RelationshipCommunity({ viewer, edge }: { viewer: Viewer; edge: RangedEdge }) {
  const snap = viewer.snapshot();
  const ends = [...new Set([edge.source, edge.target])].map((id) =>
    ({ id, name: viewer.label(id), group: groupOf(snap, viewer.scene.byId.get(id)?.colour) }));
  const shared = ends.every(({ group }) => group && group === ends[0].group) ? ends[0].group : undefined;
  return <div className="note-body community-panel">
    {shared ? <>
      <p>{`${ends.map(({ name }) => name).join(" and ")} ${ends.length > 1 ? "are in the same community" : "is in this community"}.`}</p>
      <CommunityOverview viewer={viewer} group={shared} title={ends.length > 1 ? "Shared community" : `${possessive(ends[0].name)} community`} />
    </> : <><div className="community-pair">{ends.map(({ id, name, group }) => <section key={id}>
      {group ? <CommunityOverview viewer={viewer} group={group} title={`${possessive(name)} community`} compact />
        : <p>{`${name} is ${NO_GROUP}`}</p>}
    </section>)}</div><MembershipNote viewer={viewer} /></>}
  </div>;
}
