// Kept free of runtime imports so `node --test` can load it without the bundler.
import type { Payload } from "./types";

/** The companies here that the given one owns today, by name. */
export function ownedBy({ owners, companies }: Pick<Payload, "owners" | "companies">, id: string): { id: string; name: string }[] {
  const mine = new Set(Object.entries(owners ?? {}).filter(([, owner]) => owner.id === id).map(([company]) => company));
  return companies.filter((company) => mine.has(company.id)).map((company) => ({ id: company.id, name: company.label }))
    .sort((a, b) => a.name.localeCompare(b.name));
}
