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
  /** Named counterparties whose last stated shares are in an earlier filing, each with those shares. */
  earlier: ExposureRow[];
  /** The shares each other filer states for the company in its latest filing with a figure. */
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

export const amountText = (figure: Figure) => `${figure.value}%${figure.atLeast ? " or more" : ""}`;
/** "12% of Acme’s revenue", "10% or more of Acme’s receivables", where `owner` is the filer whose total it is. */
export const shareText = (figure: Figure, owner: string) => figure.metric === "other"
  ? `${amountText(figure)}, stated by ${owner} as “${figure.text}”` : `${amountText(figure)} of ${owner}’s ${figure.metric}`;

const METRICS: Metric[] = ["revenue", "receivables", "purchases", "other"];
/** The rows of each measure that has any, revenue first, keeping the rows' order. */
export const byMetric = (rows: ExposureRow[]): [Metric, ExposureRow[]][] =>
  METRICS.map((metric): [Metric, ExposureRow[]] => [metric, rows.filter((row) => row.figure.metric === metric)]).filter(([, group]) => group.length);

/**
 * A filing can state one counterparty's share several times and for several years, so one row per counterparty and measure
 * keeps the first exact share stated, or the threshold when it gives none, and lists the other exact shares.
 */
function onePerMeasure(rows: ExposureRow[]): ExposureRow[] {
  const groups = new Map<string, ExposureRow[]>();
  for (const row of rows) {
    const key = JSON.stringify([row.other ?? `unnamed:${row.label}`, row.figure.metric]);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return [...groups.values()].map((group) => {
    const first = group.find((row) => !row.figure.atLeast) ?? group[0];
    const also = [...new Set(group.filter((row) => !row.figure.atLeast && row.figure.value !== first.figure.value).map((row) => row.figure.value))];
    return { ...first, also };
  });
}

/** Each named counterparty's rows from the latest filing that states any share for it. */
function latestPerCompany(rows: ExposureRow[]): ExposureRow[] {
  const last = new Map<string | null, number>();
  for (const row of rows) last.set(row.other, Math.max(last.get(row.other) ?? -Infinity, row.time));
  return onePerMeasure(rows.filter((row) => row.time === last.get(row.other)));
}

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
  const stated: ExposureRow[] = [];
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
      else if (reporter === other) stated.push(row);
    }
  }
  for (const record of unnamed) {
    const figure = parseExposure(record.exposure), time = available(record.document_id);
    if (record.issuer !== nodeId || !figure || !inRange(time)) continue;
    own.push({ other: null, label: record.label, role: record.role, figure, time, document: record.document_id, claim: null });
    // The store labels a counterparty with its whole quote when the filing gives it no name or label.
    if (record.label === record.quote) nameless.add(record.label);
  }
  const others = latestPerCompany(stated).sort(byShare);
  if (!own.length) return { latest: null, earlier: [], others };
  const time = Math.max(...own.map((row) => row.time));
  const rows = joinRepeats(onePerMeasure(own.filter((row) => row.time === time)), nameless);
  const document = rows[0].document;
  const named = new Set(rows.flatMap((row) => (row.other ? [row.other] : [])));
  const earlier = latestPerCompany(own.filter((row) => row.other && !named.has(row.other)));
  return { latest: { time, document, rows: rows.sort(byShare) }, earlier: earlier.sort((x, y) => y.time - x.time || byShare(x, y)), others };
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
