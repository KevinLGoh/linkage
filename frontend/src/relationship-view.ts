import { DIRECTED } from "./data";
import type { RangedEdge } from "./types";

export interface CompanyPair {
  key: string;
  source: string;
  target: string;
  edges: RangedEdge[];
  statements: number;
  statuses: string[];
}

function pairKey(source: string, target: string, type: string) {
  return JSON.stringify(DIRECTED.has(type) ? [source, target] : [source, target].sort());
}

/** A pair can have separate filing evidence from each reporter. Keep both records and count each statement once. */
export function companyPairs(edges: RangedEdge[], type: string): Map<string, CompanyPair> {
  const groups = new Map<string, RangedEdge[]>();
  for (const edge of edges) {
    if (edge.type !== type) continue;
    const key = pairKey(edge.source, edge.target, type);
    const group = groups.get(key);
    if (group) group.push(edge); else groups.set(key, [edge]);
  }
  return new Map([...groups].map(([key, group]) => {
    const { source, target } = group[0];
    return [key, { key, source, target, edges: group,
      statements: new Set(group.flatMap((edge) => edge.range)).size,
      statuses: [...new Set(group.map((edge) => edge.status))].sort() }];
  }));
}
