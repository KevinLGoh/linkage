import { useState, type RefObject } from "react";
import { STATUS_STROKE, TYPE_LABEL, TYPE_STROKE } from "../data";
import { useViewer, type Viewer } from "../viewer";

export function Topbar({ viewer, search }: { viewer: Viewer; search: RefObject<HTMLInputElement | null> }) {
  const { ui, data } = useViewer(viewer);
  // Counted as the query is typed, against the companies shown then.
  const [count, setCount] = useState("");
  const onQuery = (query: string) => {
    viewer.setQuery(query);
    setCount(query.trim() ? `${viewer.found().length}` : "");
  };
  return (
    <header className="topbar">
      <div className="brand"><span className="brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
        <span><b>Company links</b><small id="brand-sub">{`${data.snapshots.length} cutoffs · ${Object.keys(data.documents).length} filings`}</small></span></div>
      <div className="controls">
        <label className="search-control">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 21-4.35-4.35m2.35-5.65a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" /></svg>
          <input id="search" ref={search} type="search" placeholder="Find a company…" autoComplete="off" aria-label="Find a company"
            value={ui.query} onChange={(event) => onQuery(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") viewer.pinFound();
              if (event.key === "Escape") { onQuery(""); event.currentTarget.blur(); }
            }} />
          <span id="search-count" className="search-count">{count}</span><kbd id="search-key" hidden={Boolean(ui.query)}>/</kbd>
        </label>
        <label className="select-control"><span>Status</span>
          <select id="status" aria-label="Filter by status" defaultValue="" onChange={(event) => viewer.setStatuses(event.currentTarget.value)}>
            <option value="">All statuses</option>
            <option value="active">Active only</option>
            <option value="active stale">Active and stale</option>
            <option value="ended conflicted">Ended or conflicted</option>
          </select></label>
      </div>
      <div className="type-toggles" id="types" role="group" aria-label="Relationship types">
        {data.types.map((type) => {
          const swatch = type === "supplies_to" ? STATUS_STROKE.active : TYPE_STROKE[type];
          const dashed = type === "competes_with" || type === "partners_with";
          return (
            <button key={type} type="button" className="type-toggle" aria-pressed={ui.types.has(type)} onClick={() => viewer.toggleType(type)}>
              <i style={{ color: swatch, borderTopStyle: dashed ? "dashed" : undefined }} />{TYPE_LABEL[type] || type}
            </button>
          );
        })}
      </div>
    </header>
  );
}
