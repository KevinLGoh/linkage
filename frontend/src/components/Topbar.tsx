import { useRef, type RefObject } from "react";
import logo from "../assets/linkage.svg";
import { TYPE_LABEL } from "../data";
import { useViewer, type Layout, type Viewer } from "../viewer";
import { Button } from "./ui/button";
import { SearchBox } from "./Search";
import { Select } from "./ui/select";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

const LAYOUTS: [Layout, string][] = [["network", "Network"], ["focus", "Company focus"]];

export function Topbar({ viewer, search, listsOpen, onLists, onLayout }: {
  viewer: Viewer; search: RefObject<HTMLInputElement | null>; listsOpen: boolean; onLists(): void; onLayout(layout: Layout): void;
}) {
  const { ui, data } = useViewer(viewer);
  const filters = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(filters);
  const status = ui.statuses ? [...ui.statuses].join(" ") : "";
  const statusChanged = status !== "active stale";
  const filterCount = Number(statusChanged) + Number(ui.minimumEvidence > 1) + Number(ui.scope !== "all")
    + Number(ui.changesOnly) + Number(ui.community !== null);
  const allTypes = ui.types.size === data.types.length;
  const relationship = ui.types.size === 1 ? [...ui.types][0] : allTypes ? "all" : "custom";
  return (
    <nav className="topbar" aria-label="Graph navigation">
      <img className="brand" src={logo} alt="Linkage" width={132} height={33} />
      <div className="controls">
        <SearchBox viewer={viewer} input={search} />
        <Button variant="ghost" className="lists-button" id="lists-button" aria-label="Browse as lists" aria-expanded={listsOpen} aria-controls="lists"
          onClick={onLists}>
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 5h10M7 10h10M7 15h10M3 5h.01M3 10h.01M3 15h.01" /></svg>
          Lists</Button>
        <details className="filter-menu" ref={filters} data-dismiss-on-escape>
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
            {filterCount > 0 && <Button variant="outline" size="sm" className="reset-filters"
              onClick={() => viewer.resetFilters({ keepRelationshipType: true })}>Reset filters</Button>}
          </div>
        </details>
      </div>
      <div className="view-controls">
        <div className="view-layouts" role="group" aria-label="Graph layout">
          {LAYOUTS.map(([layout, label]) => <Button key={layout} variant="ghost" size="sm" aria-pressed={(ui.focus ? "focus" : "network") === layout}
            onClick={() => onLayout(layout)}>{label}</Button>)}
        </div>
        <Select className="relationship-selector" aria-label="Relationship type" value={relationship}
          onChange={(event) => viewer.setTypes(event.currentTarget.value === "all" ? data.types : [event.currentTarget.value])}>
          {relationship === "custom" && <option value="custom" disabled>{ui.types.size ? "Custom relationships" : "No relationships"}</option>}
          {data.types.map((type) => <option key={type} value={type}>{TYPE_LABEL[type] || type}</option>)}
          {data.types.length !== 1 && <option value="all">All relationships</option>}
        </Select>
      </div>
    </nav>
  );
}
