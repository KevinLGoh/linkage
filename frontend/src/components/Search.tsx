import { useEffect, useRef, useState, type RefObject } from "react";
import { day, kindLabel } from "../data";
import type { SearchEntry } from "../search";
import { plural } from "./panel-parts";
import { COMPACT_LAYOUT, useViewer, type Reach, type Viewer } from "../viewer";

interface Option { entry: SearchEntry; reach: Reach; group?: string; alias?: string }

const REACH_NOTE: Record<Reach, string> = { shown: "", filters: "hidden by filters", period: "not filed in this period" };

/**
 * A combobox over every company in the page. Up and Down move through the results, Enter picks one and Escape
 * clears the box and leaves it. With nothing typed it offers recent and suggested companies.
 */
export function SearchBox({ viewer, input }: { viewer: Viewer; input: RefObject<HTMLInputElement | null> }) {
  const { ui } = useViewer(viewer);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const list = useRef<HTMLUListElement>(null);
  const query = ui.query.trim();

  const options: Option[] = !open ? [] : query
    ? viewer.search(query).map((hit) => ({ entry: hit.entry, reach: viewer.reach(hit.entry.id), alias: hit.alias }))
    : [...viewer.recentCompanies().map((entry, i) => ({ entry, reach: viewer.reach(entry.id), group: i ? undefined : "Recent" })),
      ...viewer.suggestedCompanies().map((entry, i) => ({ entry, reach: "shown" as Reach, group: i ? undefined : "Most linked filers" }))];
  const expanded = open && (options.length > 0 || Boolean(query));
  // `options` is empty while the list is closed, so a key that opens it reads the fresh list on the next render.
  const current = Math.min(active, Math.max(0, options.length - 1));

  useEffect(() => { setActive(0); }, [query]);
  useEffect(() => {
    if (expanded) list.current?.querySelector(`#search-option-${current}`)?.scrollIntoView({ block: "nearest" });
  }, [current, expanded]);

  const choose = (option: Option | undefined) => {
    if (!option) return;
    viewer.setQuery("");
    setOpen(false);
    viewer.findCompany(option.entry.id);
    // Focus the layout so keyboard navigation can continue from the selected company.
    (document.getElementById("graph") ?? document.getElementById("relationship-view"))?.focus({ preventScroll: true });
  };

  const close = () => { viewer.setQuery(""); input.current?.blur(); };

  return (
    <div className="search-wrapper">
      <div className="search-control">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m21 21-4.35-4.35m2.35-5.65a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" /></svg>
        <input id="search" ref={input} className="ui-input" type="text" placeholder="Find a company…" autoComplete="off" spellCheck={false}
          role="combobox" aria-label="Find a company" aria-autocomplete="list" aria-expanded={expanded} aria-controls="search-results"
          aria-activedescendant={expanded && options.length ? `search-option-${current}` : undefined}
          value={ui.query} onChange={(event) => { viewer.setQuery(event.currentTarget.value); setOpen(true); }}
          onFocus={() => { setOpen(true); if (window.matchMedia(COMPACT_LAYOUT).matches) viewer.searchOpened(close); }}
          // Text left behind would keep the rest of the graph dimmed.
          onBlur={() => { setOpen(false); viewer.setQuery(""); viewer.searchClosed(); }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              if (!expanded) { setOpen(true); return; }
              const by = event.key === "ArrowDown" ? 1 : -1;
              setActive((current + by + options.length) % Math.max(1, options.length));
            } else if (event.key === "Enter") {
              event.preventDefault();
              if (expanded) choose(options[current]);
            } else if (event.key === "Escape") {
              // Escape here belongs to the search; the page-wide Escape, which clears the selection, must not see it.
              event.stopPropagation();
              close();
            }
          }} />
        <kbd className="search-key" aria-hidden="true">/</kbd>
      </div>
      {expanded && <ul className="search-results" id="search-results" role="listbox" ref={list} aria-label="Companies">
        {options.length ? options.flatMap((option, i) => [
          ...(option.group ? [<li key={option.group} className="search-group" role="presentation">{option.group}</li>] : []),
          <li key={option.entry.id} id={`search-option-${i}`} role="option"
          aria-selected={i === current} className={i === current ? "active" : undefined}
          onMouseDown={(event) => event.preventDefault()} onMouseMove={() => { if (i !== current) setActive(i); }}
          onClick={() => choose(option)}>
          <span><b>{option.entry.label}{option.alias && <span className="search-alias">{` (matched ${option.alias})`}</span>}</b>
            <small>{kindLabel(option.entry)}{option.reach !== "shown" && <em>{`, ${REACH_NOTE[option.reach]}`}</em>}
              {viewer.data.successions?.[option.entry.id] && `, taken over by ${viewer.data.successions[option.entry.id].name} (${day(viewer.data.successions[option.entry.id].date)})`}</small></span>
          <small>{`${plural(option.entry.degree, "link")} in total, before filters`}</small></li>])
          : <li className="search-empty" role="presentation">No company matches “{query}”.</li>}
      </ul>}
    </div>
  );
}
