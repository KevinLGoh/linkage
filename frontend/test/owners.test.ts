import assert from "node:assert/strict";
import { test } from "node:test";
import { ownedBy } from "../src/owners.ts";
import type { Company } from "../src/types.ts";

const company = (id: string, label: string): Company => ({ id, label, kind: "counterparty", degree: 1, aliases: [] });

test("a company's owned companies are listed by name", () => {
  const data = { companies: [company("p", "Parent"), company("z", "Zeta"), company("a", "Alpha"), company("o", "Other")],
    owners: { z: { name: "PARENT INC.", id: "p" }, a: { name: "PARENT INC.", id: "p" }, o: { name: "Elsewhere" } } };
  assert.deepEqual(ownedBy(data, "p"), [{ id: "a", name: "Alpha" }, { id: "z", name: "Zeta" }]);
  assert.deepEqual(ownedBy(data, "o"), []);
  assert.deepEqual(ownedBy({ companies: data.companies }, "p"), []);
});
