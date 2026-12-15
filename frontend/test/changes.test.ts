import assert from "node:assert/strict";
import { test } from "node:test";
import { companyChanges, describeChange } from "../src/changes.ts";
import type { RangedEdge } from "../src/types.ts";

const DAY = 86_400_000;
const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const edge = (id: number, type: string, source: string, target: string, claims: number[], extra: Partial<RangedEdge> = {}): RangedEdge => ({
  id, type, source, target, claims, range: claims, status: "active", evidence_count: claims.length, exposure: null,
  valid_from: null, valid_to: null, last_confirmed_at: null, ...extra,
});
const opts = { start: null, staleAfterDays: 456 };
const kinds = (changes: { kind: string; side: string | null }[]) => changes.map((c) => `${c.kind}:${c.side}`);

test("a link is first named once, then confirmed once per filing date", () => {
  const claims = { 1: { role: "customer", kind: "asserts" }, 2: { role: "customer", kind: "asserts" }, 3: { role: "customer", kind: "asserts" } };
  const times = new Map([[1, at("2020-02-01")], [2, at("2020-02-01")], [3, at("2021-02-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2, 3])], claims, times, opts);
  assert.deepEqual(kinds(changes), ["confirmed:own", "first_named:own"]);
  assert.equal(changes[1].time, at("2020-02-01"));
});

test("the other side's filing is reported as theirs", () => {
  const claims = { 1: { role: "supplier", kind: "asserts" }, 2: { role: "supplier", kind: "terminates" } };
  const times = new Map([[1, at("2019-03-01")], [2, at("2022-03-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2])], claims, times, opts);
  assert.deepEqual(kinds(changes), ["ended:others", "first_named:others"]);
  assert.equal(changes[0].other, "buyer");
});

test("a change in a stated percentage is reported, and 'named' is not a figure", () => {
  const claims = { 1: { role: "customer", kind: "asserts", exposure: "12% revenue" }, 2: { role: "customer", kind: "asserts", exposure: "named" },
    3: { role: "customer", kind: "asserts", exposure: "18% revenue" } };
  const times = new Map([[1, at("2020-01-01")], [2, at("2021-01-01")], [3, at("2022-01-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2, 3])], claims, times, opts);
  const exposure = changes.find((c) => c.kind === "exposure");
  assert.deepEqual([exposure?.before, exposure?.after], ["12% revenue", "18% revenue"]);
});

test("a stale link goes stale the stated number of days after it was last confirmed", () => {
  const claims = { 1: { role: "competitor", kind: "asserts" } };
  const times = new Map([[1, at("2018-01-01")]]);
  const changes = companyChanges("a", [edge(1, "competes_with", "a", "b", [1], { status: "stale", last_confirmed_at: "2018-01-01T00:00:00Z" })],
    claims, times, opts);
  assert.deepEqual(kinds(changes), ["stale:null", "first_named:own"]);
  assert.equal(changes[0].time, at("2018-01-01") + 456 * DAY);
});

test("a range keeps only changes made public in it, but first named still means first ever", () => {
  const claims = { 1: { role: "partner", kind: "asserts" }, 2: { role: "partner", kind: "asserts" } };
  const times = new Map([[1, at("2015-01-01")], [2, at("2021-01-01")]]);
  const changes = companyChanges("a", [edge(1, "partners_with", "a", "b", [1, 2])], claims, times, { ...opts, start: at("2020-01-01") });
  assert.deepEqual(kinds(changes), ["confirmed:own"]);
});

test("ownership is left out", () => {
  const changes = companyChanges("parent", [edge(1, "owns", "parent", "child", [1])], { 1: { role: "subsidiary", kind: "asserts" } },
    new Map([[1, at("2020-01-01")]]), opts);
  assert.deepEqual(changes, []);
});

test("each change reads as a sentence from the right side", () => {
  const base = { time: 0, edgeId: 1, type: "supplies_to", other: "b", claim: 1 };
  assert.equal(describeChange({ ...base, kind: "first_named", side: "own", role: "customer" }, "Maker", "Buyer", "Supplies to", 456),
    "Maker names Buyer as a customer");
  assert.equal(describeChange({ ...base, kind: "ended", side: "others", role: "supplier" }, "Maker", "Buyer", "Supplies to", 456),
    "Buyer says Maker is no longer a supplier");
  assert.equal(describeChange({ ...base, kind: "stale", side: null, claim: null }, "Maker", "Buyer", "Supplies to", 456),
    "No filing has confirmed the supplies to link with Buyer for 456 days");
});

test("rewording an exposure without changing its percentage is no change", () => {
  const claims = { 1: { role: "customer", kind: "asserts", exposure: "10% or more total revenue in 2011" },
    2: { role: "customer", kind: "asserts", exposure: "10% or more revenue in 2011" }, 3: { role: "customer", kind: "asserts", exposure: "major" },
    4: { role: "customer", kind: "asserts", exposure: "primarily" } };
  const times = new Map([[1, at("2012-01-01")], [2, at("2013-01-01")], [3, at("2014-01-01")], [4, at("2015-01-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2, 3, 4])], claims, times, opts);
  assert.equal(changes.filter((c) => c.kind === "exposure").length, 0);
});
