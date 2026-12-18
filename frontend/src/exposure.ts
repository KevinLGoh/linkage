import { reporterOf } from "./naming.ts";
import type { Claim, RangedEdge, Unnamed } from "./types";

export type Metric = "revenue" | "receivables" | "purchases" | "other";

/** A share as a filing states it. `atLeast` marks a threshold ("10% or more"), which is a floor, not the share itself. */
export interface Figure { value: number; atLeast: boolean; metric: Metric; text: string }

/**
 * One stated share. On the company's own side the counterparty accounts for the share of the company's measure; on the
 * others' side the company accounts for that share of the reporter's measure. An unnamed counterparty has `other` null.
 */
export interface ExposureRow {
  other: string | null; label: string; role: string; figure: Figure; time: number; document: string; claim: number | null;
  /** Other shares the same filing states for this counterparty and measure, often for earlier years. */
  also?: number[];
  /** Other statements of the same share in the same filing that give no name or label, so they may be this counterparty. */
  repeats?: string[];
}

export interface ExposureView {
  /** The company's latest filing that states any share, and the shares it states. */
  latest: { time: number; document: string; rows: ExposureRow[] } | null;
  /** Named counterparties whose last stated share is in an earlier filing, each with that share. */
  earlier: ExposureRow[];
  /** The latest share each other filer states for the company. */
  others: ExposureRow[];
}

/** Reads the first percentage in an exposure. Text without a number, such as an XBRL concept name, gives null. */
export function parseExposure(text: string | undefined): Figure | null {
  const match = text?.match(/(\d+(?:\.\d+)?)\s*%/);
  if (!text || !match) return null;
  const lower = text.toLowerCase();
  const metric: Metric = /receivable/.test(lower) ? "receivables" : /purchas|cost of|inventor/.test(lower) ? "purchases"
    : /revenue|sales/.test(lower) ? "revenue" : "other";
  return { value: Number(match[1]), atLeast: /more than|or more|at least|greater than|\bover\b|exceed|>/.test(lower), metric, text };
}

export const METRIC_LABEL: Record<Metric, string> = { revenue: "of revenue", receivables: "of receivables", purchases: "of purchases",
  other: "" };
/** "12% of revenue", "10% or more of receivables". */
export const shareText = (figure: Figure) =>
  [`${figure.value}%${figure.atLeast ? " or more" : ""}`, METRIC_LABEL[figure.metric]].filter(Boolean).join(" ");

/**
 * Joins a statement that gives no name to a row of the same filing with the same role, measure and exact share. A threshold
 * is never joined, since many customers can pass one, and neither is a statement that gives several shares of its own.
 */
function joinRepeats(rows: ExposureRow[], nameless: Set<string>): ExposureRow[] {
  const isNameless = (row: ExposureRow) => row.other === null && nameless.has(row.label);
  const kept = new Map<string, ExposureRow>(), out: ExposureRow[] = [];
  for (const row of [...rows].sort((x, y) => Number(isNameless(x)) - Number(isNameless(y)))) {
    const key = JSON.stringify([row.role, row.figure.metric, row.figure.value]), first = kept.get(key);
    if (first && isNameless(row) && !row.figure.atLeast && !row.also?.length) { (first.repeats ??= []).push(row.label); continue; }
    if (!first && !row.figure.atLeast) kept.set(key, row);
    out.push(row);
  }
  return out;
}

const byShare = (x: ExposureRow, y: ExposureRow) => y.figure.value - x.figure.value || x.label.localeCompare(y.label);

/**
 * The shares filings state between a company and its customers and suppliers, public between `start` and the cutoff.
 * Each edge's claims are already limited to the cutoff; unnamed counterparties are limited here by `available`.
 */
export function exposureView(nodeId: string, edges: RangedEdge[], claims: Record<string, Pick<Claim, "role" | "exposure" | "document_id">>,
  claimTime: Map<number, number>, unnamed: Unnamed[], available: (document: string) => number, label: (id: string) => string,
  opts: { start: number | null; cutoff: number }): ExposureView {
  const inRange = (time: number) => Number.isFinite(time) && time <= opts.cutoff && (opts.start === null || time >= opts.start);
  const own: ExposureRow[] = [];
  const nameless = new Set<string>();
  const others = new Map<string, ExposureRow>();
  for (const edge of edges) {
    if (edge.type !== "supplies_to" || (edge.source !== nodeId && edge.target !== nodeId)) continue;
    const other = edge.source === nodeId ? edge.target : edge.source;
    for (const id of [...edge.range].sort((x, y) => x - y)) {
      const claim = claims[String(id)], time = claimTime.get(id) ?? NaN;
      const figure = claim && parseExposure(claim.exposure);
      if (!figure || !inRange(time)) continue;
      const reporter = reporterOf(edge, claim);
      const row = { other, label: label(other), role: claim.role!, figure, time, document: claim.document_id, claim: id };
      if (reporter === nodeId) own.push(row);
      else if (reporter === other && (others.get(other)?.time ?? -Infinity) < time) others.set(other, row);
    }
  }
  for (const record of unnamed) {
    const figure = parseExposure(record.exposure), time = available(record.document_id);
    if (record.issuer !== nodeId || !figure || !inRange(time)) continue;
    own.push({ other: null, label: record.label, role: record.role, figure, time, document: record.document_id, claim: null });
    // The store labels a counterparty with its whole quote when the filing gives it no name or label.
    if (record.label === record.quote) nameless.add(record.label);
  }
  if (!own.length) return { latest: null, earlier: [], others: [...others.values()].sort(byShare) };
  const time = Math.max(...own.map((row) => row.time));
  // A filing can state one counterparty's share several times and for several years, so one row per counterparty and
  // measure keeps the first exact share stated, or the threshold when it gives none, and lists the other exact shares.
  const groups = new Map<string, ExposureRow[]>();
  for (const row of own.filter((row) => row.time === time)) {
    const key = JSON.stringify([row.other ?? `unnamed:${row.label}`, row.figure.metric]);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  const rows = joinRepeats([...groups.values()].map((group) => {
    const first = group.find((row) => !row.figure.atLeast) ?? group[0];
    const also = [...new Set(group.filter((row) => !row.figure.atLeast && row.figure.value !== first.figure.value).map((row) => row.figure.value))];
    return { ...first, also };
  }), nameless);
  const document = rows[0].document;
  const named = new Set(rows.flatMap((row) => (row.other ? [row.other] : [])));
  const earlier = new Map<string, ExposureRow>();
  for (const row of own) {
    if (!row.other || named.has(row.other)) continue;
    if ((earlier.get(row.other)?.time ?? -Infinity) < row.time) earlier.set(row.other, row);
  }
  return { latest: { time, document, rows: rows.sort(byShare) }, earlier: [...earlier.values()].sort((x, y) => y.time - x.time || byShare(x, y)),
    others: [...others.values()].sort(byShare) };
}

// A cell that starts like a formula is read as text, since filing text is untrusted.
const cell = (value: string | number | boolean) => {
  const text = String(value);
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return /[",\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
};

/** The view as CSV, one row per stated share, with the filing date and document it comes from. */
export function exposureCsv(company: string, view: ExposureView, date: (time: number) => string): string {
  const header = ["company", "side", "counterparty", "role", "share_percent", "at_least", "measure", "as_stated", "also_stated_percent", "also_stated_as", "filed", "document"];
  const line = (side: string, row: ExposureRow) => [company, side, row.label, row.role, row.figure.value, row.figure.atLeast,
    row.figure.metric, row.figure.text, (row.also ?? []).join("; "), (row.repeats ?? []).join("; "), date(row.time), row.document].map(cell).join(",");
  return [header.join(","), ...(view.latest?.rows ?? []).map((row) => line("latest own filing", row)),
    ...view.earlier.map((row) => line("earlier own filing", row)), ...view.others.map((row) => line("counterparty filing", row))].join("\n") + "\n";
}
