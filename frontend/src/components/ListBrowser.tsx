import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { CompanyLibrary } from "../company-library";
import { DIRECTED, keyOf, kindLabel, kindOf, statusLabel, TYPE_LABEL } from "../data";
import type { Item, RangedEdge } from "../types";
import { usePanel } from "../panels";
import { useViewer, type Viewer } from "../viewer";
import { CompanyLibraryPanel } from "./CompanyLibrary";
import { plural } from "./panel-parts";
import { Button } from "./ui/button";
import { StatusBadge } from "./ui/status-badge";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

const DESKTOP_ROW = 44;
const MOBILE_ROW = 64;
const OVERSCAN = 6;

interface Row { key: string; item: Item; name: string; detail: string; count: string; status?: string }

const TABS = ["companies", "relationships", "saved", "tracking"] as const;
type Tab = typeof TABS[number];
type BrowseTab = "companies" | "relationships";
const SORTS: Record<BrowseTab, [string, string][]> = {
  companies: [["links", "Most links"], ["name", "Name"], ["kind", "Filers first"]],
  relationships: [["evidence", "Most evidence"], ["name", "Company name"], ["type", "Relationship type"], ["status", "Status"]],
};

/**
 * The graph as two lists, companies and relationships, for reading and choosing without the canvas. Only the rows in view
 * are rendered, so long lists stay quick. Choosing a row selects it on the canvas and in the inspector, and a selection
 * made elsewhere is highlighted here.
 */
export function ListBrowser({ viewer, library, onClose }: { viewer: Viewer; library: CompanyLibrary; onClose(): void }) {
  const { ui, scene, version } = useViewer(viewer);
  const relationshipTypes = viewer.relationshipTypes;
  const [tab] = usePanel<Tab>(viewer, "lists.tab", "companies");
  const browsing = tab === "companies" || tab === "relationships";
  const [text] = usePanel(viewer, "lists.text", "");
  const [sort, setSort] = usePanel(viewer, "lists.sort", "links");
  const [kind, setKind] = usePanel(viewer, "lists.kind", "all");
  const [type, setType] = usePanel(viewer, "lists.type", "all");
  const [status, setStatus] = usePanel(viewer, "lists.status", "all");
  const [active, setActive] = usePanel(viewer, "lists.active", 0);
  const [scroll, setScroll] = useState({ top: 0, height: 400 });
  const [rowHeight, setRowHeight] = useState(() => window.matchMedia("(max-width: 760px)").matches ? MOBILE_ROW : DESKTOP_ROW);
  const box = useRef<HTMLDivElement>(null);
  const mobileFilters = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(mobileFilters);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 760px)");
    const update = () => setRowHeight(media.matches ? MOBILE_ROW : DESKTOP_ROW);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => { if (type !== "all" && !relationshipTypes.has(type)) setType("all", false); }, [type, relationshipTypes]);
  useEffect(() => { if (status !== "all" && !scene.edges.some((edge) => edge.status === status)) setStatus("all", false); }, [status, scene]);
  const changeTab = (next: Tab) => {
    if (next === tab) return;
    viewer.setPanels({ "lists.tab": next, "lists.active": 0,
      ...(next === "companies" || next === "relationships" ? { "lists.sort": SORTS[next][0][0] } : {}) });
    if (box.current) box.current.scrollTop = 0;
  };
  const moveTab = (event: KeyboardEvent<HTMLButtonElement>, next: Tab) => {
    event.preventDefault();
    event.stopPropagation();
    changeTab(next);
    requestAnimationFrame(() => document.getElementById(`lists-${next}-tab`)?.focus());
  };

  const rows: Row[] = useMemo(() => {
    if (!browsing) return [];
    const needle = text.trim().toLocaleLowerCase();
    const name = (id: string) => scene.byId.get(id)?.label ?? id;
    const statements = (edge: RangedEdge) => ui.from === null ? edge.evidence_count : edge.range.length;
    if (tab === "companies") {
      return scene.nodes.filter((node) => (kind === "all" || kindOf(node) === kind) && (!needle || node.label.toLocaleLowerCase().includes(needle)))
        .sort((a, b) => sort === "name" ? a.label.localeCompare(b.label)
          : sort === "kind" ? Number(b.kind === "issuer") - Number(a.kind === "issuer") || b.degree - a.degree
          : b.degree - a.degree || a.label.localeCompare(b.label))
        .map((node) => ({ key: `node:${node.id}`, item: { kind: "node", data: node }, name: node.label,
          detail: kindLabel(node), count: plural(node.degree, "link") }));
    }
    return scene.edges.filter((edge) => (type === "all" || edge.type === type) && (status === "all" || edge.status === status)
      && (!needle || `${name(edge.source)} ${name(edge.target)}`.toLocaleLowerCase().includes(needle)))
      .sort((a, b) => sort === "name" ? name(a.source).localeCompare(name(b.source)) || name(a.target).localeCompare(name(b.target))
        : sort === "type" ? a.type.localeCompare(b.type) || statements(b) - statements(a)
        : sort === "status" ? a.status.localeCompare(b.status) || statements(b) - statements(a)
        : statements(b) - statements(a) || a.id - b.id)
      .map((edge) => ({ key: `edge:${edge.id}`, item: { kind: "edge", data: edge },
        name: `${name(edge.source)} ${DIRECTED.has(edge.type) ? "→" : "↔"} ${name(edge.target)}`,
        detail: TYPE_LABEL[edge.type] || edge.type, status: edge.status, count: plural(statements(edge), "statement") }));
    // `version` changes with every scene build, and `scene` with it.
  }, [tab, text, sort, kind, type, status, version]);

  const statuses = useMemo(() => [...new Set(scene.edges.map((edge) => edge.status))].sort(), [scene]);
  const current = Math.min(active, Math.max(0, rows.length - 1));
  const pinnedKey = keyOf(ui.pinned);

  const show = (index: number) => {
    const element = box.current;
    if (!element) return;
    const top = index * rowHeight;
    if (top < element.scrollTop) element.scrollTop = top;
    else if (top + rowHeight > element.scrollTop + element.clientHeight) element.scrollTop = top + rowHeight - element.clientHeight;
  };
  // A selection made elsewhere moves the highlight here. A filter that removes it returns to a remaining row,
  // including when the list had been scrolled far enough that none of those rows would otherwise be rendered.
  useLayoutEffect(() => {
    const index = rows.findIndex((row) => row.key === pinnedKey);
    const next = index >= 0 ? index : Math.min(active, Math.max(0, rows.length - 1));
    if (next !== active) setActive(next, false);
    show(next);
  }, [pinnedKey, rows, rowHeight]);
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const measure = () => setScroll({ top: element.scrollTop, height: element.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [browsing]);

  const move = (index: number) => { const next = Math.max(0, Math.min(rows.length - 1, index)); setActive(next, false); show(next); };
  const onListKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const page = Math.max(1, Math.floor(scroll.height / rowHeight) - 1);
    const moves: Record<string, number> = { ArrowDown: current + 1, ArrowUp: current - 1, PageDown: current + page, PageUp: current - page,
      Home: 0, End: rows.length - 1 };
    if (event.key in moves) { event.preventDefault(); event.stopPropagation(); move(moves[event.key]); }
    else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); if (rows[current]) viewer.pin(rows[current].item); }
  };

  const first = Math.max(0, Math.floor(scroll.top / rowHeight) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((scroll.top + scroll.height) / rowHeight) + OVERSCAN);
  const total = tab === "companies" ? viewer.snapshot().nodes.length : viewer.snapshot().edges.length;
  const noun = tab === "companies" ? "companies" : "relationships";
  const drawn = tab === "companies" ? scene.nodes.length : scene.edges.length;
  const hidden = total - drawn;
  const hiddenNote = hidden > 0 && <p className="lists-hidden">
    {ui.focus ? `${hidden} more are not among the links around ${viewer.label(ui.focus.id)}.`
      : `${hidden} more are hidden by the graph’s type, status and year filters.`}
    {" "}<button type="button" className="text-toggle" onClick={() => (ui.focus ? viewer.returnToFullGraph() : viewer.showAllLinks())}>
      {ui.focus ? "Show the network" : "Show all links"}</button></p>;
  const filterCount = Number(sort !== SORTS[tab as BrowseTab]?.[0][0]) + Number(tab === "companies" ? kind !== "all" : type !== "all")
    + Number(tab === "relationships" && status !== "all");

  return (
    <aside className="lists" id="lists" data-keep-scroll="lists" aria-label="Browse as lists"
      onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <div className="lists-head"><h2>Browse as lists</h2>
        <Button variant="ghost" size="icon" aria-label="Close lists" title="Close lists (Esc)" onClick={onClose} data-toggles-lists>×</Button></div>
      <div className="lists-tabs" role="tablist" aria-label="List">
        {TABS.map((name, index) => <button key={name} type="button" role="tab" id={`lists-${name}-tab`}
          aria-selected={tab === name} aria-controls={name === "saved" || name === "tracking" ? "lists-library" : "lists-rows"}
          tabIndex={tab === name ? 0 : -1} onClick={() => changeTab(name)}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") moveTab(event, TABS[(index + TABS.length - 1) % TABS.length]);
            else if (event.key === "ArrowRight") moveTab(event, TABS[(index + 1) % TABS.length]);
            else if (event.key === "Home") moveTab(event, "companies");
            else if (event.key === "End") moveTab(event, "tracking");
          }}>
          {{ companies: "Companies", relationships: "Relationships", saved: "Saved", tracking: "Tracking" }[name]}</button>)}
      </div>
      {browsing ? <>
      <div className="lists-tools">
        <input id="lists-filter" className="ui-input" type="search" placeholder={`Filter ${noun}…`} aria-label={`Filter ${noun} by name`}
          value={text} onChange={(event) => { viewer.setPanels({ "lists.text": event.currentTarget.value, "lists.active": 0 }, false); }}
          onKeyDown={(event) => { if (event.key === "ArrowDown") { event.preventDefault(); box.current?.focus(); } }} />
        <div className="lists-selects">
          <select className="ui-select" aria-label="Sort by" value={sort} onChange={(event) => setSort(event.currentTarget.value)}>
            {SORTS[tab].map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          {tab === "companies" ? <select className="ui-select" aria-label="Company kind" value={kind} onChange={(event) => setKind(event.currentTarget.value)}>
            <option value="all">All companies</option><option value="issuer">SEC filers</option><option value="registrant">SEC registrants</option>
            <option value="counterparty">Mentioned in filings</option></select>
            : <>
              <select className="ui-select" aria-label="Relationship type" value={type} onChange={(event) => setType(event.currentTarget.value)}>
                <option value="all">All types</option>{[...relationshipTypes].map((t) => <option key={t} value={t}>{TYPE_LABEL[t] || t}</option>)}</select>
              <select className="ui-select" aria-label="Status" value={status} onChange={(event) => setStatus(event.currentTarget.value)}>
                <option value="all">All statuses</option>{statuses.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}</select>
            </>}
        </div>
        <div className="lists-mobile-toolbar">
          <details className="lists-mobile-filters" ref={mobileFilters} data-dismiss-on-escape>
            <summary>Sort &amp; filter{filterCount > 0 && <span>{filterCount}</span>}</summary>
            <div className="lists-filter-sheet">
              <h3>Sort and filter</h3>
              <label><span>Sort by</span><select className="ui-select" aria-label="Sort by" value={sort}
                onChange={(event) => setSort(event.currentTarget.value)}>
                {SORTS[tab as BrowseTab].map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
              {tab === "companies" ? <label><span>Company kind</span><select className="ui-select" aria-label="Company kind" value={kind}
                onChange={(event) => setKind(event.currentTarget.value)}>
                <option value="all">All companies</option><option value="issuer">SEC filers</option><option value="registrant">SEC registrants</option>
                <option value="counterparty">Mentioned in filings</option></select></label>
                : <><label><span>Relationship type</span><select className="ui-select" aria-label="Relationship type" value={type}
                  onChange={(event) => setType(event.currentTarget.value)}>
                  <option value="all">All types</option>{[...relationshipTypes].map((t) => <option key={t} value={t}>{TYPE_LABEL[t] || t}</option>)}</select></label>
                  <label><span>Status</span><select className="ui-select" aria-label="Status" value={status}
                    onChange={(event) => setStatus(event.currentTarget.value)}>
                    <option value="all">All statuses</option>{statuses.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}</select></label></>}
            </div>
          </details>
          <p className="lists-scope" role="status" title={`${rows.length} ${noun} match the current list and graph filters`}>
            {`${rows.length} of ${total} ${noun} shown`}</p>
        </div>
        <p className="lists-scope lists-scope-desktop" role="status">{`${rows.length} of ${total} ${noun} shown`}</p>
        {hiddenNote}
      </div>
      <div className="lists-rows" id="lists-rows" ref={box} role="listbox" tabIndex={0}
        aria-labelledby={`lists-${tab}-tab`} aria-activedescendant={rows[current] ? `lists-row-${current}` : undefined}
        onKeyDown={onListKey} onScroll={(event) => setScroll({ top: event.currentTarget.scrollTop, height: event.currentTarget.clientHeight })}>
        <div style={{ height: rows.length * rowHeight + (rowHeight === MOBILE_ROW ? 20 : 0), position: "relative" }}>
          {rows.slice(first, last).map((row, offset) => {
            const index = first + offset;
            return <div key={row.key} id={`lists-row-${index}`} role="option" aria-selected={row.key === pinnedKey}
              aria-setsize={rows.length} aria-posinset={index + 1}
              className={`lists-row${index === current ? " active" : ""}${row.key === pinnedKey ? " selected" : ""}`}
              style={{ top: index * rowHeight }} onMouseDown={(event) => event.preventDefault()}
              onClick={() => { setActive(index, false); box.current?.focus(); viewer.pin(row.item); }}>
              <span className="lists-row-main"><b>{row.name}</b><small>{row.detail}</small></span>
              <span className="lists-row-meta">{row.status && <StatusBadge status={row.status} />}<small>{row.count}</small></span></div>;
          })}
        </div>
        {!rows.length && <p className="lists-empty">{`No ${noun} match. Clear the filter above, or change the graph filters.`}</p>}
      </div>
      </> : <CompanyLibraryPanel library={library} viewer={viewer} mode={tab} />}
    </aside>
  );
}
