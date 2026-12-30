import assert from "node:assert/strict";
import { test } from "node:test";
import { communityLabel, namedByLabel, namesLabel, namingView, reporterOf, sentence } from "../src/naming.ts";
import type { RangedEdge } from "../src/types.ts";

const edge = (id: number, type: string, source: string, target: string, range: number[]): RangedEdge => ({
  id, type, source, target, range, claims: range, status: "active", evidence_count: range.length, exposure: null,
  valid_from: null, valid_to: null, last_confirmed_at: null,
});
const label = (id: string) => id;

test("the role fixes which end of a supply link filed it", () => {
  const link = edge(1, "supplies_to", "maker", "buyer", []);
  assert.equal(reporterOf(link, { role: "customer" }), "maker");
  assert.equal(reporterOf(link, { role: "supplier" }), "buyer");
  assert.equal(reporterOf(link, {}), null);
  assert.equal(reporterOf(edge(2, "competes_with", "a", "b", []), { role: "competitor" }), "a");
});

test("a supply link stated by both ends appears on both sides", () => {
  const view = namingView("maker", [edge(1, "supplies_to", "maker", "buyer", [10, 11])],
    { 10: { role: "customer" }, 11: { role: "supplier" } }, () => true, label);
  assert.deepEqual(view.names, [{ other: "buyer", roles: ["customer"], statements: 1, oneSided: false }]);
  assert.deepEqual(view.namedBy, [{ other: "buyer", roles: ["supplier"], statements: 1, oneSided: false }]);
});

test("a rival that files and does not name the company back is one-sided", () => {
  const view = namingView("hotel", [edge(1, "competes_with", "platform", "hotel", [20, 21])],
    { 20: { role: "competitor" }, 21: { role: "competitor" } }, () => true, label);
  assert.deepEqual(view.names, []);
  assert.deepEqual(view.namedBy, [{ other: "platform", roles: ["competitor"], statements: 2, oneSided: true }]);
});

test("a company without filings cannot be one-sided", () => {
  const view = namingView("filer", [edge(1, "competes_with", "filer", "name:rival", [30])], { 30: { role: "competitor" } },
    (id) => id === "filer", label);
  assert.equal(view.names[0].oneSided, false);
});

test("ownership and claims outside the range are left out", () => {
  const view = namingView("parent", [edge(1, "owns", "parent", "child", [40]), edge(2, "partners_with", "parent", "ally", [])],
    { 40: { role: "subsidiary" } }, () => true, label);
  assert.deepEqual(view, { names: [], namedBy: [] });
});

test("roles read as a short phrase on each side", () => {
  assert.equal(namesLabel({ roles: ["customer", "supplier"] }), "customer, supplier");
  assert.equal(namedByLabel({ roles: ["customer"] }), "Calls it a customer");
  assert.equal(namedByLabel({ roles: ["competitor", "customer", "partner"] }), "Calls it a competitor, customer and partner");
  assert.equal(namedByLabel({ roles: ["owner"] }), "Calls it an owner");
});

test("a sentence ending in a company name has one full stop", () => {
  assert.equal(sentence("Filings that name AMKOR TECHNOLOGY, INC."), "Filings that name AMKOR TECHNOLOGY, INC.");
  assert.equal(sentence("Filings that name NVIDIA CORP"), "Filings that name NVIDIA CORP.");
});

test("a community is named by its most connected members and how many others it has", () => {
  assert.equal(communityLabel(["A", "B", "C", "D"], 136), "A and B + 134");
  assert.equal(communityLabel(["A", "B"], 2), "A and B");
});
