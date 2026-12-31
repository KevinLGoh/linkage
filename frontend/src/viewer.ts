import { useSyncExternalStore } from "react";
import { clamp, claimTimes, day, isNewYear, keyOf } from "./data";
import type { Camera, GraphEngine } from "./engine/engine";
import { buildScene, EMPTY_SCENE, visibleEdges, type SceneFilter } from "./engine/scene";
import { sentence } from "./naming";
import { applyScroll, readScroll, withoutGroup, type Panels } from "./panels";
import { companyIndex, search, setLegalForms, type SearchEntry, type SearchHit } from "./search";
import type { Highlight, Item, Payload, RangedEdge, Scene, SceneNode, Snapshot } from "./types";

/** What is selected, by id, so a selection outlives a filter or a period that hides it. */
export type Selection = { kind: "node"; id: string } | { kind: "edge"; id: number };
export type Layout = "network" | "focus";
export interface Focus { id: string; hops: number }
/** Where a company search result stands in the current view. */
export type Reach = "shown" | "filters" | "period";

/** One step of navigation: what was selected and explored, and where the camera was when it was left. */
interface Entry { selection: Selection | null; focus: Focus | null; origin: string | null; camera: Camera | null }
type UndoView = Pick<UI, "selection" | "focus" | "origin" | "index" | "from" | "single" | "lastRange" | "types"
  | "statuses" | "minimumEvidence" | "scope" | "changesOnly" | "community" | "layoutType" | "labelDensity">;
interface UndoStep { view: UndoView; key: string; camera: Camera | null; panels: Panels; scroll: ReturnType<typeof readScroll> }

/** Matches the phone layout in styles.css. */
export const COMPACT_LAYOUT = "(max-width: 760px), (max-height: 600px) and (pointer: coarse)";
const DEFAULT_STATUSES = "active stale";
const MAX_HOPS = 3;
const UNDO_LIMIT = 50;
const RECENT_KEY = "linkage:recent-companies";
const sameSelection = (a: Selection | null, b: Selection | null) => a?.kind === b?.kind && a?.id === b?.id;
const sameFocus = (a: Focus | null, b: Focus | null) => a?.id === b?.id && a?.hops === b?.hops;
const selectionOf = (item: Item | null): Selection | null => !item ? null
  : item.kind === "node" ? { kind: "node", id: item.data.id } : { kind: "edge", id: item.data.id };

function readRecent(): string[] {
  try { const saved: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); return Array.isArray(saved) ? saved.filter((id) => typeof id === "string") : []; }
  catch { return []; }
}

function rememberRecent(id: string) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify([id, ...readRecent().filter((other) => other !== id)].slice(0, 5))); }
  catch { /* File URLs may deny storage. */ }
}

export interface UI extends Highlight {
  index: number; from: number | null; statuses: Set<string> | null; types: Set<string>;
  minimumEvidence: number; scope: "all" | "within" | "between"; changesOnly: boolean;
  playing: number | null; replay: { first: number; end: number } | null; replayLabel: string;
  playhead: number | null;
  single: boolean; lastRange: { index: number; from: number } | null;
  community: number | null;
  layoutType: string | null;
  selection: Selection | null;
  /** The company being explored, whose neighbourhood alone is drawn. */
  focus: Focus | null;
  /** The company a selected relationship was reached from, so the trail and the relationship keys can lead back to it. */
  origin: string | null;
  /** The last change worth telling a screen reader about. Hovers never set it. */
  announcement: string;
}

/**
 * The page's state outside React: the view, the scene built from it and the canvas engine that draws it. Actions change
 * it in place and then notify React, which reads it back through `useViewer`.
 */
export class Viewer {
  readonly data: Payload;
  readonly claimTime: Map<number, number>;
  // Typed years map to filing years only when every cutoff is 1 January, as the default cutoffs are.
  readonly yearly: boolean;
  readonly yearIndex: Map<number, number>;
  // The view is the filing years from `from` to `index - 1`: knowable at cutoff `index`, kept to claims available on or
  // after cutoff `from`. It opens on every year. With a single cutoff there is no year, and `from` is null: that cutoff alone.
  readonly ui: UI;
  panels: Panels = {};
  scene: Scene = EMPTY_SCENE;
  /** Counts scene builds, so the inspector redraws its panel only when what it shows may have changed. */
  version = 0;
  private placed = 0;
  private revision = 0;
  private readonly nodeCache = new Map<string, SceneNode>();
  private entries: Entry[] = [];
  private cursor = 0;
  /** Whether the browser keeps the navigation steps; a page that refuses `pushState` keeps them itself. */
  private browserHistory = true;
  /** Marks this page load's history entries, since entries from before a reload carry step numbers this load never made. */
  private readonly load = Math.random().toString(36).slice(2);
  /** Whether the browser is on the extra history entry that lets Back close the phone's search or lists. */
  private onOverlayEntry = false;
  /** Set while the phone search is open. */
  private closeSearch: (() => void) | null = null;
  private inRange: { key: string; ids: Set<string> } | null = null;
  /** Set while a search brings a company back, so the steps on the way do not each move the camera. */
  private holdCamera = false;
  private readonly listeners = new Set<() => void>();
  private readonly baseCompanies: SearchEntry[];
  private readonly allTypes: ReadonlySet<string>;
  /** Every type but ownership, whose data is read only once a view asks for it. */
  private readonly baseTypes: ReadonlySet<string>;
  private ownership: { companies: SearchEntry[]; snapshots: Map<number, Snapshot> } | null = null;
  private engine: GraphEngine | null = null;
  private insets = { top: 150, bottom: 120 };
  private readonly undoSteps: UndoStep[] = [];
  private changingView = false;
  private periodDrag: UndoStep | null = null;
  private cameraOnAttach: Camera | null = null;

  constructor(data: Payload) {
    this.data = data;
    this.allTypes = new Set(data.types);
    this.baseTypes = new Set(data.types.filter((type) => !(data.owns && type === "owns")));
    setLegalForms(data.legal_forms);
    this.baseCompanies = companyIndex(data.companies);
    this.claimTime = claimTimes(data.claim_blocks, data.documents);
    this.yearly = data.snapshots.every((snap) => isNewYear(snap.cutoff));
    this.yearIndex = new Map(data.snapshots.slice(0, -1).map((snap, i) => [Number(snap.cutoff.slice(0, 4)), i]));
    this.ui = { index: data.snapshots.length - 1, from: data.snapshots.length > 1 ? 0 : null, query: "",
      statuses: new Set(["active", "stale"]),
      types: new Set(data.community_types), minimumEvidence: 1, scope: "all", changesOnly: false,
      hover: null, pinned: null, playing: null, replay: null, replayLabel: "",
      playhead: null, single: false, lastRange: null, community: null, labelDensity: "key", found: null,
      layoutType: null, selection: null, focus: null, origin: null, announcement: "" };
    this.readHash(location.hash);
    if (!location.hash && data.start && this.holds(data.start)) {
      this.ui.focus = { id: data.start, hops: 1 };
      this.ui.selection = { kind: "node", id: data.start };
    }
    this.entries[0] = this.entry();
    this.buildScene();
  }

  // ---- React and the engine -----------------------------------------------------------------------------------------

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  readonly getRevision = () => this.revision;

  private emit() {
    if (this.changingView) return;
    this.revision += 1;
    this.engine?.invalidate();
    this.syncHash();
    for (const listener of this.listeners) listener();
  }

  attach(engine: GraphEngine) {
    this.engine = engine;
    engine.setInsets(this.insets.top, this.insets.bottom, false);
    engine.setScene(this.scene, this.placed);
    engine.settle();
    if (this.cameraOnAttach) {
      engine.holdCamera(this.cameraOnAttach);
      this.cameraOnAttach = null;
    } else if (this.ui.pinned) engine.reveal(this.ui.pinned);
  }

  detach(engine: GraphEngine) {
    if (this.engine === engine) this.engine = null;
  }

  zoomBy(factor: number) { this.changeView(() => this.engine?.zoomBy(factor, undefined, undefined, true)); }
  fit() { this.changeView(() => this.engine?.fit(true)); }
  /** After the view changes, a selected item stays where it is, brought into view if need be; otherwise the graph is refitted. */
  private refit() { if (this.holdCamera) return; if (this.ui.pinned) this.engine?.revealSoon(this.ui.pinned); else this.engine?.fitSoon(); }
  /** How much of the canvas the header and the timeline cover; a change refits the graph into what is left. */
  setInsets(top: number, bottom: number) {
    if (top === this.insets.top && bottom === this.insets.bottom) return;
    this.insets = { top, bottom };
    this.engine?.setInsets(top, bottom);
  }

  // ---- reading the view ---------------------------------------------------------------------------------------------

  snapshotIndex() { return this.ui.playhead ?? this.ui.index; }
  snapshot(): Snapshot { return this.snapshotAt(this.snapshotIndex(), this.showsOwnership); }

  /** A cutoff's snapshot, with its ownership links only when the view shows them. */
  private snapshotAt(index: number, owned: boolean): Snapshot {
    const base = this.data.snapshots[index];
    if (!owned) return base;
    const held = this.readOwnership().snapshots;
    let merged = held.get(index);
    if (!merged) {
      const extra = this.data.owns!.snapshot(index);
      merged = { cutoff: base.cutoff, communities_by: base.communities_by, communities: base.communities,
        nodes: [...base.nodes, ...extra.nodes], edges: [...base.edges, ...extra.edges] };
      held.set(index, merged);
    }
    return merged;
  }

  private readOwnership() {
    if (!this.ownership) {
      const { companies, documents } = this.data, owns = this.data.owns!;
      this.ownership = { companies: companyIndex(companies, owns.companies), snapshots: new Map() };
      for (const [id, time] of claimTimes(owns.claim_blocks, documents)) this.claimTime.set(id, time);
    }
    return this.ownership;
  }

  /** Whether the view shows ownership links, the only time their data is needed. */
  private get showsOwnership() {
    return Boolean(this.data.owns) && (this.showsCompanyFocus ? this.focusRelationshipType === "owns" : this.ui.types.has("owns"));
  }

  private companiesWith(owned: boolean) { return owned ? this.readOwnership().companies : this.baseCompanies; }
  private get companies() { return this.companiesWith(this.showsOwnership); }

  /** The company that took over a filer by the cutoff shown. */
  successionOf(id: string) {
    const found = this.data.successions?.[id];
    return found && Date.parse(found.date) < Date.parse(this.snapshot().cutoff) ? found : undefined;
  }

  /** Whether this page has the company at any cutoff, through any link. */
  holds(id: string) {
    const listed = (companies: SearchEntry[]) => companies.some((company) => company.id === id);
    return listed(this.baseCompanies) || Boolean(this.data.owns) && listed(this.companiesWith(true));
  }

  lastIndex() { return this.data.snapshots.length - 1; }
  firstYear() { return Number(this.data.snapshots[0].cutoff.slice(0, 4)); }
  lastYear() { return Number(this.data.snapshots[this.lastIndex() - 1].cutoff.slice(0, 4)); }

  rangeLabel() {
    const { ui, data } = this;
    const start = data.snapshots[ui.from!].cutoff, end = data.snapshots[ui.index].cutoff;
    if (!isNewYear(start) || !isNewYear(end)) return `${day(start)} – ${day(end)}`;
    const first = Number(start.slice(0, 4)), last = Number(end.slice(0, 4)) - 1;
    return first === last ? String(first) : `${first}–${last}`;
  }

  /** What each year box shows: the first and last filing year, or, off yearly cutoffs, the dates the years run between. */
  yearTexts(): [string, string] {
    const { ui, data } = this;
    if (ui.from === null) return ["", day(data.snapshots[ui.index].cutoff)];
    if (!this.yearly) return [day(data.snapshots[ui.from].cutoff), day(data.snapshots[ui.index].cutoff)];
    return [data.snapshots[ui.from].cutoff.slice(0, 4), data.snapshots[ui.index - 1].cutoff.slice(0, 4)];
  }

  /** Reads typed years into filing years, or says why it cannot. Single year reads only the second box. */
  readYears(fromText: string, toText: string): { error: string } | { first: number; last: number } {
    const texts = this.ui.single ? [toText, toText] : [fromText, toText];
    if (!texts.every((text) => /^\d{4}$/.test(text))) return { error: "Type a four-digit year in each box, such as 2024." };
    let [first, last] = texts.map(Number);
    if (first > last) [first, last] = [last, first];
    if (!this.yearIndex.has(first) || !this.yearIndex.has(last))
      return { error: `Filings run from ${this.firstYear()} to ${this.lastYear()}; type years in that span.` };
    return { first: this.yearIndex.get(first)!, last: this.yearIndex.get(last)! };
  }

  /** What play does now: replay a range's filings, slide a single year, or step through the cutoffs. */
  playLabel() {
    const { ui } = this;
    const paused = ui.replay && !ui.playing;
    return ui.playing ? "Pause" : paused ? `Resume the filings of ${ui.replayLabel}` : ui.from === null ? "Play through the cutoffs"
      : ui.index - 1 > ui.from ? `Play the filings of ${this.rangeLabel()} a year at a time` : "Play the years one at a time";
  }

  // ---- changing the view --------------------------------------------------------------------------------------------

  get showsCompanyFocus() { return this.ui.focus?.hops === 1; }

  get focusRelationshipType(): string | undefined {
    const { types } = this.data;
    return this.ui.layoutType ?? types.find((type) => this.ui.types.has(type)) ?? types[0];
  }

  /** The Company Focus picker can reach every relationship included in the export. */
  get relationshipTypes(): ReadonlySet<string> {
    return !this.showsCompanyFocus ? this.ui.types : this.showsOwnership ? this.allTypes : this.baseTypes;
  }

  private undoKey() { return JSON.stringify([this.hash(), this.ui.labelDensity, this.ui.lastRange]); }

  private captureUndo(): UndoStep {
    const { selection, focus, origin, index, from, single, lastRange, types, statuses, minimumEvidence, scope, changesOnly,
      community, layoutType, labelDensity } = this.ui;
    return { view: { selection, focus, origin, index, from, single, lastRange, types, statuses, minimumEvidence, scope,
      changesOnly, community, layoutType, labelDensity }, key: this.undoKey(), camera: this.engine?.camera() ?? null,
      panels: this.panels, scroll: readScroll() };
  }

  private rememberUndo(step: UndoStep) {
    this.undoSteps.push(step);
    if (this.undoSteps.length > UNDO_LIMIT) this.undoSteps.shift();
  }

  /** Treats the filter and period changes triggered by one action as a single undo step. */
  private changeView(action: () => boolean | void) {
    if (this.changingView) { action(); return; }
    this.finishPeriodDrag();
    this.engine?.releaseCamera();
    const before = this.captureUndo();
    this.changingView = true;
    try {
      if (action() || this.undoKey() !== before.key) this.rememberUndo(before);
    } finally {
      this.changingView = false;
      this.emit();
    }
  }

  /** Sets choices made inside the panels together, as one undo step unless `step` is false. */
  setPanels(values: Panels, step = true) {
    const changed = Object.entries(values).some(([slot, value]) => this.panels[slot] !== value);
    if (!changed) return;
    const apply = () => { this.panels = { ...this.panels, ...values }; return true; };
    if (step) this.changeView(apply); else { apply(); this.emit(); }
  }

  /** Closes the lists and forgets what was chosen in them, so they open afresh. */
  closeLists() { this.changeView(() => { this.panels = withoutGroup(this.panels, "lists"); return true; }); }

  beginPeriodDrag() { this.periodDrag ??= this.captureUndo(); }

  finishPeriodDrag() {
    const before = this.periodDrag;
    this.periodDrag = null;
    if (!before || this.undoKey() === before.key) return;
    this.rememberUndo(before);
    this.emit();
  }

  canUndo() { return this.undoSteps.length > 0; }

  undo() {
    this.finishPeriodDrag();
    const step = this.undoSteps.pop();
    if (!step) return;
    this.stopPlay();
    const { ui } = this;
    const changedLocation = !sameSelection(ui.selection, step.view.selection) || !sameFocus(ui.focus, step.view.focus)
      || ui.origin !== step.view.origin;
    if (changedLocation) this.entries[this.cursor].camera = this.engine?.camera() ?? null;
    Object.assign(ui, step.view, { hover: null, query: "", found: null });
    this.panels = step.panels;
    this.buildScene();
    if (changedLocation) this.pushNavigation();
    if (step.camera && this.engine) this.engine.holdCamera(step.camera);
    else this.cameraOnAttach = step.camera;
    ui.announcement = `Undid the last change. ${this.describe()}`;
    this.emit();
    // The panels are drawn again by the next frame, so only then is there anything to scroll.
    requestAnimationFrame(() => applyScroll(step.scroll));
  }

  private sceneFilter(): SceneFilter {
    const { ui, data } = this;
    // A range keeps the view knowable at its end and shows only evidence that became public on or after its start, so
    // every claim it can show was already in the end cutoff's snapshot.
    const start = ui.from === null ? null : Date.parse(data.snapshots[ui.from].cutoff);
    const snap = this.snapshot();
    const at = this.snapshotIndex();
    const before = new Map((ui.changesOnly && at > 0 ? this.snapshotAt(at - 1, this.showsOwnership).edges : []).map((edge) => [edge.id, edge]));
    const changedEdges = ui.changesOnly ? new Set(snap.edges.filter((edge) => {
      const old = before.get(edge.id);
      return !old || old.status !== edge.status || old.evidence_count !== edge.evidence_count || old.claims.length !== edge.claims.length;
    }).map((edge) => edge.id)) : null;
    return { types: this.relationshipTypes, statuses: ui.statuses, minimumEvidence: ui.minimumEvidence, scope: ui.scope,
      changedEdges, start, focus: ui.focus, community: ui.community };
  }

  /** A company's links that only the status filter keeps out of the view. */
  linksHiddenByStatus(id: string): RangedEdge[] {
    const { statuses } = this.ui;
    if (!statuses) return [];
    return visibleEdges(this.snapshot(), { ...this.sceneFilter(), statuses: null }, this.claimTime)
      .filter((edge) => !statuses.has(edge.status) && (edge.source === id || edge.target === id));
  }

  private buildScene() {
    const { ui } = this;
    const built = buildScene(this.snapshot(), this.sceneFilter(), this.claimTime, this.nodeCache);
    this.scene = built.scene;
    this.placed = built.placed;
    this.version += 1;
    ui.hover = this.resolve(selectionOf(ui.hover));
    ui.pinned = this.resolve(ui.selection);
    if (ui.found) ui.found = new Set(this.search(ui.query, 500).map((hit) => hit.entry.id));
    this.engine?.setScene(this.scene, this.placed, ui.playhead !== null);
  }

  private resolve(selection: Selection | null): Item | null {
    if (!selection) return null;
    if (selection.kind === "node") { const node = this.scene.byId.get(selection.id); return node ? { kind: "node", data: node } : null; }
    const edge = this.scene.edgeById.get(selection.id);
    return edge ? { kind: "edge", data: edge } : null;
  }

  /**
   * Moves the view. A point is the cutoff `index`. A range is the filing years from `from` to `index - 1`, both included:
   * filing year i runs from cutoff i to cutoff i + 1, so a range of one year has `index === from + 1`.
   */
  setView(index: number, from: number | null, refit: boolean) {
    const apply = () => {
      const { ui } = this;
      if (from === null) ui.index = clamp(index, 0, this.lastIndex());
      else {
        ui.from = clamp(from, 0, this.lastIndex() - 1);
        ui.index = clamp(index, ui.from + 1, this.lastIndex());
      }
      this.buildScene();
      this.emit();
      if (refit) this.refit();
    };
    if (this.periodDrag || this.ui.playing) apply(); else this.changeView(apply);
  }

  setIndex(index: number, refit: boolean) { this.setView(index, this.ui.from, refit); }

  /** Steps the view: a point moves by one cutoff, a range slides with its width kept, until it meets an end. */
  step(by: number) {
    const { ui } = this;
    if (ui.from === null) { this.setIndex(ui.index + by, false); return; }
    const shift = clamp(by, -ui.from, this.lastIndex() - ui.index);
    if (shift) this.setView(ui.index + shift, ui.from + shift, false);
  }

  /** Whether the current point or range has another period in this direction. */
  canStep(by: number) {
    const { ui } = this;
    return by < 0 ? (ui.from === null ? ui.index > 0 : ui.from > 0)
      : by > 0 && (ui.from === null ? ui.index < this.lastIndex() : ui.index < this.lastIndex());
  }

  /**
   * Single year shows one filing year with one handle; Year range, two handles. Going to Single year keeps the range's
   * last year and remembers the range, which going back restores.
   */
  setSingle(single: boolean) {
    const { ui } = this;
    if (single === ui.single || ui.from === null) return;
    this.changeView(() => {
      this.stopPlay();
      ui.single = single;
      if (single) {
        ui.lastRange = { index: ui.index, from: ui.from! };
        this.setView(ui.index, ui.index - 1, false);
      } else if (ui.lastRange) this.setView(ui.lastRange.index, ui.lastRange.from, false);
    });
  }

  /** Applies typed years, or returns why it cannot. */
  applyYears(fromText: string, toText: string): string | null {
    const read = this.readYears(fromText, toText);
    if ("error" in read) return read.error;
    this.stopPlay();
    this.setView(read.last + 1, read.first, false);
    return null;
  }

  setTypes(types: Iterable<string>) {
    this.changeView(() => {
      this.ui.types = new Set(types);
      this.buildScene(); this.refit();
    });
  }

  setLayoutType(type: string) {
    if (!this.allTypes.has(type)) return;
    this.changeView(() => {
      const owned = this.showsOwnership;
      this.ui.layoutType = type;
      if (this.showsOwnership !== owned) this.buildScene();
    });
  }

  setStatuses(value: string) {
    this.changeView(() => {
      this.ui.statuses = value ? new Set(value.split(" ")) : null;
      this.buildScene();
    });
  }

  setMinimumEvidence(value: number) {
    this.changeView(() => {
      this.ui.minimumEvidence = Math.max(1, value);
      this.buildScene(); this.refit();
    });
  }

  setScope(scope: UI["scope"]) {
    this.changeView(() => {
      this.ui.scope = scope;
      this.buildScene(); this.refit();
    });
  }

  toggleChangesOnly() {
    this.changeView(() => {
      this.ui.changesOnly = !this.ui.changesOnly;
      this.buildScene(); this.refit();
    });
  }

  setCommunity(colour: number | null) {
    this.changeView(() => {
      this.ui.community = this.ui.community === colour ? null : colour;
      if (!this.ui.selection) this.panels = withoutGroup(this.panels, "inspector");
      this.buildScene(); this.refit();
    });
  }

  /** Isolates a community in the network and fits it, keeping the selection. */
  showCommunity(colour: number) {
    this.changeView(() => {
      const { ui } = this;
      if (ui.focus) this.navigate({ selection: ui.selection, focus: null, origin: ui.origin });
      ui.community = colour;
      // A community's own links are never between communities.
      if (ui.scope === "between") ui.scope = "all";
      this.buildScene();
      this.engine?.fitSoon();
    });
  }

  toggleLabelDensity() {
    this.changeView(() => { this.ui.labelDensity = this.ui.labelDensity === "key" ? "more" : "key"; });
  }

  /** Resets the data filters. Navigation (what is selected or explored) and the period stay as they are. */
  resetFilters({ keepRelationshipType = false } = {}) {
    this.changeView(() => {
      this.ui.statuses = new Set(DEFAULT_STATUSES.split(" "));
      if (!keepRelationshipType) this.ui.types = new Set(this.data.community_types);
      this.ui.minimumEvidence = 1;
      this.ui.scope = "all";
      this.ui.changesOnly = false;
      this.ui.community = null;
      this.buildScene(); this.refit();
    });
  }

  /** Shows every status and relationship type but ownership, for the companies the opening filters leave out. */
  showAllLinks() {
    this.changeView(() => {
      this.resetFilters();
      this.ui.statuses = null; this.ui.types = new Set(this.baseTypes);
      this.buildScene(); this.refit();
    });
  }

  /** Whether any data filter differs from how the page opens. */
  filtered() {
    const { ui } = this;
    const types = new Set(this.data.community_types);
    return (ui.statuses ? [...ui.statuses].sort().join(" ") : "") !== DEFAULT_STATUSES || ui.minimumEvidence > 1
      || ui.scope !== "all" || ui.changesOnly || ui.community !== null
      || ui.types.size !== types.size || [...ui.types].some((type) => !types.has(type));
  }

  setQuery(query: string) {
    this.ui.query = query;
    this.ui.found = query.trim() ? new Set(this.search(query, 500).map((hit) => hit.entry.id)) : null;
    this.emit();
  }

  setHover(item: Item | null) {
    this.ui.hover = item;
    this.emit();
  }

  // ---- search -------------------------------------------------------------------------------------------------------

  /** Searches every company on the page, including companies outside the current period or filters. */
  search(query: string, limit = 30): SearchHit[] {
    return search(this.companies, query, (id) => this.scene.byId.has(id), limit);
  }

  /** Why a company in this cutoff's snapshot is or is not drawn. */
  reach(id: string): Reach {
    if (this.scene.byId.has(id)) return "shown";
    const { ui } = this;
    if (!this.snapshot().nodes.some((node) => node.id === id)) return "period";
    if (ui.from === null) return "filters";
    const key = `${this.snapshotIndex()}:${ui.from}`;
    if (this.inRange?.key !== key) {
      const start = Date.parse(this.data.snapshots[ui.from].cutoff);
      const ids = new Set<string>();
      for (const edge of this.snapshot().edges) {
        if (edge.claims.some((claim) => (this.claimTime.get(claim) ?? NaN) >= start)) { ids.add(edge.source); ids.add(edge.target); }
      }
      this.inRange = { key, ids };
    }
    return this.inRange.ids.has(id) ? "filters" : "period";
  }

  /** Companies picked before, newest first, including ones outside the current period. */
  recentCompanies() {
    const known = new Map(this.companies.map((entry) => [entry.id, entry]));
    return readRecent().flatMap((id) => known.get(id) ?? []);
  }

  /** The best-linked filers on the canvas, for an empty search box. */
  suggestedCompanies() {
    const recent = new Set(readRecent());
    const index = new Map(this.companies.map((entry) => [entry.id, entry]));
    return this.scene.nodes.filter((node) => node.kind === "issuer" && !recent.has(node.id))
      .sort((a, b) => b.degree - a.degree).slice(0, 5).flatMap((node) => index.get(node.id) ?? []);
  }

  /**
   * Selects a search result in the current layout, keeping the period and filters. A company they hide is selected all the
   * same, and the panel says why it is not drawn and offers `showCompany`.
   */
  findCompany(id: string) {
    this.changeView(() => {
      rememberRecent(id);
      if (this.ui.focus) this.explore(id);
      else this.navigate({ selection: { kind: "node", id }, focus: null, origin: null }, "centre");
    });
  }

  /** Widens the period and the filters only as far as a hidden company needs, and tells a screen reader what it changed. */
  showCompany(id: string) {
    this.changeView(() => this.revealCompany(id));
  }

  private revealCompany(id: string) {
    const { ui } = this;
    const changes: string[] = [];
    this.holdCamera = true;
    if (!this.scene.byId.has(id) && this.reach(id) === "period") {
      this.stopPlay();
      ui.single = false;
      this.setView(this.lastIndex(), 0, false);
      changes.push("widened the period to every year");
    }
    if (!this.scene.byId.has(id) && this.filtered()) {
      this.resetFilters();
      changes.push("reset the filters");
    }
    if (!this.scene.byId.has(id)) {
      const owned = !this.baseCompanies.some((company) => company.id === id);
      ui.statuses = null; ui.types = new Set(owned ? this.allTypes : this.baseTypes);
      this.buildScene();
      changes.push(owned || !this.data.owns ? "showed every status and relationship type"
        : "showed every status and every relationship type except ownership");
    }
    this.holdCamera = false;
    if (!this.scene.byId.has(id)) return;
    rememberRecent(id);
    this.navigate({ selection: { kind: "node", id }, focus: ui.focus && { ...ui.focus, id }, origin: null }, "centre");
    ui.announcement = this.describe();
    if (changes.length) ui.announcement += ` To show ${this.label(id)}, the view ${changes.join(", then ")}.`;
    this.emit();
  }

  // ---- navigation ---------------------------------------------------------------------------------------------------

  private entry(): Entry {
    const { selection, focus, origin } = this.ui;
    return { selection, focus, origin, camera: null };
  }

  canGoBack() { return this.cursor > 0; }
  canGoForward() { return this.cursor < this.entries.length - 1; }

  /**
   * Moves to a new selection or exploration and records it as a step that Back returns from, along with the camera as it
   * was. `move` says where the camera goes when the scene stays the same.
   */
  private navigate(next: Omit<Entry, "camera">, move: "reveal" | "centre" = "reveal") {
    const { ui } = this;
    const current = this.entries[this.cursor];
    if (sameSelection(current.selection, next.selection) && sameFocus(current.focus, next.focus) && current.origin === next.origin) {
      if (ui.pinned && move === "centre" && ui.pinned.kind === "node") { this.engine?.centreOn(ui.pinned.data); this.engine?.flash(ui.pinned.data.id); }
      return;
    }
    this.changeView(() => {
      current.camera = this.engine?.camera() ?? null;
      this.apply(next);
      this.pushNavigation();
      this.moveTo(move, current.focus);
    });
  }

  private pushNavigation() {
    this.entries.splice(this.cursor + 1);
    this.entries.push(this.entry());
    this.cursor = this.entries.length - 1;
    const state = { linkage: this.cursor, load: this.load };
    const url = this.hash() || location.pathname + location.search;
    // A step taken from the search or the lists replaces their entry, so one Back returns to the step before.
    try { if (this.onOverlayEntry) history.replaceState(state, "", url); else history.pushState(state, "", url); }
    catch { this.browserHistory = false; }
    this.onOverlayEntry = false;
    // The lists stay open over a company picked from them, so Back must still close them first.
    this.listsOpened();
  }

  /** Gives the open phone search its own history entry, so Back runs `close` instead of leaving the current step. */
  searchOpened(close: () => void) {
    // The lists would cover the company the search finds.
    if (this.listsCoverPage()) this.closeLists();
    this.closeSearch = close;
    this.pushOverlayEntry();
  }

  /** Gives lists that cover the page their own history entry, so Back closes them. */
  listsOpened() { if (this.listsCoverPage()) this.pushOverlayEntry(); }

  private listsCoverPage() { return this.panels["lists.open"] === true && window.matchMedia(COMPACT_LAYOUT).matches; }

  private pushOverlayEntry() {
    if (this.onOverlayEntry || !this.browserHistory) return;
    try { history.pushState({ linkage: this.cursor, load: this.load, overlay: true }, "", location.href); }
    catch { this.browserHistory = false; return; }
    this.onOverlayEntry = true;
    // The browser has just dropped its forward entries.
    this.entries.splice(this.cursor + 1);
  }

  /**
   * The search closed without Back. Its history entry stays until the next step or Back, because `history.back()` is
   * asynchronous and could undo a step taken by the same tap.
   */
  searchClosed() { this.closeSearch = null; }

  private apply(next: Omit<Entry, "camera">) {
    const { ui } = this;
    const rebuild = !sameFocus(ui.focus, next.focus);
    if (rebuild) this.panels = withoutGroup(this.panels, "focus");
    if (!sameSelection(ui.selection, next.selection)) this.panels = withoutGroup(this.panels, "inspector");
    ui.selection = next.selection; ui.focus = next.focus; ui.origin = next.origin; ui.hover = null;
    if (rebuild) this.buildScene(); else ui.pinned = this.resolve(ui.selection);
    ui.announcement = this.describe();
  }

  private moveTo(move: "reveal" | "centre", previousFocus: Focus | null) {
    const { ui } = this;
    if (!sameFocus(previousFocus, ui.focus)) { this.engine?.fitSoon(); return; }
    if (!ui.pinned) return;
    if (move === "centre" && ui.pinned.kind === "node") { this.engine?.centreOn(ui.pinned.data); this.engine?.flash(ui.pinned.data.id); }
    else this.engine?.reveal(ui.pinned);
  }

  /** A short sentence on what is now selected and explored, for screen readers. */
  private describe() {
    const { ui } = this;
    const parts: string[] = [];
    if (ui.pinned?.kind === "node") parts.push(`Selected ${ui.pinned.data.label}, ${ui.pinned.data.degree} ${ui.pinned.data.degree === 1 ? "link" : "links"} shown.`);
    else if (ui.pinned?.kind === "edge") parts.push(sentence(`Selected the link from ${this.label(ui.pinned.data.source)} to ${this.label(ui.pinned.data.target)}`));
    else if (ui.selection) parts.push("The selection is not shown in this view.");
    else parts.push("Selection cleared.");
    if (ui.focus) parts.push(sentence(`Exploring ${ui.focus.hops === 1 ? "the direct links" : `${ui.focus.hops} links out`} from ${this.label(ui.focus.id)}`));
    return parts.join(" ");
  }

  /** A company's name in this cutoff's snapshot, or else the one search finds it by. */
  label(id: string) {
    return this.scene.byId.get(id)?.label ?? this.snapshot().nodes.find((node) => node.id === id)?.label
      ?? this.companies.find((company) => company.id === id)?.label ?? id.split(":").slice(1).join(":");
  }

  /** Selects an item, or clears the selection with null. Exploration stays as it is. */
  select(item: Item | null, origin: string | null = null) {
    this.navigate({ selection: selectionOf(item), focus: this.ui.focus, origin: item?.kind === "edge" ? origin : null });
  }

  /** A click on the canvas: selects an item, or clears the selection when it is the one already selected. */
  togglePin(item: Item | null) {
    this.select(item && keyOf(item) === keyOf(this.ui.pinned) ? null : item);
  }

  /** Selects an item from a list or the inspector. */
  pin(item: Item | null, origin: string | null = null) { this.select(item, origin); }

  /** Selects a company by id, keeping any exploration. */
  selectCompany(id: string) { this.navigate({ selection: { kind: "node", id }, focus: this.ui.focus, origin: null }); }

  /** The trail's first step: nothing selected or explored. */
  showFullGraph() { this.navigate({ selection: null, focus: null, origin: null }); }

  /** Switches layout in place. Company focus needs a company before it can open. */
  setLayout(layout: Layout): boolean {
    const { selection, focus, origin } = this.ui;
    const company = selection?.kind === "node" ? selection.id : focus?.id ?? origin;
    if (layout === "focus" && !company) return false;
    const nextSelection: Selection | null = selection ?? (company ? { kind: "node", id: company } : null);
    this.navigate({ selection: nextSelection, focus: layout === "focus" && company ? { id: company, hops: 1 } : null,
      origin: selection?.kind === "edge" ? company : null });
    return true;
  }

  /** Draws only a company and its links, out to `hops` steps, and selects it. */
  explore(id: string, hops = 1) {
    this.navigate({ selection: { kind: "node", id }, focus: { id, hops: clamp(hops, 1, MAX_HOPS) }, origin: null });
  }

  /** Reaches one link further out from the company being explored. */
  expand() {
    const { focus } = this.ui;
    if (focus && focus.hops < MAX_HOPS) this.navigate({ selection: this.ui.selection, focus: { ...focus, hops: focus.hops + 1 }, origin: this.ui.origin });
  }

  canExpand() { return Boolean(this.ui.focus && this.ui.focus.hops < MAX_HOPS); }

  returnToFullGraph() {
    this.setLayout("network");
  }

  /**
   * Steps through the selected company's relationships, or those of the company the selected relationship was reached
   * from, active ones first and then those with most evidence.
   */
  stepRelationship(by: number) {
    const { ui } = this;
    const origin = ui.pinned?.kind === "node" ? ui.pinned.data.id : ui.origin;
    if (!origin) return;
    const links = [...(this.scene.adjacency.get(origin) || [])].sort((a, b) => Number(b.status === "active") - Number(a.status === "active")
      || b.range.length - a.range.length || a.id - b.id);
    if (!links.length) return;
    const at = ui.pinned?.kind === "edge" ? links.findIndex((edge) => edge.id === ui.pinned!.data.id) : -1;
    const next = at < 0 ? (by > 0 ? 0 : links.length - 1) : (at + by + links.length) % links.length;
    const edge = this.scene.edgeById.get(links[next].id);
    if (edge) this.select({ kind: "edge", data: edge }, origin);
  }

  /** Clears the selection, the exploration, the search, the filters and the period, and fits the whole graph. */
  startOver() {
    this.changeView(() => {
      const { ui } = this;
      this.stopPlay();
      ui.query = ""; ui.single = false; ui.lastRange = null;
      ui.statuses = new Set(DEFAULT_STATUSES.split(" ")); ui.types = new Set(this.data.community_types);
      ui.minimumEvidence = 1; ui.scope = "all"; ui.changesOnly = false; ui.community = null;
      ui.index = this.lastIndex(); ui.from = this.data.snapshots.length > 1 ? 0 : null;
      ui.focus = null; ui.layoutType = null; ui.found = null;
      this.panels = withoutGroup(withoutGroup(this.panels, "focus"), "inspector");
      this.buildScene();
      this.navigate({ selection: null, focus: null, origin: null });
      ui.announcement = "Started over with the full graph.";
      this.engine?.fitSoon();
    });
  }

  back() { this.go(-1); }
  forward() { this.go(1); }

  private go(by: number) {
    const target = this.cursor + by;
    if (!this.entries[target]) return;
    if (this.browserHistory) history.go(by); else this.restore(target);
  }

  /** Returns to a recorded step and to the camera it was left with. */
  private restore(index: number) {
    this.changeView(() => {
      const entry = this.entries[index];
      this.entries[this.cursor].camera = this.engine?.camera() ?? null;
      const previousFocus = this.ui.focus;
      this.cursor = index;
      this.apply(entry);
      if (entry.camera) this.engine?.setCamera(entry.camera, sameFocus(previousFocus, entry.focus));
      else this.moveTo("reveal", previousFocus);
    });
  }

  /** Follows the browser's Back and Forward, and links edited or pasted into the address bar. */
  listenHistory() {
    try { history.replaceState({ linkage: this.cursor, load: this.load }, "", location.href); } catch { this.browserHistory = false; }
    const onPop = (event: PopStateEvent) => {
      const state = event.state as { linkage?: unknown; load?: unknown; overlay?: unknown } | null;
      const leftOverlay = this.onOverlayEntry;
      const close = this.closeSearch ?? (leftOverlay && this.listsCoverPage() ? () => this.closeLists() : null);
      this.onOverlayEntry = state?.load === this.load && state.overlay === true;
      close?.();
      if (state?.load === this.load && state.linkage === this.cursor && (leftOverlay || this.onOverlayEntry)) {
        // The search or the lists were already closed, so this Back was meant for the step before it.
        if (leftOverlay && !this.onOverlayEntry && !close) history.back();
        else this.syncHash();
        return;
      }
      if (state?.load === this.load && typeof state.linkage === "number" && this.entries[state.linkage]) { this.restore(state.linkage); return; }
      // A link pasted or edited in the address bar starts a fresh trail.
      this.readHash(location.hash);
      this.undoSteps.length = 0;
      this.periodDrag = null;
      this.cameraOnAttach = null;
      this.panels = withoutGroup(withoutGroup(this.panels, "focus"), "inspector");
      this.entries = [this.entry()];
      this.cursor = 0;
      try { history.replaceState({ linkage: 0, load: this.load }, "", location.href); } catch { /* File pages may refuse. */ }
      this.buildScene();
      this.emit();
      this.refit();
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }

  // ---- the address ----------------------------------------------------------------------------------------------------

  /** The view as a link: selection, exploration, period and any filter that differs from how the page opens. */
  hash() {
    const { ui, data } = this;
    const params = new URLSearchParams();
    if (ui.selection) params.set(ui.selection.kind === "node" ? "company" : "link", String(ui.selection.id));
    if (ui.selection?.kind === "edge" && ui.origin) params.set("via", ui.origin);
    if (ui.focus) { params.set("explore", ui.focus.id); if (ui.focus.hops > 1) params.set("hops", String(ui.focus.hops)); }
    if (ui.layoutType && this.allTypes.size > 1) params.set("layout-type", ui.layoutType);
    if (ui.from === null) { if (ui.index !== this.lastIndex()) params.set("cutoff", data.snapshots[ui.index].cutoff.slice(0, 10)); }
    else if (ui.from !== 0 || ui.index !== this.lastIndex() || ui.single) {
      params.set("years", this.yearly ? this.yearTexts().join("-") : `${ui.from}-${ui.index}`);
      if (ui.single) params.set("single", "1");
    }
    const statuses = ui.statuses ? [...ui.statuses].sort().join(" ") : "all";
    if (statuses !== DEFAULT_STATUSES) params.set("status", statuses);
    const types = [...ui.types].sort().join(" ");
    if (types !== [...data.community_types].sort().join(" ")) params.set("types", types || "none");
    if (ui.minimumEvidence > 1) params.set("evidence", String(ui.minimumEvidence));
    if (ui.scope !== "all") params.set("scope", ui.scope);
    if (ui.changesOnly) params.set("changes", "1");
    if (ui.community !== null) params.set("community", String(ui.community));
    const text = params.toString();
    return text ? `#${text}` : "";
  }

  private syncHash() {
    const hash = this.hash();
    if (hash === location.hash || (!hash && !location.hash)) return;
    try { history.replaceState(history.state, "", hash || location.pathname + location.search); } catch { /* File pages may refuse. */ }
  }

  /** Reads a link made by `hash`, ignoring anything it cannot use. What the link leaves out takes its default. */
  private readHash(hash: string) {
    const { ui, data } = this;
    const params = new URLSearchParams(hash.replace(/^#/, ""));
    this.stopPlay();
    ui.index = this.lastIndex(); ui.from = data.snapshots.length > 1 ? 0 : null; ui.single = false; ui.lastRange = null;
    ui.statuses = new Set(DEFAULT_STATUSES.split(" ")); ui.types = new Set(data.community_types);
    ui.minimumEvidence = 1; ui.scope = "all"; ui.changesOnly = false; ui.community = null;
    ui.query = ""; ui.found = null; ui.hover = null;
    const years = params.get("years")?.match(/^(\d+)-(\d+)$/);
    if (years && ui.from !== null) {
      const [first, last] = this.yearly ? [this.yearIndex.get(Number(years[1])), this.yearIndex.get(Number(years[2]))]
        : [Number(years[1]), Number(years[2]) - 1];
      if (first !== undefined && last !== undefined && first <= last && last + 1 <= this.lastIndex()) {
        ui.from = first; ui.index = last + 1;
        ui.single = params.get("single") === "1" && first === last;
      }
    }
    const cutoff = params.get("cutoff");
    if (cutoff && ui.from === null) {
      const index = data.snapshots.findIndex((snap) => snap.cutoff.startsWith(cutoff));
      if (index >= 0) ui.index = index;
    }
    const status = params.get("status");
    if (status) ui.statuses = status === "all" ? null : new Set(status.split(" ").filter((value) => value));
    const types = params.get("types");
    if (types) ui.types = new Set(types === "none" ? [] : types.split(" ").filter((type) => data.types.includes(type)));
    const evidence = Number(params.get("evidence"));
    if (evidence > 1) ui.minimumEvidence = evidence;
    const scope = params.get("scope");
    if (scope === "within" || scope === "between") ui.scope = scope;
    ui.changesOnly = params.get("changes") === "1";
    const community = params.get("community");
    ui.community = community !== null && /^\d+$/.test(community) ? Number(community) : null;
    const explore = params.get("explore");
    const layoutType = params.get("layout-type");
    ui.layoutType = layoutType && this.allTypes.has(layoutType) ? layoutType : null;
    const owned = Boolean(data.owns) && (ui.types.has("owns") || ui.layoutType === "owns");
    const snap = this.snapshotAt(this.snapshotIndex(), owned), companies = this.companiesWith(owned);
    const known = (id: string | null) => Boolean(id && companies.some((node) => node.id === id));
    ui.focus = explore && known(explore) ? { id: explore, hops: clamp(Number(params.get("hops")) || 1, 1, MAX_HOPS) } : null;
    const company = params.get("company"), link = Number(params.get("link"));
    ui.selection = known(company) ? { kind: "node", id: company! }
      : link && snap.edges.some((edge) => edge.id === link) ? { kind: "edge", id: link } : null;
    const via = params.get("via");
    ui.origin = ui.selection?.kind === "edge" && known(via) ? via : null;
  }

  // ---- play ---------------------------------------------------------------------------------------------------------

  /** Stops play. A paused replay remembers where it was going, so the button resumes it; any other move forgets it. */
  stopPlay(pause = false) {
    const { ui } = this;
    if (!pause) { ui.replay = null; ui.playhead = null; }
    if (!ui.playing) return;
    clearInterval(ui.playing);
    ui.playing = null;
    this.emit();
  }

  togglePlay() {
    const { ui } = this;
    if (ui.playing) { this.stopPlay(ui.replay !== null); return; }
    this.changeView(() => { this.startPlayback(); return true; });
  }

  private startPlayback() {
    const { ui } = this;
    if (ui.replay || (ui.from !== null && ui.index - 1 > ui.from)) {
      // A range of years replays its filings as they came: its first year alone, then each next year added, until it
      // stops on the whole range it started from. A paused replay carries on from where it stopped.
      if (!ui.replay) {
        ui.replay = { first: ui.from!, end: ui.index };
        ui.replayLabel = this.rangeLabel();
        ui.playhead = ui.from! + 1;
        this.buildScene();
      }
      const { first, end } = ui.replay;
      ui.playing = window.setInterval(() => {
        ui.playhead = Math.min(end, (ui.playhead ?? first) + 1);
        this.buildScene();
        this.emit();
        if (ui.playhead >= end) this.stopPlay();
      }, 1500);
      return;
    }
    // A point steps through the cutoffs and a single year slides forward, each from the start again once at the end.
    if (ui.index >= this.lastIndex()) {
      if (ui.from === null) this.setIndex(0, true); else this.setView(1, 0, true);
    }
    ui.playing = window.setInterval(() => {
      this.step(1);
      if (ui.index >= this.lastIndex()) this.stopPlay();
    }, 1500);
  }
}

/** Re-renders the calling component whenever the viewer changes. */
export function useViewer(viewer: Viewer) {
  useSyncExternalStore(viewer.subscribe, viewer.getRevision);
  return viewer;
}
