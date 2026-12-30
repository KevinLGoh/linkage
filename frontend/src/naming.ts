// Kept free of runtime imports so `node --test` can load it without the bundler.
import type { Claim, RangedEdge } from "./types";

/** One company on one side of the split, with what the reporting filer called the other party. */
export interface Naming {
  other: string;
  roles: string[];
  statements: number;
  /** The other party has filings in the graph but does not name this company back in the links shown. */
  oneSided: boolean;
}

export interface NamingView { names: Naming[]; namedBy: Naming[] }

/** Ends a sentence with one full stop, as a company name can already end in one ("Inc."). */
export const sentence = (text: string) => text.endsWith(".") ? text : `${text}.`;
/** "a customer", "an owner". */
export const article = (word: string) => (/^[aeiou]/.test(word) ? "an " : "a ") + word;
const series = (words: string[]) => words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`;

/** What the company's own filings call the other party, such as "customer, supplier". */
export const namesLabel = (row: Pick<Naming, "roles">) => row.roles.join(", ");
/** What the other party's filings call the company, such as "Calls it a competitor and partner". */
export const namedByLabel = (row: Pick<Naming, "roles">) => `Calls it ${article(series(row.roles))}`;

/**
 * The company whose filing stated a claim. The edge type fixes which end issued it (SCHEMA.md, Edge types and direction):
 * a named customer comes from the supplier's filing, a named supplier from the customer's, and every other role from the
 * edge's source. A claim without a role has no known reporter.
 */
export function reporterOf(edge: Pick<RangedEdge, "type" | "source" | "target">, claim: Pick<Claim, "role">): string | null {
  if (!claim.role) return null;
  if (edge.type === "supplies_to") return claim.role === "customer" ? edge.source : claim.role === "supplier" ? edge.target : null;
  return edge.source;
}

/**
 * Splits a company's links into the companies its own filings name and the companies whose filings name it, counting
 * only claims in each edge's range, so the split follows the cutoff and filters the view already applies. Ownership is
 * left out: Exhibit 21 lists a filer's own subsidiaries, which says nothing about how others see it.
 */
export function namingView(nodeId: string, edges: RangedEdge[], claims: Record<string, Pick<Claim, "role">>,
  hasFilings: (id: string) => boolean, label: (id: string) => string): NamingView {
  const names = new Map<string, { roles: Set<string>; claims: Set<number> }>();
  const namedBy = new Map<string, { roles: Set<string>; claims: Set<number> }>();
  for (const edge of edges) {
    if (edge.type === "owns" || (edge.source !== nodeId && edge.target !== nodeId)) continue;
    const other = edge.source === nodeId ? edge.target : edge.source;
    if (other === nodeId) continue;
    for (const id of edge.range) {
      const claim = claims[String(id)];
      if (!claim) continue;
      const reporter = reporterOf(edge, claim);
      const side = reporter === nodeId ? names : reporter === other ? namedBy : null;
      if (!side) continue;
      const entry = side.get(other) ?? { roles: new Set<string>(), claims: new Set<number>() };
      entry.roles.add(claim.role!);
      entry.claims.add(id);
      side.set(other, entry);
    }
  }
  const list = (side: typeof names, back: typeof names, reporterFiles: (other: string) => boolean) =>
    [...side].map(([other, entry]) => ({ other, roles: [...entry.roles].sort(), statements: entry.claims.size,
      oneSided: reporterFiles(other) && !back.has(other) }))
      .sort((x, y) => y.statements - x.statements || label(x.other).localeCompare(label(y.other)));
  return {
    names: list(names, namedBy, (other) => hasFilings(other)),
    namedBy: list(namedBy, names, () => hasFilings(nodeId)),
  };
}

/**
 * Names a community by its most connected members and how many others it has, because one name alone reads as an owner.
 * `names` holds the most connected members first. They are joined by "and", since many names hold a comma themselves.
 */
export function communityLabel(names: string[], size: number): string {
  const listed = names.slice(0, 2), rest = size - listed.length;
  return `${listed.join(" and ")}${rest > 0 ? ` + ${rest}` : ""}`;
}
