import { reporterOf } from "./naming.ts";
import type { Claim, RangedEdge, Unnamed } from "./types";

export type Metric = "revenue" | "receivables" | "purchases" | "other";

/**
 * A share as recorded from a filing. `amount` keeps its bound, such as "10% or more", and `value` is its first percentage.
 * `bounded` marks a bound or a range, whose value is not the share itself, and `atLeast` a floor with no ceiling.
 */
export interface Figure { value: number; amount: string; bounded: boolean; atLeast: boolean; metric: Metric; text: string }

/**
 * One stated share. On the company's own side the counterparty accounts for the share of the company's measure; on the
 * others' side the company accounts for that share of the reporter's measure. An unnamed counterparty has `other` null.
 */
export interface ExposureRow {
  other: string | null; label: string; role: string; figure: Figure; time: number; document: string; claim: number | null;
  quote: string;
  /** Set when the filing gives the counterparty no name or label, so `label` is the whole quote. */
  nameless?: boolean;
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

const NUMBER = String.raw`(?<![\w.])\d{1,3}(?:\.\d+)?`;
const UNIT = String.raw`\s*(?:%|per\s?cent\b)`;
const FLOOR = String.raw`(?<![a-z])(?:(?:more|greater|higher) than|(?:not|no) less than|at least|over|above|exceed(?:s|ed|ing)?|in excess of|>=?|≥)\s*`;
const CEILING = String.raw`(?<![a-z])(?:(?:not|no) (?:more|greater) than|(?:less|fewer|lower) than|at most|up to|under|below|<=?|≤)\s*`;
const ABOUT = String.raw`(?:approximately|about|nearly|almost|roughly|around)\s+`;
const AMOUNT = [
  String.raw`(?<range>(?:${FLOOR}(?<low>${NUMBER})${UNIT}(?:,| and| but|, but|, and)\s*${CEILING}|between (?<from>${NUMBER})(?:${UNIT})? and |(?<start>${NUMBER})(?:${UNIT})?\s*(?:to|-|–|—)\s*)(?<high>\d{1,3}(?:\.\d+)?)${UNIT}(?:,? inclusive)?)`,
  String.raw`(?:(?<ceiling>${CEILING})|(?<floor>${FLOOR})|${ABOUT})?(?<value>${NUMBER})${UNIT}(?:(?<more> (?:or|and) (?:more|greater|above|over|higher))|(?<less> (?:or|and) (?:less|fewer|below|under|lower)))?`,
].join("|");

interface Amount { value: number; high: number | null; bounded: boolean; atLeast: boolean; text: string; index: number }

function amounts(text: string): Amount[] {
  return [...text.matchAll(new RegExp(AMOUNT, "gi"))].flatMap((match): Amount[] => {
    const part = match.groups!, at = { text: match[0], index: match.index };
    if (!part.range) return [{ ...at, value: Number(part.value), high: null, atLeast: Boolean(part.floor || part.more),
      bounded: Boolean(part.floor || part.more || part.ceiling || part.less) }];
    return [{ ...at, value: Number(part.low ?? part.from ?? part.start), high: Number(part.high), atLeast: false, bounded: true }];
  });
}

const SYMBOLS: Record<string, string> = { ">": "more than ", ">=": "at least ", "≥": "at least ", "<": "less than ", "<=": "at most ", "≤": "at most " };
const tidyAmount = (text: string) => text.toLowerCase().replace(/(?:[<>]=?|[≤≥])\s*/g, (symbol) => SYMBOLS[symbol.trim()])
  .replace(/exceed(?:s|ed|ing)?/, "more than").replace(/\s*(?:%|per\s?cent\b)/g, "%");

/** Reads the first percentage in an exposure. Text without a number, such as an XBRL concept name, gives null. */
export function parseExposure(text: string | undefined): Figure | null {
  const first = text && amounts(text)[0];
  if (!text || !first) return null;
  const lower = text.toLowerCase();
  const metric: Metric = /receivable/.test(lower) ? "receivables" : /purchas|cost of|inventor/.test(lower) ? "purchases"
    : /revenue|sales/.test(lower) ? "revenue" : "other";
  return { value: first.value, amount: tidyAmount(first.text), bounded: first.bounded, atLeast: first.atLeast, metric, text };
}

/** Splits a quote around the figure recorded from it, or gives null when the quote does not state that percentage. */
export function splitQuote(quote: string, figure: Figure): [before: string, amount: string, after: string] | null {
  const found = amounts(quote), wanted = amounts(figure.text)[0];
  const match = found.find((amount) => amount.value === wanted?.value && amount.high === wanted.high);
  return match ? [quote.slice(0, match.index), match.text, quote.slice(match.index + match.text.length)] : null;
}

/** Whether the share may be of something other than the filer's whole total, or not the counterparty's alone. */
export const needsWording = (figure: Figure) => figure.metric === "other" ? tidyAmount(figure.text).trim() !== figure.amount
  : /segment|product|division|combined|collective|aggregate|group|together|among|jointly/i.test(figure.text);

const METRICS: Metric[] = ["revenue", "receivables", "purchases", "other"];
/** The rows of each measure that has any, revenue first, keeping the rows' order. */
export const byMetric = (rows: ExposureRow[]): [Metric, ExposureRow[]][] =>
  METRICS.map((metric): [Metric, ExposureRow[]] => [metric, rows.filter((row) => row.figure.metric === metric)]).filter(([, group]) => group.length);

/**
 * A filing can state one counterparty's share several times and for several years, so one row per counterparty and measure
 * keeps the first exact share stated, or the bound when it gives none, and lists the other exact shares.
 */
function onePerMeasure(rows: ExposureRow[]): ExposureRow[] {
  const groups = new Map<string, ExposureRow[]>();
  for (const row of rows) {
    const key = JSON.stringify([row.other ?? `unnamed:${row.label}`, row.figure.metric]);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return [...groups.values()].map((group) => {
    const first = group.find((row) => !row.figure.bounded) ?? group[0];
    const also = [...new Set(group.filter((row) => !row.figure.bounded && row.figure.value !== first.figure.value).map((row) => row.figure.value))];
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
 * Joins a statement that gives no name to a row of the same filing with the same role, measure and exact share. A bound
 * is never joined, since many customers can meet one, and neither is a statement that gives several shares of its own.
 */
function joinRepeats(rows: ExposureRow[]): ExposureRow[] {
  const isNameless = (row: ExposureRow) => Boolean(row.nameless);
  const kept = new Map<string, ExposureRow>(), out: ExposureRow[] = [];
  for (const row of [...rows].sort((x, y) => Number(isNameless(x)) - Number(isNameless(y)))) {
    const key = JSON.stringify([row.role, row.figure.metric, row.figure.value]), first = kept.get(key);
    if (first && isNameless(row) && !row.figure.bounded && !row.also?.length) { (first.repeats ??= []).push(row.label); continue; }
    if (!first && !row.figure.bounded) kept.set(key, row);
    out.push(row);
  }
  return out;
}

const byShare = (x: ExposureRow, y: ExposureRow) => y.figure.value - x.figure.value || x.label.localeCompare(y.label);

/**
 * The shares filings state between a company and its customers and suppliers, public between `start` and the cutoff.
 * Each edge's claims are already limited to the cutoff; unnamed counterparties are limited here by `available`.
 */
export function exposureView(nodeId: string, edges: RangedEdge[], claims: Record<string, Pick<Claim, "role" | "exposure" | "document_id"> & Partial<Pick<Claim, "quote">>>,
  claimTime: Map<number, number>, unnamed: Unnamed[], available: (document: string) => number, label: (id: string) => string,
  opts: { start: number | null; cutoff: number }): ExposureView {
  const inRange = (time: number) => Number.isFinite(time) && time <= opts.cutoff && (opts.start === null || time >= opts.start);
  const own: ExposureRow[] = [];
  const stated: ExposureRow[] = [];
  for (const edge of edges) {
    if (edge.type !== "supplies_to" || (edge.source !== nodeId && edge.target !== nodeId)) continue;
    const other = edge.source === nodeId ? edge.target : edge.source;
    for (const id of [...edge.range].sort((x, y) => x - y)) {
      const claim = claims[String(id)], time = claimTime.get(id) ?? NaN;
      const figure = claim && parseExposure(claim.exposure);
      if (!figure || !inRange(time)) continue;
      const reporter = reporterOf(edge, claim);
      const row = { other, label: label(other), role: claim.role!, figure, time, document: claim.document_id, claim: id, quote: claim.quote ?? "" };
      if (reporter === nodeId) own.push(row);
      else if (reporter === other) stated.push(row);
    }
  }
  for (const record of unnamed) {
    const figure = parseExposure(record.exposure), time = available(record.document_id);
    if (record.issuer !== nodeId || !figure || !inRange(time)) continue;
    // The store labels a counterparty with its whole quote when the filing gives it no name or label.
    own.push({ other: null, label: record.label, role: record.role, figure, time, document: record.document_id, claim: null,
      quote: record.quote, nameless: record.label === record.quote });
  }
  const others = latestPerCompany(stated).sort(byShare);
  if (!own.length) return { latest: null, earlier: [], others };
  const time = Math.max(...own.map((row) => row.time));
  const rows = joinRepeats(onePerMeasure(own.filter((row) => row.time === time)));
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
  const header = ["company", "side", "counterparty", "role", "share_percent", "amount", "at_least", "measure", "as_stated", "also_stated_percent", "also_stated_as", "filed", "document"];
  const line = (side: string, row: ExposureRow) => [company, side, row.label, row.role, row.figure.value, row.figure.amount, row.figure.atLeast,
    row.figure.metric, row.figure.text, (row.also ?? []).join("; "), (row.repeats ?? []).join("; "), date(row.time), row.document].map(cell).join(",");
  return [header.join(","), ...(view.latest?.rows ?? []).map((row) => line("latest own filing", row)),
    ...view.earlier.map((row) => line("earlier own filing", row)), ...view.others.map((row) => line("counterparty filing", row))].join("\n") + "\n";
}
