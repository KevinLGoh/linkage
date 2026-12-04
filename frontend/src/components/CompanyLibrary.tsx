import { useRef, useState } from "react";
import { checkpoint, trackingChanges, useCompanyLibrary, type CompanyLibrary, type SavedCompany } from "../company-library";
import { TYPE_LABEL } from "../data";
import type { Viewer } from "../viewer";
import { Button } from "./ui/button";

export function CompanyActions({ library, company, viewer }: { library: CompanyLibrary; company: SavedCompany; viewer: Viewer }) {
  const { data, persisted } = useCompanyLibrary(library);
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState("");
  const [message, setMessage] = useState("");
  const following = data.tracked.some(entry => entry.id === company.id);
  const names = data.lists.map(list => list.name);

  return <>
    <Button variant="outline" size="sm" onClick={() => {
      setName("");
      setChosen(names[0] || "");
      dialog.current?.showModal();
    }}>Add to List</Button>
    <Button variant="outline" size="sm" aria-pressed={following} title="Review changes in newer graph exports under Lists"
      onClick={() => {
        library.toggle(company, checkpoint(viewer.data, company.id));
        setMessage(following ? "Company removed from tracking." : "Company added to Tracking in Lists.");
      }}>{following ? "Tracking" : "Track Company"}</Button>
    {message && <p className="company-action-message" role="status">{message}{!persisted && " Browser storage is unavailable. Export your lists to keep changes."}</p>}
    <dialog ref={dialog} className="shortcuts company-list-dialog" aria-labelledby="add-to-list-title">
      <form onSubmit={event => {
        event.preventDefault();
        const list = chosen || name.trim();
        if (!list) return;
        library.add(list, company);
        dialog.current?.close();
        setMessage(`${company.name} saved to ${list}.`);
      }}>
        <div className="shortcuts-head"><h2 id="add-to-list-title">Add to List</h2>
          <Button variant="ghost" size="icon" aria-label="Close Add to List" onClick={() => dialog.current?.close()}>×</Button></div>
        <p>{company.name}</p>
        {!!names.length && <label>List<select className="ui-select" value={chosen} onChange={event => setChosen(event.currentTarget.value)}>
          {names.map(name => <option key={name}>{name}</option>)}<option value="">Create a new list</option>
        </select></label>}
        {!chosen && <label>New list name<input className="ui-input" value={name} maxLength={80} required
          onChange={event => setName(event.currentTarget.value)} /></label>}
        <div className="dock-actions"><Button size="sm" type="submit" disabled={!chosen && !name.trim()}>Save company</Button>
          <Button variant="ghost" size="sm" onClick={() => dialog.current?.close()}>Cancel</Button></div>
      </form>
    </dialog>
  </>;
}

export function CompanyLibraryPanel({ library, viewer, mode }: { library: CompanyLibrary; viewer: Viewer; mode: "saved" | "tracking" }) {
  const { data, persisted } = useCompanyLibrary(library);
  const [message, setMessage] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const showCompany = (company: SavedCompany) => {
    const available = viewer.data.snapshots.some(snapshot => snapshot.nodes.some(node => node.id === company.id));
    return <Button variant="ghost" size="sm" disabled={!available} title={available ? undefined : "Company missing from this export"}
      onClick={() => viewer.findCompany(company.id)}>{company.name}</Button>;
  };

  return <div className="library-panel" id="lists-library" role="tabpanel" aria-labelledby={`lists-${mode}-tab`}>
    {mode === "saved" ? <>
      <div className="dock-actions">
        <Button variant="outline" size="sm" onClick={() => file.current?.click()}>Import lists</Button>
        <Button variant="outline" size="sm" onClick={() => {
          const url = URL.createObjectURL(new Blob([library.export()], { type: "application/json" }));
          const download = document.createElement("a");
          download.href = url;
          download.download = "linkage-lists.json";
          download.click();
          window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        }}>Export lists</Button>
        <input ref={file} type="file" hidden accept="application/json,.json" onChange={async event => {
          const input = event.currentTarget;
          const selected = input.files?.[0];
          input.value = "";
          if (!selected) return;
          try {
            if (selected.size > 5_000_000) throw new Error("The lists file is too large.");
            library.import(await selected.text());
            setMessage("Lists and tracked companies imported.");
          } catch (error) {
            setMessage(error instanceof Error && !(error instanceof SyntaxError) ? error.message : "Choose a Linkage lists export.");
          }
        }} />
      </div>
      {message && <p role="status">{message}</p>}
      {!data.lists.length && <p>Select a company and choose Add to List to create a saved list.</p>}
      {data.lists.map(list => <section className="library-section" key={list.name}>
        <h3>{list.name}</h3>
        {list.companies.length ? <ul>{list.companies.map(company => <li key={company.id}>
          {showCompany(company)}<Button variant="ghost" size="sm" aria-label={`Remove ${company.name} from ${list.name}`}
            onClick={() => library.remove(list.name, company.id)}>Remove</Button>
        </li>)}</ul> : <p>This list is empty.</p>}
      </section>)}
    </> : <>
      <p>Updates appear here when you open a newer graph export.</p>
      {!data.tracked.length && <p>Select a company and choose Track Company to follow it.</p>}
      {data.tracked.map(company => {
        const latest = checkpoint(viewer.data, company.id);
        const changes = trackingChanges(latest, company.checked);
        return <section className="library-section" key={company.id}>
          <div className="library-company">{showCompany(company)}
            <Button variant="ghost" size="sm" aria-label={`Stop tracking ${company.name}`}
              onClick={() => library.toggle(company, latest)}>Stop tracking</Button></div>
          {changes.length ? <>
            <ul className="library-changes">{changes.map(change => <li key={change.key}>
              <b>{change.company}</b><span>{TYPE_LABEL[change.type] || change.type} · {change.changes.join(" · ")}</span>
            </li>)}</ul>
            <Button variant="outline" size="sm" onClick={() => library.markReviewed(company.id, latest)}>Mark reviewed</Button>
          </> : <p>No changes since the last review in this export.</p>}
        </section>;
      })}
    </>}
    {!persisted && <p role="status">Browser storage is unavailable. Export your lists to keep changes.</p>}
  </div>;
}
