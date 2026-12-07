import { useEffect, useRef, useState } from "react";
import { search, searchIndex } from "../search";
import { useViewer, type Viewer } from "../viewer";
import { Button } from "./ui/button";

export function CompanyPicker({ viewer, onClose }: { viewer: Viewer; onClose(): void }) {
  const { scene } = useViewer(viewer);
  const dialog = useRef<HTMLDialogElement>(null);
  const results = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const entries = searchIndex(viewer.snapshot());
  const shown = (id: string) => scene.byId.has(id);
  const companies = query.trim() ? search(entries, query, shown, 30).map(({ entry }) => entry)
    : [...entries].sort((a, b) => Number(shown(b.id)) - Number(shown(a.id)) || b.degree - a.degree || a.label.localeCompare(b.label)).slice(0, 12);

  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    element?.querySelector("input")?.focus();
  }, []);

  const choose = (id: string) => {
    viewer.explore(id);
    dialog.current?.close();
  };

  return <dialog className="shortcuts company-picker" ref={dialog} aria-labelledby="picker-title" onClose={onClose}
    onClick={(event) => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
    <div className="shortcuts-head"><h2 id="picker-title">Choose a company to focus on</h2>
      <Button variant="ghost" size="icon" aria-label="Close company picker" onClick={() => dialog.current?.close()}>×</Button></div>
    <input className="ui-input" type="search" aria-label="Search companies in this snapshot" placeholder="Search companies in this snapshot…"
      value={query} autoFocus onChange={(event) => setQuery(event.currentTarget.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter" && companies[0]) { event.preventDefault(); choose(companies[0].id); }
        if (event.key === "ArrowDown") { event.preventDefault(); results.current?.querySelector("button")?.focus(); }
      }} />
    <ul ref={results} aria-label="Matching companies" onKeyDown={(event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      const buttons = [...event.currentTarget.querySelectorAll("button")];
      const next = buttons.indexOf(document.activeElement as HTMLButtonElement) + (event.key === "ArrowDown" ? 1 : -1);
      if (next >= 0 && next < buttons.length) { event.preventDefault(); buttons[next].focus(); }
    }}>
      {companies.map(({ id, label }) => <li key={id}><Button variant="ghost" onClick={() => choose(id)}>{label}</Button></li>)}
    </ul>
    {!companies.length && <p role="status">No matching companies in this snapshot.</p>}
  </dialog>;
}
