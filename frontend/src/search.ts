// Company search over one snapshot or the whole page. A company is found by its name, the slug of its id, its initials or a near spelling of
// either, and by its tickers and other names only as a whole or from their start.
import type { Company, NodeKind, Snapshot } from "./types";

/** How well a query matched, best first. */
export const Tier = { Exact: 0, Prefix: 1, Words: 2, Initials: 3, Contains: 4, Near: 5 } as const;
export type Tier = (typeof Tier)[keyof typeof Tier];

export interface SearchEntry {
  id: string; label: string; kind: NodeKind; cik?: string; degree: number;
  name: string; words: string[]; slug: string; compact: string; initials: string[];
  /** Each other name as typed and as searched, without legal forms. */
  aliases: { name: string; text: string; compact: string }[];
}

/** `alias` names the other name that matched, when the company's own name did not match as well. */
export interface SearchHit { entry: SearchEntry; tier: Tier; alias?: string }

// A legal form says little about which company is meant, so a search neither needs nor ranks by one at a name's end.
let legalForms = new Set<string>();
let longestForm = 0;

/** The legal forms the page's company names end in. Set before any index is built, since an index leaves them out. */
export function setLegalForms(forms: string[]) {
  legalForms = new Set(forms);
  longestForm = Math.max(0, ...forms.map((form) => form.split(" ").length));
}

const words = (text: string) => text.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLocaleLowerCase()
  .replace(/&/g, " and ").split(/[^a-z0-9]+/).filter(Boolean);

/** The words without "the" or the legal forms at their end, or all of them when nothing else is left. */
function core(all: string[]): string[] {
  let kept = all.filter((word) => word !== "the");
  for (let n = Math.min(longestForm, kept.length); n > 0; n -= 1) {
    if (!legalForms.has(kept.slice(-n).join(" "))) continue;
    kept = kept.slice(0, -n);
    n = Math.min(longestForm, kept.length) + 1;
  }
  return kept.length ? kept : all;
}

const indexes = new WeakMap<Snapshot, SearchEntry[]>();

function entryOf({ id, label, kind, cik, aliases }: Pick<Company, "id" | "label" | "kind" | "cik"> & { aliases?: string[] }, degree: number): SearchEntry {
  const all = words(label), kept = core(all);
  const initials = [...new Set([all.map((word) => word[0]).join(""), kept.map((word) => word[0]).join("")])];
  return { id, label, kind, cik, degree, name: kept.join(" "),
    words: kept, slug: words(id.split(":").slice(1).join(":")).join(" "), compact: kept.join(""), initials,
    aliases: (aliases ?? []).map((name) => { const text = core(words(name)); return { name, text: text.join(" "), compact: text.join("") }; }) };
}

/** One entry per company in the snapshot, with its links counted from the snapshot rather than from the view. */
export function searchIndex(snap: Snapshot): SearchEntry[] {
  const cached = indexes.get(snap);
  if (cached) return cached;
  const degree = new Map<string, number>();
  for (const edge of snap.edges) for (const id of [edge.source, edge.target]) degree.set(id, (degree.get(id) || 0) + 1);
  const entries = snap.nodes.map((node) => entryOf(node, degree.get(node.id) || 0));
  indexes.set(snap, entries);
  return entries;
}

/**
 * One search index for the whole page. Each company keeps its most links at any cutoff, so one outside the current period
 * still has a useful result summary, and its other names from every period, so it is still found by a name it has since
 * dropped. A company in several lists is described by the first.
 */
export function companyIndex(...lists: Company[][]): SearchEntry[] {
  const entries = new Map<string, SearchEntry>();
  for (const company of lists.flat()) {
    if (entries.has(company.id)) continue;
    const entry = entryOf(company, company.degree);
    entries.set(company.id, { ...entry, aliases: [...new Map(entry.aliases.map((alias) => [alias.compact, alias])).values()] });
  }
  return [...entries.values()];
}

/** Edits between two strings, counting a swap of neighbours as one, or `limit + 1` once it is clearly more. */
function distance(a: string, b: string, limit: number) {
  if (Math.abs(a.length - b.length) > limit) return limit + 1;
  let before = Array.from({ length: b.length + 1 }, (_, j) => j), previous: number[] = [];
  for (let i = 1; i <= a.length; i += 1) {
    const row = [i];
    let best = i;
    for (let j = 1; j <= b.length; j += 1) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      let value = Math.min(before[j] + 1, row[j - 1] + 1, before[j - 1] + cost);
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) value = Math.min(value, previous[j - 2] + 1);
      row.push(value);
      best = Math.min(best, value);
    }
    if (best > limit) return limit + 1;
    previous = before; before = row;
  }
  return before[b.length];
}

const allowance = (word: string) => word.length >= 7 ? 2 : word.length >= 4 ? 1 : 0;

function tier(entry: SearchEntry, query: string[]): Tier | null {
  const text = query.join(" "), joined = query.join("");
  if (text === entry.name || text === entry.slug || joined === entry.compact || (joined.length > 1 && entry.initials.includes(joined)))
    return Tier.Exact;
  if (entry.name.startsWith(text) || entry.slug.startsWith(text)) return Tier.Prefix;
  const slugWords = entry.slug.split(" ");
  if (query.every((word) => entry.words.some((w) => w.startsWith(word)) || slugWords.some((w) => w.startsWith(word)))) return Tier.Words;
  if (joined.length > 1 && entry.initials.some((initials) => initials.startsWith(joined))) return Tier.Initials;
  if (entry.name.includes(text) || entry.slug.includes(text) || entry.compact.includes(joined)) return Tier.Contains;
  const near = query.every((word) => {
    const limit = allowance(word);
    return limit > 0 && entry.words.some((w) => distance(word, w.slice(0, word.length + limit), limit) <= limit
      || distance(word, w, limit) <= limit);
  });
  return near ? Tier.Near : null;
}

/** An exact or prefix match on one of the company's other names, which ranks like the same match on its own name. */
function aliasTier(entry: SearchEntry, query: string[]): { tier: Tier; alias: string } | null {
  const text = query.join(" "), joined = query.join("");
  let prefix: string | null = null;
  for (const alias of entry.aliases) {
    if (text === alias.text || joined === alias.compact) return { tier: Tier.Exact, alias: alias.name };
    if (prefix === null && (alias.text.startsWith(text) || alias.compact.startsWith(joined))) prefix = alias.name;
  }
  return prefix === null ? null : { tier: Tier.Prefix, alias: prefix };
}

/**
 * The companies a query finds: exact matches first, then close matches before loose ones, and within each, filers, then
 * companies the view shows, then the better linked.
 */
export function search(entries: SearchEntry[], query: string, shown: (id: string) => boolean, limit = 30): SearchHit[] {
  // While a word is being typed it may read as a legal form ("co" on the way to "cohu"), which `core` keeps when nothing
  // else is left.
  const terms = core(words(query));
  if (!terms.length) return [];
  const hits: SearchHit[] = [];
  for (const entry of entries) {
    const own = tier(entry, terms);
    const other = own === null || own > Tier.Exact ? aliasTier(entry, terms) : null;
    // The company's own name wins a tie, so "matched …" shows only when the other name matched better.
    if (other && (own === null || other.tier < own)) hits.push({ entry, tier: other.tier, alias: other.alias });
    else if (own !== null) hits.push({ entry, tier: own });
  }
  const loose = (hit: SearchHit) => hit.tier >= Tier.Contains ? 1 : 0;
  return hits.sort((a, b) => Number(a.tier !== Tier.Exact) - Number(b.tier !== Tier.Exact) || loose(a) - loose(b)
    || Number(b.entry.kind === "issuer") - Number(a.entry.kind === "issuer")
    || Number(shown(b.entry.id)) - Number(shown(a.entry.id)) || a.tier - b.tier
    || b.entry.degree - a.entry.degree || a.entry.label.localeCompare(b.entry.label)).slice(0, limit);
}
