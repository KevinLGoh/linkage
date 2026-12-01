import { useRef, useState, type RefObject } from "react";
import { STATUS_STROKE, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Select } from "./ui/select";
import { useCloseOnOutside } from "./ui/useCloseOnOutside";

export function Topbar({ viewer, search }: { viewer: Viewer; search: RefObject<HTMLInputElement | null> }) {
  const { ui, data } = useViewer(viewer);
  // Counted as the query is typed, against the companies shown then.
  const [count, setCount] = useState("");
  const onQuery = (query: string) => {
    viewer.setQuery(query);
    setCount(query.trim() ? `${viewer.found().length}` : "");
  };
  const filters = useRef<HTMLDetailsElement>(null);
  useCloseOnOutside(filters);
  // Counts changes from how the page opens, so the badge never suggests a filter nobody set.
  const defaultTypes = new Set(data.community_types);
  const typesChanged = ui.types.size !== defaultTypes.size || [...ui.types].some((type) => !defaultTypes.has(type));
  const filterCount = Number(ui.statuses !== null) + Number(typesChanged);
  const status = ui.statuses ? [...ui.statuses].join(" ") : "";
  return (
    <header className="topbar">
      <div className="brand"><span className="brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
        <b>Linkage</b></div>
      <div className="controls">
        <label className="search-control">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 21-4.35-4.35m2.35-5.65a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" /></svg>
          <Input id="search" ref={search} type="search" placeholder="Find a company…" autoComplete="off" aria-label="Find a company"
            value={ui.query} onChange={(event) => onQuery(event.currentTarget.value)}
            onKeyDown={(event) => {
              // A pinned company shows its own neighbours, so the search stops dimming them once Enter has picked it.
              if (event.key === "Enter" && viewer.pinFound()) { onQuery(""); event.currentTarget.blur(); }
              // Escape here only clears the search; the page-wide Escape, which unpins, must not see it.
              if (event.key === "Escape") { event.stopPropagation(); onQuery(""); event.currentTarget.blur(); }
            }} />
          <span id="search-count" className="search-count">{count}</span><kbd id="search-key" hidden={Boolean(ui.query)}>/</kbd>
        </label>
        <details className="filter-menu" ref={filters}>
          <summary><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 5h14M6 10h8M8 15h4" /></svg>
            Filters{filterCount > 0 && <span>{filterCount}</span>}</summary>
          <div className="filter-popover">
            <label className="filter-status"><span>Status</span>
              <Select id="status" aria-label="Filter by status" value={status}
                onChange={(event) => viewer.setStatuses(event.currentTarget.value)}>
                <option value="">All statuses</option>
                <option value="active">Active only</option>
                <option value="active stale">Active and stale</option>
                <option value="ended conflicted">Ended or conflicted</option>
              </Select></label>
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
          </div>
        </details>
      </div>
    </header>
  );
}
