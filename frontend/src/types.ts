// The payload `payload()` in view.py writes, and the scene the engine builds from it.

export type NodeKind = "issuer" | "counterparty";

/**
 * `aliases`, left out when empty, are the other names the company can be searched by at that cutoff, tickers first. `cik`,
 * only on a counterparty, is the SEC registrant it was at that cutoff, whose own filings the graph does not load.
 */
export interface PayloadNode {
  id: string; label: string; kind: NodeKind; community: number | null; colour: number | null; aliases?: string[]; cik?: string;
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
}

export interface Payload {
  types: string[]; community_types: string[]; snapshots: Snapshot[]; claims: Record<string, Claim>;
  documents: Record<string, FilingDocument>; failures: string[]; stale_after_days: number; unnamed?: Unnamed[];
  generated_at?: string;
}

export interface SceneNode extends PayloadNode { x: number; y: number; vx: number; vy: number; degree: number; radius: number }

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
