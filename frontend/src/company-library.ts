import { useSyncExternalStore } from "react";
import { DIRECTED, hash } from "./data";
import type { Payload } from "./types";

const storageKey = "linkage:company-library:v1";
export interface SavedCompany { id: string; name: string }
interface SavedList { name: string; companies: SavedCompany[] }
interface LinkState { key: string; company: string; type: string; status: string; evidence: string[] }
interface Checkpoint { cutoff: string; generatedAt?: string; links: LinkState[] }
interface TrackedCompany extends SavedCompany { checked: Checkpoint }
interface LibraryData { version: 1; lists: SavedList[]; tracked: TrackedCompany[] }
const empty: LibraryData = { version: 1, lists: [], tracked: [] };
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object";
const isString = (value: unknown): value is string => typeof value === "string" && !!value.trim();
const company = (value: unknown): value is SavedCompany => record(value) && isString(value.id) && isString(value.name);
const list = (value: unknown): value is SavedList => record(value) && isString(value.name)
  && Array.isArray(value.companies) && value.companies.every(company);
const link = (value: unknown): value is LinkState => record(value) && isString(value.key) && isString(value.company)
  && isString(value.type) && isString(value.status) && Array.isArray(value.evidence) && value.evidence.every(isString);
const tracked = (value: unknown): value is TrackedCompany => company(value) && "checked" in value && record(value.checked)
  && isString(value.checked.cutoff) && Number.isFinite(Date.parse(value.checked.cutoff))
  && (value.checked.generatedAt === undefined || isString(value.checked.generatedAt))
  && Array.isArray(value.checked.links) && value.checked.links.every(link);

function decode(text: string): LibraryData {
  const input: unknown = JSON.parse(text);
  if (!record(input) || input.version !== 1 || !Array.isArray(input.lists) || !input.lists.every(list)
    || !Array.isArray(input.tracked) || !input.tracked.every(tracked)) throw new Error("Choose a Linkage lists export.");
  return { version: 1, lists: input.lists, tracked: input.tracked };
}

const uniqueCompanies = <T extends SavedCompany>(values: T[]) => [...new Map(values.map(value => [value.id, value])).values()];
const listKey = (name: string) => name.trim().toLocaleLowerCase();

/** Capture the latest exported state independently of the active timeline and graph filters. */
export function checkpoint(data: Payload, id: string): Checkpoint {
  const snapshot = data.snapshots.at(-1)!, owned = data.owns?.snapshot(data.snapshots.length - 1);
  const names = new Map([...snapshot.nodes, ...(owned?.nodes ?? [])].map(node => [node.id, node.label]));
  const links = [...snapshot.edges, ...(owned?.edges ?? [])].filter(edge => edge.source === id || edge.target === id).map(edge => {
    const endpoints = [edge.source, edge.target];
    const other = edge.source === id ? edge.target : edge.source;
    if (!DIRECTED.has(edge.type)) endpoints.sort();
    const evidence = edge.claims.flatMap(claimId => {
      const claim = data.claims[String(claimId)];
      if (!claim) return [];
      return [JSON.stringify([data.documents[claim.document_id]?.accession || claim.document_id, claim.kind, claim.method,
        claim.quote.length, hash(claim.quote)])];
    });
    return { key: JSON.stringify([...endpoints, edge.type]), company: names.get(other) ?? other,
      type: edge.type, status: edge.status, evidence: [...new Set(evidence)] };
  });
  return { cutoff: snapshot.cutoff, generatedAt: data.generated_at, links };
}

function older(current: Checkpoint, checked: Checkpoint) {
  const currentCutoff = Date.parse(current.cutoff), checkedCutoff = Date.parse(checked.cutoff);
  if (currentCutoff !== checkedCutoff) return currentCutoff < checkedCutoff;
  return Date.parse(current.generatedAt ?? "") < Date.parse(checked.generatedAt ?? "");
}

export function trackingChanges(current: Checkpoint, checked: Checkpoint) {
  if (older(current, checked)) return [];
  const before = new Map(checked.links.map(link => [link.key, link]));
  return current.links.flatMap(link => {
    const old = before.get(link.key);
    const oldEvidence = new Set(old?.evidence);
    const added = link.evidence.filter(key => !oldEvidence.has(key)).length;
    const changes = !old ? ["New relationship"] : [
      ...(added ? [`${added} new filing ${added === 1 ? "statement" : "statements"}`] : []),
      ...(old.status === link.status ? [] : [`${old.status} → ${link.status}`]),
    ];
    return changes.length ? [{ ...link, changes }] : [];
  });
}

export class CompanyLibrary {
  private state = { data: empty, persisted: true };
  private readonly listeners = new Set<() => void>();

  constructor() {
    try {
      const stored = localStorage.getItem(storageKey);
      if (stored) this.state = { data: decode(stored), persisted: true };
    } catch { this.state = { data: empty, persisted: false }; }
  }

  readonly getSnapshot = () => this.state;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private save(data: LibraryData) {
    let persisted = true;
    try { localStorage.setItem(storageKey, JSON.stringify(data)); }
    catch { persisted = false; }
    this.state = { data, persisted };
    for (const listener of this.listeners) listener();
  }

  add(name: string, entry: SavedCompany) {
    const clean = name.trim();
    if (!clean) return;
    this.merge({ version: 1, lists: [{ name: clean, companies: [entry] }], tracked: [] });
  }

  remove(name: string, id: string) {
    const data = this.state.data;
    const lists = data.lists.map(list => list.name === name ? { ...list, companies: list.companies.filter(company => company.id !== id) } : list);
    this.save({ ...data, lists });
  }

  toggle(entry: SavedCompany, checked: Checkpoint) {
    const data = this.state.data;
    const tracked = data.tracked.some(company => company.id === entry.id) ? data.tracked.filter(company => company.id !== entry.id)
      : [...data.tracked, { ...entry, checked }];
    this.save({ ...data, tracked });
  }

  markReviewed(id: string, checked: Checkpoint) {
    const data = this.state.data;
    this.save({ ...data, tracked: data.tracked.map(company => company.id === id && !older(checked, company.checked)
      ? { ...company, checked } : company) });
  }

  export() { return JSON.stringify(this.state.data, null, 2); }

  import(text: string) { this.merge(decode(text)); }

  private merge(incoming: LibraryData) {
    const data = this.state.data;
    const lists = new Map(data.lists.map(list => [listKey(list.name), list]));
    for (const list of incoming.lists) {
      const old = lists.get(listKey(list.name));
      lists.set(listKey(list.name), { name: old?.name || list.name.trim(), companies: uniqueCompanies([...(old?.companies || []), ...list.companies]) });
    }
    const tracked = new Map(data.tracked.map(company => [company.id, company]));
    for (const company of incoming.tracked) {
      const existing = tracked.get(company.id);
      if (!existing || older(existing.checked, company.checked)) tracked.set(company.id, company);
    }
    this.save({ version: 1, lists: [...lists.values()], tracked: [...tracked.values()] });
  }
}

export function useCompanyLibrary(library: CompanyLibrary) {
  return useSyncExternalStore(library.subscribe, library.getSnapshot, library.getSnapshot);
}
