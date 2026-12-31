import { useEffect, useRef } from "react";
import { staleMeaning } from "../data";
import { Button } from "./ui/button";

const SHORTCUTS: [string[], string][] = [
  [["/", "Ctrl K", "⌘ K"], "Find a company"],
  [["L"], "Browse the graph as lists"],
  [["←", "↑", "→", "↓"], "On the graph, move to the nearest company in that direction"],
  [["Enter"], "On the graph, select the highlighted company"],
  [["[", "]"], "Previous or next relationship of the selected company"],
  [["E"], "Explore the selected company's connections, or return to the full graph"],
  [["X"], "Reach one more link out while exploring"],
  [["Alt ←", "Alt →"], "Back or forward through earlier selections"],
  [["Ctrl Z", "⌘ Z"], "Undo the last change to the view"],
  [["Esc"], "Clear the selection"],
  [["+", "−"], "Zoom in or out"],
  [["0"], "Fit the graph"],
  [[",", "."], "Previous or next period (← and → also work outside the graph)"],
  [["P"], "Play or pause the timeline"],
  [["?"], "Show this help"],
];

/** A modal page of help: how to read the graph, then the keyboard shortcuts. The browser returns focus to where it was when it closes. */
export function Help({ open, staleAfterDays, onClose }: { open: boolean; staleAfterDays: number; onClose(): void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) element.showModal();
    else if (!open && element.open) element.close();
  }, [open]);
  return (
    <dialog ref={dialog} className="shortcuts" aria-labelledby="help-title" onClose={onClose}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="shortcuts-head"><h2 id="help-title">Help</h2>
        <Button variant="ghost" size="icon" aria-label="Close help" onClick={onClose} autoFocus>×</Button></div>
      <h3>Reading the graph</h3>
      <ul>
        <li>Each link comes from a company’s SEC filing. Select a link to read the quote and open the filing.</li>
        <li>An active link was confirmed by a recent filing. {staleMeaning(staleAfterDays)}</li>
        <li>Company focus shows one company’s links. Network shows every company at once.</li>
        <li>The timeline sets which years of filings count. Counts in the view are for those years and the current filters.</li>
        <li>Search finds companies by former names, spellings and tickers too. It keeps your years and filters, and says when they hide a company.</li>
      </ul>
      <h3>Keyboard shortcuts</h3>
      <p>Shortcuts work when no text box has focus. Every canvas action also has a list or a button.</p>
      <dl>{SHORTCUTS.map(([keys, text]) => <div key={text}><dt>{keys.map((key) => <kbd key={key}>{key}</kbd>)}</dt><dd>{text}</dd></div>)}</dl>
    </dialog>
  );
}
