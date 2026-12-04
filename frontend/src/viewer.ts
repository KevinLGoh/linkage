import { useSyncExternalStore } from "react";
import { clamp, claimTimes, day, isNewYear, keyOf, matches } from "./data";
import type { GraphEngine } from "./engine/engine";
import { buildScene, EMPTY_SCENE } from "./engine/scene";
import type { Highlight, Item, Payload, Scene, SceneNode, Snapshot } from "./types";

export interface UI extends Highlight {
  index: number; from: number | null; statuses: Set<string> | null; types: Set<string>;
  minimumEvidence: number; scope: "all" | "within" | "between"; changesOnly: boolean;
  playing: number | null; replay: { first: number; end: number } | null; replayLabel: string;
  playhead: number | null;
  single: boolean; lastRange: { index: number; from: number } | null;
  focusedNode: string | null; community: number | null;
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
  scene: Scene = EMPTY_SCENE;
  /** Counts scene builds, so the inspector redraws its panel only when what it shows may have changed. */
  version = 0;
  private placed = 0;
  private revision = 0;
  private readonly nodeCache = new Map<string, SceneNode>();
  private readonly listeners = new Set<() => void>();
  private engine: GraphEngine | null = null;
  private insets = { top: 150, bottom: 120 };

  constructor(data: Payload) {
    this.data = data;
    this.claimTime = claimTimes(data);
    this.yearly = data.snapshots.every((snap) => isNewYear(snap.cutoff));
    this.yearIndex = new Map(data.snapshots.slice(0, -1).map((snap, i) => [Number(snap.cutoff.slice(0, 4)), i]));
    this.ui = { index: data.snapshots.length - 1, from: data.snapshots.length > 1 ? 0 : null, query: "",
      statuses: new Set(["active", "stale"]),
      types: new Set(data.community_types), minimumEvidence: 1, scope: "all", changesOnly: false,
      hover: null, pinned: null, playing: null, replay: null, replayLabel: "",
      playhead: null, single: false, lastRange: null, focusedNode: null, community: null, labelDensity: "key" };
    this.buildScene();
  }

  // ---- React and the engine -----------------------------------------------------------------------------------------

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  readonly getRevision = () => this.revision;

  private emit() {
    this.revision += 1;
    this.engine?.invalidate();
    for (const listener of this.listeners) listener();
  }

  attach(engine: GraphEngine) {
    this.engine = engine;
    engine.setInsets(this.insets.top, this.insets.bottom, false);
    engine.setScene(this.scene, this.placed);
    engine.settle();
  }

  detach(engine: GraphEngine) {
    if (this.engine === engine) this.engine = null;
  }

  zoomBy(factor: number) { this.engine?.zoomBy(factor, undefined, undefined, true); }
  fit() { this.engine?.fit(true); }
  /** How much of the canvas the header and the timeline cover; a change refits the graph into what is left. */
  setInsets(top: number, bottom: number) {
    if (top === this.insets.top && bottom === this.insets.bottom) return;
    this.insets = { top, bottom };
    this.engine?.setInsets(top, bottom);
  }

  // ---- reading the view ---------------------------------------------------------------------------------------------

  snapshotIndex() { return this.ui.playhead ?? this.ui.index; }
  snapshot(): Snapshot { return this.data.snapshots[this.snapshotIndex()]; }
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

  private buildScene() {
    const { ui, data } = this;
    // A range keeps the view knowable at its end and shows only evidence that became public on or after its start, so
    // every claim it can show was already in the end cutoff's snapshot.
    const start = ui.from === null ? null : Date.parse(data.snapshots[ui.from].cutoff);
    const snap = this.snapshot();
    const previous = data.snapshots[this.snapshotIndex() - 1];
    const before = new Map((previous?.edges || []).map((edge) => [edge.id, edge]));
    const changedEdges = ui.changesOnly ? new Set(snap.edges.filter((edge) => {
      const old = before.get(edge.id);
      return !old || old.status !== edge.status || old.evidence_count !== edge.evidence_count || old.claims.length !== edge.claims.length;
    }).map((edge) => edge.id)) : null;
    const built = buildScene(snap, {
      types: ui.types, statuses: ui.statuses, minimumEvidence: ui.minimumEvidence, scope: ui.scope,
      changedEdges, start, focusedNode: ui.focusedNode, community: ui.community,
    }, this.claimTime, this.nodeCache);
    this.scene = built.scene;
    this.placed = built.placed;
    this.version += 1;
    const resolve = (item: Item | null): Item | null => {
      if (!item) return null;
      if (item.kind === "node") { const node = this.scene.byId.get(item.data.id); return node ? { kind: "node", data: node } : null; }
      const edge = this.scene.edgeById.get(item.data.id);
      return edge ? { kind: "edge", data: edge } : null;
    };
    ui.hover = resolve(ui.hover);
    ui.pinned = resolve(ui.pinned);
    this.engine?.setScene(this.scene, this.placed, ui.playhead !== null);
  }

  /**
   * Moves the view. A point is the cutoff `index`. A range is the filing years from `from` to `index - 1`, both included:
   * filing year i runs from cutoff i to cutoff i + 1, so a range of one year has `index === from + 1`.
   */
  setView(index: number, from: number | null, refit: boolean) {
    const { ui } = this;
    if (from === null) ui.index = clamp(index, 0, this.lastIndex());
    else {
      ui.from = clamp(from, 0, this.lastIndex() - 1);
      ui.index = clamp(index, ui.from + 1, this.lastIndex());
    }
    this.buildScene();
    this.emit();
    if (refit) this.engine?.fitSoon();
  }

  setIndex(index: number, refit: boolean) { this.setView(index, this.ui.from, refit); }

  /** Steps the view: a point moves by one cutoff, a range slides with its width kept, until it meets an end. */
  step(by: number) {
    const { ui } = this;
    if (ui.from === null) { this.setIndex(ui.index + by, false); return; }
    const shift = clamp(by, -ui.from, this.lastIndex() - ui.index);
    if (shift) this.setView(ui.index + shift, ui.from + shift, false);
  }

  /**
   * Single year shows one filing year with one handle; Year range, two handles. Going to Single year keeps the range's
   * last year and remembers the range, which going back restores.
   */
  setSingle(single: boolean) {
    const { ui } = this;
    if (single === ui.single || ui.from === null) return;
    this.stopPlay();
    ui.single = single;
    if (single) {
      ui.lastRange = { index: ui.index, from: ui.from };
      this.setView(ui.index, ui.index - 1, false);
    } else if (ui.lastRange) this.setView(ui.lastRange.index, ui.lastRange.from, false);
    else this.emit();
  }

  /** Applies typed years, or returns why it cannot. */
  applyYears(fromText: string, toText: string): string | null {
    const read = this.readYears(fromText, toText);
    if ("error" in read) return read.error;
    this.stopPlay();
    this.setView(read.last + 1, read.first, false);
    return null;
  }

  toggleType(type: string) {
    const { types } = this.ui;
    if (types.has(type)) types.delete(type); else types.add(type);
    this.buildScene();
    this.emit();
  }

  setStatuses(value: string) {
    this.ui.statuses = value ? new Set(value.split(" ")) : null;
    this.buildScene();
    this.emit();
  }

  setMinimumEvidence(value: number) {
    this.ui.minimumEvidence = Math.max(1, value);
    this.buildScene(); this.emit(); this.engine?.fitSoon();
  }

  setScope(scope: UI["scope"]) {
    this.ui.scope = scope;
    this.buildScene(); this.emit(); this.engine?.fitSoon();
  }

  toggleChangesOnly() {
    this.ui.changesOnly = !this.ui.changesOnly;
    this.buildScene(); this.emit(); this.engine?.fitSoon();
  }

  setCommunity(colour: number | null) {
    this.ui.community = this.ui.community === colour ? null : colour;
    this.buildScene();
    this.emit();
    this.engine?.fitSoon();
  }

  toggleFocus() {
    const pinned = this.ui.pinned;
    if (this.ui.focusedNode) this.ui.focusedNode = null;
    else if (pinned?.kind === "node") this.ui.focusedNode = pinned.data.id;
    else return;
    this.buildScene();
    this.emit();
    this.engine?.fitSoon();
  }

  focusNode(node: SceneNode | null) {
    this.ui.focusedNode = node?.id ?? null;
    if (node) { this.ui.pinned = { kind: "node", data: node }; this.ui.hover = null; }
    this.buildScene();
    this.emit();
    this.engine?.fitSoon();
  }

  toggleLabelDensity() {
    this.ui.labelDensity = this.ui.labelDensity === "key" ? "more" : "key";
    this.emit();
  }

  resetFilters() {
    this.ui.statuses = new Set(["active", "stale"]);
    this.ui.types = new Set(this.data.community_types);
    this.ui.minimumEvidence = 1;
    this.ui.scope = "all";
    this.ui.changesOnly = false;
    this.ui.community = null;
    this.ui.focusedNode = null;
    this.buildScene();
    this.emit();
    this.engine?.fitSoon();
  }

  setQuery(query: string) {
    this.ui.query = query;
    this.emit();
  }

  /** The companies a search finds, filers first, then by links shown. */
  found() {
    const { query } = this.ui;
    return this.scene.nodes.filter((node) => matches(node, query))
      .sort((a, b) => Number(b.kind === "issuer") - Number(a.kind === "issuer") || b.degree - a.degree);
  }

  /** Pins the first company the search finds and moves the camera to it. Returns whether there was one. */
  pinFound() {
    const [first] = this.found();
    if (!first) return false;
    this.ui.pinned = { kind: "node", data: first };
    this.engine?.centreOn(first);
    this.emit();
    return true;
  }

  setHover(item: Item | null) {
    this.ui.hover = item;
    this.emit();
  }

  /** Pins an item, or unpins it when it is the one already pinned. */
  togglePin(item: Item | null) {
    const wasFocused = Boolean(this.ui.focusedNode);
    this.ui.pinned = item && keyOf(item) === keyOf(this.ui.pinned) ? null : item;
    if (!this.ui.pinned) this.ui.focusedNode = null;
    if (wasFocused && !this.ui.focusedNode) { this.buildScene(); this.engine?.fitSoon(); }
    this.emit();
  }

  /** Pins an item from the inspector, which ends any preview the pointer was giving and brings the item into view. */
  pin(item: Item | null) {
    const wasFocused = Boolean(this.ui.focusedNode);
    this.ui.pinned = item;
    if (!item) {
      this.ui.focusedNode = null;
      if (wasFocused) { this.buildScene(); this.engine?.fitSoon(); }
    }
    else if (this.ui.focusedNode && item.kind === "node") {
      this.ui.focusedNode = item.data.id;
      this.buildScene();
    }
    if (item) { this.ui.hover = null; this.engine?.reveal(item); }
    this.emit();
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
      this.emit();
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
    this.emit();
  }
}

/** Re-renders the calling component whenever the viewer changes. */
export function useViewer(viewer: Viewer) {
  useSyncExternalStore(viewer.subscribe, viewer.getRevision);
  return viewer;
}
