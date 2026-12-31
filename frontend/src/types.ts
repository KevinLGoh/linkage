// The payload `payload()` in view.py writes, and the scene the engine builds from it.

export type NodeKind = "issuer" | "counterparty";

/**
 * `aliases` are search names available at the cutoff, tickers first. `spellings` are other ways the filings write the name,
 * most used first, with `more_spellings` left unlisted. `cik` identifies the SEC registrant at that cutoff.
 */
export interface PayloadNode {
  id: string; label: string; kind: NodeKind; community: number | null; colour: number | null; aliases?: string[]; cik?: string;
  /** The name with its legal form, where the label leaves that out. */
  full_name?: string;
  ticker?: string; spellings?: string[]; more_spellings?: number;
}

export interface PayloadEdge {
  id: number; source: string; target: string; type: string; status: string; evidence_count: number; exposure: string | null;
  valid_from: string | null; valid_to: string | null; last_confirmed_at: string | null; claims: number[];
}

/** `industries` pairs a description with its member count; `from` and `split_with` pair a colour with one. */
export interface Community {
  id: number; colour: number; size: number; with_industry: number; industries: [string, number][]; central: string[];
  links: number[]; from: [number, number][]; new: number; split_with: [number, number][];
}

export interface Snapshot { cutoff: string; communities_by: string; communities: Community[]; nodes: PayloadNode[]; edges: PayloadEdge[] }

/** Columns that are null in the store are left out. */
export interface Claim {
  document_id: string; kind: string; quote: string; method?: string; role?: string; source_status?: string; exposure?: string;
  source_check?: number; valid_from?: string; valid_to?: string; raw_issuer?: string; raw_counterparty?: string;
  file?: number; fragment?: string; located?: boolean | null;
}

/** A customer or supplier a filing reports without naming: kept as a record of its filer, never a node. */
export interface Unnamed { document_id: string; issuer: string; role: string; label: string; method: string; quote: string; exposure?: string }

export interface FilingDocument {
  published_at: string; available_at: string; company?: string; accession?: string; url?: string; form?: string;
  files?: { type: string; url: string }[];
  profile?: CompanyProfile & { cik: string };
}

export interface CompanyProfile { office?: string; listings?: [string, string][]; industry?: string }
export interface CompanyLogo {
  filing: string; filing_website: string; official_site: string; brand_page: string; logo_url: string; company_domain: string;
  image?: string;
}

/** A company at any cutoff, as the search lists it: its latest name, its most links and every other name it has had. */
export interface Company { id: string; label: string; kind: NodeKind; cik?: string; degree: number; aliases: string[] }

/** One block of claims, by the filing that makes each, which dates them without reading them. */
export type ClaimBlock = Record<string, number[]>;

/** Exhibit 21 ownership, held apart because it is nearly half of a graph's links and is read only when it is shown. */
export interface Ownership {
  readonly companies: Company[]; readonly claim_blocks: ClaimBlock[];
  /** The ownership links at a cutoff and the companies only they reach. */
  snapshot(index: number): Pick<Snapshot, "nodes" | "edges">;
}

/**
 * `packed.ts` decodes each snapshot, each block of `claims`, `unnamed` and `owns` only when it is first read. `claims` finds a
 * claim by id, ownership's included, and cannot be listed.
 */
export interface Payload {
  types: string[]; community_types: string[]; legal_forms: string[]; snapshots: Snapshot[]; claims: Record<string, Claim>;
  companies: Company[]; claim_blocks: ClaimBlock[]; owns?: Ownership;
  documents: Record<string, FilingDocument>; failures: string[]; stale_after_days: number; unnamed?: Unnamed[];
  generated_at?: string;
  /** The company the page opens on; without one it opens on the whole network. */
  start?: string;
  company_reference?: Record<string, CompanyProfile>;
  /** Each company's owner today by GLEIF, whatever the cutoff; `id` only when the owner is a company here. */
  owners?: Record<string, { name: string; id?: string }>;
  company_logos?: Record<string, CompanyLogo>;
  /** Each filer another company here took over, with the date of the filing that says so. */
  successions?: Record<string, { id: string; name: string; date: string }>;
}

export interface SceneNode extends PayloadNode {
  x: number; y: number; vx: number; vy: number; degree: number; radius: number;
  /** The place around its only neighbour that the layout last gave it, or null once laid out without one. */
  slot?: { hub: string; index: number } | null;
}

/** An edge with the claims its view's range keeps. */
export interface RangedEdge extends PayloadEdge { range: number[] }

export interface SceneEdge extends RangedEdge { a: SceneNode; b: SceneNode; bend: number }

export type Item = { kind: "node"; data: SceneNode } | { kind: "edge"; data: RangedEdge };

export interface Scene {
  nodes: SceneNode[]; edges: SceneEdge[]; byId: Map<string, SceneNode>; edgeById: Map<number, SceneEdge>;
  adjacency: Map<string, RangedEdge[]>;
}

/** What the canvas reads on every frame; the viewer store owns it. */
export interface Highlight {
  hover: Item | null;
  pinned: Item | null;
  query: string;
  /** The companies the search finds, which stay lit while the rest dim; null when nothing is typed. */
  found: Set<string> | null;
  labelDensity: "key" | "more";
  community: number | null;
}
