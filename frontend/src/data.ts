// Every status, count and claim comes from the payload, computed in Python at each cutoff; nothing here derives them,
// so the page cannot show what was not yet public. Filing text is untrusted and only ever rendered as text.
import { readPacked } from "./packed";
import type { ClaimBlock, FilingDocument, Item, Payload, PayloadEdge, SceneNode } from "./types";

export const PALETTE = ["#5b8cff", "#62c5c3", "#db819f", "#77bd86", "#d19a65", "#7898d5", "#b987d8", "#c9c46a", "#5fa8d3",
  "#e07a5f", "#8ab17d", "#c77dff"];
export const NO_COMMUNITY = "#5d5a63";
export const STATUS_STROKE: Record<string, string> = { active: "rgba(143,209,164,.82)", stale: "rgba(170,166,180,.48)",
  ended: "rgba(224,133,124,.78)", conflicted: "rgba(227,185,96,.82)", proposed: "rgba(127,167,224,.72)" };
export const TYPE_STROKE: Record<string, string> = { competes_with: "rgba(219,129,159,.66)", partners_with: "rgba(119,189,134,.68)",
  owns: "rgba(120,152,213,.64)" };
export const TYPE_LABEL: Record<string, string> = { supplies_to: "Supplies to", owns: "Owns", competes_with: "Competes with",
  partners_with: "Partners with" };
/** A status in words a reader needs no key for; "stale" is only the data's own name. */
export const statusLabel = (status: string) => {
  if (status === "stale") return "Not confirmed recently";
  const words = status.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};
const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
export const statusesText = (statuses: Iterable<string>) => [...statuses].map((status) => lowerFirst(statusLabel(status))).join(" and ");
/** What a link not confirmed recently is, for beside the counts that include it. */
export const staleMeaning = (days: number) => `“Not confirmed recently” means no filing has confirmed the link in the last ${days} days. It may still be current.`;
export const relationshipLabel = ({ type, status }: Pick<PayloadEdge, "type" | "status">) =>
  `${TYPE_LABEL[type] || type} (${lowerFirst(statusLabel(status))})`;
const CLAIM_KIND: Record<string, string> = { asserts: "States the link", terminates: "Says it ended", negates: "Denies the link",
  proposes: "Says it is planned" };
export const claimKindLabel = (kind: string) => CLAIM_KIND[kind] || kind;
const CLAIM_METHOD: Record<string, string> = { llm: "Found by a language model", xbrl: "Found in the filing’s tagged data",
  ex21: "Found in the list of subsidiaries", text: "Found by text rules", table: "Found by table rules" };
/** How the link was found in its filing. A method with no wording here shows its own name, never another's. */
export const claimMethodLabel = (method: string) => CLAIM_METHOD[method] || `Found by ${method}`;
export const DIRECTED = new Set(["supplies_to", "owns"]);

/** Filers' own reports are loaded; a registrant files with the SEC but only others' reports name it. */
export const kindOf = (node: { kind: string; cik?: string }) =>
  node.kind === "issuer" ? "issuer" : node.cik ? "registrant" : "counterparty";
const KIND_LABEL = { issuer: "SEC filer", registrant: "SEC registrant", counterparty: "Mentioned in filings" };
export const kindLabel = (node: { kind: string; cik?: string }) => KIND_LABEL[kindOf(node)];
export const companyInitials = (name: string) => {
  const words = name.match(/[\p{L}\p{N}]+/gu) || [];
  return (words.length > 1 ? words.slice(0, 2).map((word) => word[0]).join("") : words[0]?.slice(0, 2) || "–").toUpperCase();
};

export function companyLogo(logos: Payload["company_logos"], id: string) {
  const url = logos?.[id]?.image;
  return typeof url === "string" && /^data:image\/(?:png|jpeg|webp|svg\+xml);base64,/.test(url) ? url : undefined;
}

/** Find each field's most recent filing available at the selected cutoff. */
export function filedCompanyDetails(data: Payload, cik: string, cutoff: string) {
  const at = Date.parse(cutoff);
  let office: FilingDocument | undefined, exchange: FilingDocument | undefined;
  for (const doc of Object.values(data.documents)) {
    const date = Date.parse(doc.available_at);
    if (doc.profile?.cik !== cik || !(date <= at)) continue;
    if (doc.profile.office && (!office || date > Date.parse(office.available_at))) office = doc;
    if (doc.profile.listings?.length && (!exchange || date > Date.parse(exchange.available_at))) exchange = doc;
  }
  return { office, exchange };
}

/**
 * The payload `page()` in view.py writes into the `graph-data` script, or null on a page that was never filled, whose
 * script still holds the build's placeholder comment.
 */
export function readPayload(): Payload | null {
  const text = (document.getElementById("graph-data")?.textContent ?? "").trim();
  if (!text || text.startsWith("/*")) return null;
  return readPacked(text);
}

export const hash = (text: string) => { let h = 0; for (const c of text) h = ((h << 5) - h + c.charCodeAt(0)) | 0; return Math.abs(h); };
export const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "";
export const keyOf = (item: Item | null) => item ? `${item.kind}:${item.data.id}` : "";
export const colourOf = (node: SceneNode) =>
  node.colour === null || node.colour === undefined ? NO_COMMUNITY : PALETTE[node.colour % PALETTE.length];
export const swatchColour = (colour: number) => PALETTE[colour % PALETTE.length];
export const isNewYear = (iso: string) => iso.slice(5, 19) === "01-01T00:00:00";
export const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));

/** When each claim became public: its document's `available_at`, in milliseconds. */
export const claimTimes = (blocks: ClaimBlock[], documents: Payload["documents"]) =>
  new Map(blocks.flatMap((block) => Object.entries(block)).flatMap(([document, ids]) => {
    const time = Date.parse(documents[document]?.available_at ?? "");
    return ids.map((id): [number, number] => [id, time]);
  }));
