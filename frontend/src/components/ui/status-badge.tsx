import { statusLabel } from "../../data";
import { Badge } from "./badge";

export function StatusBadge({ status }: { status: string }) {
  return <Badge className={`status-badge s-${status}`}>{statusLabel(status)}</Badge>;
}
