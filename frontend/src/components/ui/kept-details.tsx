import type { ReactNode } from "react";
import { usePanel } from "../../panels";
import type { Viewer } from "../../viewer";

/** A section that opens and closes, which undo puts back as it was. */
export function KeptDetails({ viewer, slot, className, children }: { viewer: Viewer; slot: string; className: string; children: ReactNode }) {
  const [open, setOpen] = usePanel(viewer, slot, false);
  return <details className={className} open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>{children}</details>;
}
