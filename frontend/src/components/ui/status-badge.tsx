import { Badge } from "./badge";

const label = (status: string) => {
  const words = status.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};

export function StatusBadge({ status }: { status: string }) {
  return <Badge className={`status-badge s-${status}`}>{label(status)}</Badge>;
}
