import { useRef, type RefObject } from "react";
import logo from "../assets/linkage.svg";
import { STATUS_STROKE, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Select } from "./ui/select";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

export function Topbar({ viewer, search }: { viewer: Viewer; search: RefObject<HTMLInputElement | null> }) {
  const { ui, data } = useViewer(viewer);
  const onQuery = (query: string) => viewer.setQuery(query);
  const filters = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(filters);
  // Counts changes from how the page opens, so the badge never suggests a filter nobody set.
  const defaultTypes = new Set(data.community_types);
  const typesChanged = ui.types.size !== defaultTypes.size || [...ui.types].some((type) => !defaultTypes.has(type));
  const status = ui.statuses ? [...ui.statuses].join(" ") : "";
  const statusChanged = status !== "active stale";
  const filterCount = Number(statusChanged) + Number(typesChanged) + Number(ui.minimumEvidence > 1) + Number(ui.scope !== "all")
    + Number(ui.changesOnly)
    + Number(ui.community !== null) + Number(Boolean(ui.focusedNode));
  const found = ui.query.trim() ? viewer.found() : [];
  const choose = (node: (typeof found)[number]) => {
    viewer.pin({ kind: "node", data: node });
    onQuery("");
    search.current?.blur();
  };
  return (
    <nav className="topbar" aria-label="Graph navigation">
      <img className="brand" src={logo} alt="Linkage" width={132} height={33} />
      <div className="controls">
        <div className="search-wrapper">
          <div className="search-control">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 21-4.35-4.35m2.35-5.65a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" /></svg>
            <Input id="search" ref={search} type="search" placeholder="Find a company…" autoComplete="off" aria-label="Find a company"
              aria-controls={ui.query.trim() ? "search-results" : undefined} value={ui.query} onChange={(event) => onQuery(event.currentTarget.value)}
              onKeyDown={(event) => {
                // A pinned company shows its own neighbours, so the search stops dimming them once Enter has picked it.
                if (event.key === "Enter" && viewer.pinFound()) { onQuery(""); event.currentTarget.blur(); }
                // Escape here only clears the search; the page-wide Escape, which unpins, must not see it.
                if (event.key === "Escape") { event.stopPropagation(); onQuery(""); event.currentTarget.blur(); }
              }} />
            <span id="search-count" className="search-count" role="status">{ui.query.trim() ? `${found.length} found` : ""}</span>
          </div>
          {ui.query.trim() && <div className="search-results" id="search-results" role="group" aria-label="Company search results">
            {found.length ? found.map((node) => <button type="button" key={node.id}
              onMouseDown={(event) => event.preventDefault()} onClick={() => choose(node)}>
              <span><b>{node.label}</b><small>{node.kind === "issuer" ? "SEC filer" : "Named company"}</small></span>
              <small>{`${node.degree} links`}</small></button>) : <p>No companies found in the current view.</p>}
          </div>}
        </div>
        <details className="filter-menu" ref={filters}>
          <summary><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 5h14M6 10h8M8 15h4" /></svg>
            Filters{filterCount > 0 && <span>{filterCount}</span>}</summary>
          <div className="filter-popover">
            <div className="filter-fields">
              <label className="filter-field"><span>Status</span><span className="filter-select">
                  <Select id="status" aria-label="Filter by status" value={status}
                    onChange={(event) => viewer.setStatuses(event.currentTarget.value)}>
                    <option value="">All statuses</option>
                    <option value="active">Active only</option>
                    <option value="active stale">Current links</option>
                    <option value="ended conflicted">Ended or conflicted</option>
                  </Select>
                  <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
                </span></label>
              <label className="filter-field"><span>Evidence</span><span className="filter-select">
                  <Select aria-label="Minimum filing statements" value={String(ui.minimumEvidence)}
                    onChange={(event) => viewer.setMinimumEvidence(Number(event.currentTarget.value))}>
                    <option value="1">One or more statements</option>
                    <option value="2">Two or more statements</option>
                    <option value="3">Three or more statements</option>
                    <option value="5">Five or more statements</option>
                  </Select>
                  <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
                </span></label>
              <label className="filter-field"><span>Network scope</span><span className="filter-select">
                  <Select aria-label="Filter by network scope" value={ui.scope}
                    onChange={(event) => viewer.setScope(event.currentTarget.value as typeof ui.scope)}>
                    <option value="all">All links</option>
                    <option value="within">Within communities</option>
                    <option value="between">Between communities</option>
                  </Select>
                  <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
                </span></label>
              <button type="button" className="filter-change" aria-pressed={ui.changesOnly} onClick={() => viewer.toggleChangesOnly()}>
                <span aria-hidden="true">✓</span><span>Changes since previous cutoff</span>
              </button>
            </div>
            {ui.community !== null && <div className="filter-active"><span>One community isolated</span>
              <Button variant="ghost" size="sm" onClick={() => viewer.setCommunity(null)}>Show all</Button></div>}
            {ui.focusedNode && <div className="filter-active"><span>Selected company focused</span>
              <Button variant="ghost" size="sm" onClick={() => viewer.toggleFocus()}>Show all</Button></div>}
            <div className="filter-label">Relationships</div>
            <div className="type-toggles" id="types" role="group" aria-label="Relationship types">
              {data.types.map((type) => {
                const swatch = type === "supplies_to" ? STATUS_STROKE.active : TYPE_STROKE[type];
                const dashed = type === "competes_with" || type === "partners_with";
                return (
                  <Button key={type} variant="ghost" size="sm" className="type-toggle" aria-pressed={ui.types.has(type)}
                    onClick={() => viewer.toggleType(type)}>
                    <span className="type-check" aria-hidden="true">✓</span>
                    <i style={{ color: swatch, borderTopStyle: dashed ? "dashed" : undefined }} />{TYPE_LABEL[type] || type}
                  </Button>
                );
              })}
            </div>
            {filterCount > 0 && <Button variant="outline" size="sm" className="reset-filters" onClick={() => viewer.resetFilters()}>
              Reset graph filters</Button>}
          </div>
        </details>
      </div>
    </nav>
  );
}
