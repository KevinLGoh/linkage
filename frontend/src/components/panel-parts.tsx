import { day, statusesText, swatchColour, TYPE_LABEL } from "../data";
import { communityLabel } from "../naming";
import type { Community, RangedEdge, Snapshot } from "../types";
import type { Viewer } from "../viewer";

export const Swatch = ({ colour }: { colour: number }) => <i className="dot" style={{ background: swatchColour(colour) }} />;
export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
export const companies = (count: number) => `${count} ${count === 1 ? "company" : "companies"}`;
export const filingLink = (url: string | undefined) => url?.startsWith("https://www.sec.gov/") ? url.split("#")[0] : null;
export const nodeName = (viewer: Viewer, id: string) => viewer.scene.byId.get(id)?.label || id.split(":").slice(1).join(":");

// Every community value comes from the snapshot; the page only looks them up by colour and names their members.
export const groupOf = (snap: Snapshot, colour: number | null | undefined) =>
  colour === null || colour === undefined ? undefined : (snap.communities || []).find((group) => group.colour === colour);
export const labelIn = (snap: Snapshot, id: string) => snap.nodes.find((node) => node.id === id)?.label || id.split(":").slice(1).join(":");
export const groupNames = (snap: Snapshot, group: Community) => group.central.map((id) => labelIn(snap, id));
export const groupTitle = (snap: Snapshot, group: Community) => communityLabel(groupNames(snap, group), group.size);
export const possessive = (name: string) => `${name}${/s$/i.test(name) ? "’" : "’s"}`;

/** Opens a relationship and, when a claim is given, brings its quote into view. */
export function openRelationship(viewer: Viewer, edge: RangedEdge, origin: string, claim: number | null = null) {
  viewer.pin({ kind: "edge", data: edge }, origin);
  // The evidence is drawn by the next frame, so only the one after can scroll to it.
  if (claim !== null) requestAnimationFrame(() => requestAnimationFrame(() =>
    document.getElementById(`claim-${claim}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" })));
}

/** The period and the graph filters that decide what a company's panel can show. */
export function ResultScope({ viewer, nodeId, types }: { viewer: Viewer; nodeId: string; types: string[] }) {
  const { ui } = viewer, snap = viewer.snapshot();
  const community = groupOf(snap, ui.community);
  const shownTypes = types.filter((type) => viewer.relationshipTypes.has(type)).map((type) => TYPE_LABEL[type] || type);
  const filters = [
    ui.statuses ? `Status: ${statusesText(ui.statuses)}` : "All statuses",
    shownTypes.length ? `Type: ${shownTypes.join(", ").toLowerCase()}` : "No matching relationship types",
    ui.minimumEvidence > 1 && `${ui.minimumEvidence} or more statements`,
    ui.scope !== "all" && (ui.scope === "within" ? "Within communities" : "Between communities"),
    ui.changesOnly && "Changed since the previous period",
    community && `Community: ${groupTitle(snap, community)}`,
    ui.focus && ui.focus.id !== nodeId && `Links around ${viewer.label(ui.focus.id)}`,
  ].filter((text): text is string => Boolean(text));
  return <ul className="result-scope" aria-label="Period and graph filters">
    <li className="result-period">{ui.from === null || ui.playhead !== null ? `Up to ${day(snap.cutoff)}` : viewer.rangeLabel()}</li>
    {filters.map((text) => <li key={text}>{text}</li>)}
  </ul>;
}
