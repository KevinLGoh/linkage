import { amountText, parseExposure, type Figure } from "./exposure.ts";
import { article, reporterOf } from "./naming.ts";
import type { Claim, RangedEdge } from "./types";

export type ChangeKind = "first_named" | "confirmed" | "proposed" | "ended" | "denied" | "exposure" | "stale";
export type Side = "own" | "others" | null;

/** One dated change around a company. `side` says whose filing reported it; a stale link has no reporter. */
export interface Change {
  time: number; kind: ChangeKind; side: Side; edgeId: number; type: string; other: string; claim: number | null;
  role?: string; before?: Figure; after?: Figure;
}

const DAY = 86_400_000;
interface Stated { figure: Figure; claim: number }
interface Reported { asserted: boolean; proposed: boolean; times: Set<string>; shares: Map<string, Map<number, Stated>> }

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
    const seen = new Map<string, Reported>();
    for (const id of ordered) {
      const claim = claims[String(id)], time = claimTime.get(id)!;
      const reporter = reporterOf(edge, claim);
      const side: Side = reporter === nodeId ? "own" : reporter === other ? "others" : null;
      if (!side) continue;
      const key = `${side}:${claim.role}`;
      const state = seen.get(key) ?? { asserted: false, proposed: false, times: new Set<string>(), shares: new Map() };
      seen.set(key, state);
      const add = (kind: ChangeKind) => {
        if (inRange(time)) changes.push({ time, kind, side, edgeId: edge.id, type: edge.type, other, claim: id, role: claim.role });
      };
      // One filing often states the same thing several times, so each kind counts once per filing date.
      const repeated = state.times.has(`${claim.kind}:${time}`);
      state.times.add(`${claim.kind}:${time}`);
      if (claim.kind === "terminates") { if (!repeated) add("ended"); }
      else if (claim.kind === "negates") { if (!repeated) add("denied"); }
      else if (claim.kind === "proposes") { if (!state.proposed) add("proposed"); state.proposed = true; }
      else if (claim.kind === "asserts") {
        if (!state.asserted) add("first_named");
        else if (!repeated) add("confirmed");
        state.asserted = true;
        const figure = parseExposure(claim.exposure);
        if (!figure) continue;
        // One share per measure and filing date, the first exact one, since a filing also restates earlier years.
        // Shares of an unrecognised measure compare only when they are worded alike, as they may measure different things.
        const measure = figure.metric === "other" ? `other:${figure.text.toLowerCase().replace(/[\d.%\s]+/g, " ").trim()}` : figure.metric;
        const dated = state.shares.get(measure) ?? new Map<number, Stated>();
        state.shares.set(measure, dated);
        const held = dated.get(time);
        if (!held || (held.figure.atLeast && !figure.atLeast)) dated.set(time, { figure, claim: id });
      }
    }
    for (const [key, { shares }] of seen) for (const dated of shares.values()) {
      const [side, role] = [key.slice(0, key.indexOf(":")) as Side, key.slice(key.indexOf(":") + 1)];
      let before: Figure | null = null;
      for (const [time, { figure, claim }] of dated) {
        if (before && before.value !== figure.value && inRange(time))
          changes.push({ time, kind: "exposure", side, edgeId: edge.id, type: edge.type, other, claim, role, before, after: figure });
        before = figure;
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

/** The kinds counted above the timeline, which also filter it. */
export const COUNTED = ["first_named", "ended", "exposure"] as const;
export type CountedKind = typeof COUNTED[number];

/** First reports and exposure changes by event, and endings by relationship, since several filings can report one ending. */
export function changeCounts(changes: Change[]): Record<CountedKind, number> {
  const of = (kind: CountedKind) => changes.filter((change) => change.kind === kind);
  return { first_named: of("first_named").length, ended: new Set(of("ended").map((change) => change.edgeId)).size, exposure: of("exposure").length };
}

/** Changes sorted by time, split into runs of one calendar day. */
export function byDay(changes: Change[]): { date: string; changes: Change[] }[] {
  const days: { date: string; changes: Change[] }[] = [];
  for (const change of changes) {
    const date = new Date(change.time).toISOString().slice(0, 10);
    if (days.at(-1)?.date === date) days.at(-1)!.changes.push(change); else days.push({ date, changes: [change] });
  }
  return days;
}

/**
 * What changed, as a sentence. `company` and `other` are display names. The role is what the reporting filer called the
 * other party, so it describes `other` on the company's own side and the company on the others' side. The timeline heads
 * each change with `other`, so only a sentence about the company names its subject.
 */
export function describeChange(change: Change, company: string, other: string, staleAfterDays: number): string {
  const role = article(change.role ?? "counterparty");
  const own = change.side === "own";
  const [subject, reporter] = own ? [other, company] : [company, other];
  const says = (text: string) => own ? text.charAt(0).toUpperCase() + text.slice(1) : `${company} ${text}`;
  switch (change.kind) {
    case "first_named": return says(`first reported as ${role}`);
    case "confirmed": return says(`reported again as ${role}`);
    case "proposed": return says(`reported as a proposed ${change.role}`);
    case "ended": return says(`reported as no longer ${role}`);
    case "denied": return says(`reported as not ${role}`);
    case "exposure": {
      const { metric } = change.after!;
      const share = metric === "other" ? `${subject}’s stated share` : `${subject}’s share of ${reporter}’s ${metric}`;
      return `${share} changed from ${amountText(change.before!)} to ${amountText(change.after!)}`;
    }
    case "stale": return `No filing has confirmed this link for ${staleAfterDays} days`;
  }
}
