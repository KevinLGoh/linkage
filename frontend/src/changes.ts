import { article, reporterOf } from "./naming.ts";
import type { Claim, RangedEdge } from "./types";

export type ChangeKind = "first_named" | "confirmed" | "proposed" | "ended" | "denied" | "exposure" | "stale";
export type Side = "own" | "others" | null;

/** One dated change around a company. `side` says whose filing reported it; a stale link has no reporter. */
export interface Change {
  time: number; kind: ChangeKind; side: Side; edgeId: number; type: string; other: string; claim: number | null;
  role?: string; before?: string; after?: string;
}

const DAY = 86_400_000;
// Only a stated percentage counts: wording such as "major" or "primarily", or "named", changes without any figure changing.
const percent = (exposure: string | undefined) => {
  const match = exposure?.match(/(\d+(?:\.\d+)?)\s*%/);
  return match ? Number(match[1]) : null;
};

/**
 * The changes around a company that became public between `start` and the cutoff, newest first. Each edge's `claims` holds
 * only what was public by the cutoff, so "first named" is the first statement ever made, not the first in the range.
 * Ownership is left out, as in the names and named-by split.
 */
export function companyChanges(nodeId: string, edges: RangedEdge[], claims: Record<string, Pick<Claim, "role" | "kind" | "exposure">>,
  claimTime: Map<number, number>, opts: { start: number | null; staleAfterDays: number }): Change[] {
  const changes: Change[] = [];
  const inRange = (time: number) => opts.start === null || time >= opts.start;
  for (const edge of edges) {
    if (edge.type === "owns" || (edge.source !== nodeId && edge.target !== nodeId)) continue;
    const other = edge.source === nodeId ? edge.target : edge.source;
    if (other === nodeId) continue;
    const ordered = edge.claims.filter((id) => claims[String(id)] && Number.isFinite(claimTime.get(id)))
      .sort((x, y) => claimTime.get(x)! - claimTime.get(y)! || x - y);
    const seen = new Map<string, { asserted: boolean; proposed: boolean; exposure: { text: string; value: number } | null; times: Set<number> }>();
    for (const id of ordered) {
      const claim = claims[String(id)], time = claimTime.get(id)!;
      const reporter = reporterOf(edge, claim);
      const side: Side = reporter === nodeId ? "own" : reporter === other ? "others" : null;
      if (!side) continue;
      const key = `${side}:${claim.role}`;
      const state = seen.get(key) ?? { asserted: false, proposed: false, exposure: null, times: new Set<number>() };
      seen.set(key, state);
      const add = (kind: ChangeKind, extra: Partial<Change> = {}) => {
        if (inRange(time)) changes.push({ time, kind, side, edgeId: edge.id, type: edge.type, other, claim: id, role: claim.role, ...extra });
      };
      if (claim.kind === "terminates") add("ended");
      else if (claim.kind === "negates") add("denied");
      else if (claim.kind === "proposes") { if (!state.proposed) add("proposed"); state.proposed = true; }
      else if (claim.kind === "asserts") {
        // One filing often states a link several times, so a confirmation counts once per filing date.
        if (!state.asserted) add("first_named");
        else if (!state.times.has(time)) add("confirmed");
        state.asserted = true;
        state.times.add(time);
        const value = percent(claim.exposure);
        if (value === null) continue;
        if (state.exposure && value !== state.exposure.value) add("exposure", { before: state.exposure.text, after: claim.exposure });
        state.exposure = { text: claim.exposure!, value };
      }
    }
    const confirmed = edge.last_confirmed_at ? Date.parse(edge.last_confirmed_at) : NaN;
    if (edge.status === "stale" && Number.isFinite(confirmed)) {
      const time = confirmed + opts.staleAfterDays * DAY;
      if (inRange(time)) changes.push({ time, kind: "stale", side: null, edgeId: edge.id, type: edge.type, other, claim: null });
    }
  }
  return changes.sort((x, y) => y.time - x.time || x.edgeId - y.edgeId || (x.claim ?? 0) - (y.claim ?? 0));
}

/**
 * One change as a sentence. `company` and `other` are display names; the role is what the reporting filer called the other
 * party, so on the others' side it is what they call the company.
 */
export function describeChange(change: Change, company: string, other: string, typeLabel: string, staleAfterDays: number): string {
  const role = article(change.role ?? "counterparty");
  const own = change.side === "own";
  switch (change.kind) {
    case "first_named": return own ? `${company} names ${other} as ${role}` : `${other} names ${company} as ${role}`;
    case "confirmed": return own ? `${company} names ${other} as ${role} again` : `${other} names ${company} as ${role} again`;
    case "proposed": return own ? `${company} reports ${other} as a proposed ${change.role}` : `${other} reports ${company} as a proposed ${change.role}`;
    case "ended": return own ? `${company} says ${other} is no longer ${role}` : `${other} says ${company} is no longer ${role}`;
    case "denied": return own ? `${company} denies that ${other} is ${role}` : `${other} denies that ${company} is ${role}`;
    case "exposure": return own ? `${company} changes its stated exposure to ${other} from ${change.before} to ${change.after}`
      : `${other} changes its stated exposure to ${company} from ${change.before} to ${change.after}`;
    case "stale": return `No filing has confirmed the ${typeLabel.toLowerCase()} link with ${other} for ${staleAfterDays} days`;
  }
}
