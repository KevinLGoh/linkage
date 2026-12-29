import assert from "node:assert/strict";
import { test } from "node:test";
import { byDay, changeCounts, companyChanges, describeChange } from "../src/changes.ts";
import { parseExposure } from "../src/exposure.ts";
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
  assert.deepEqual([exposure?.before?.value, exposure?.after?.value], [12, 18]);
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
  const says = (change: Partial<Parameters<typeof describeChange>[0]>) =>
    describeChange({ ...base, kind: "stale", side: null, ...change }, "Maker", "Buyer", 456);
  assert.equal(says({ kind: "first_named", side: "own", role: "customer" }), "First reported as a customer");
  assert.equal(says({ kind: "ended", side: "others", role: "supplier" }), "Maker reported as no longer a supplier");
  assert.equal(says({ kind: "exposure", side: "own", role: "customer", before: parseExposure("10% or more of revenue")!, after: parseExposure("18% revenue")! }),
    "Buyer’s share of Maker’s revenue changed from 10% or more to 18%");
  assert.equal(says({ kind: "exposure", side: "others", role: "supplier", before: parseExposure("5% purchases")!, after: parseExposure("9% purchases")! }),
    "Maker’s share of Buyer’s purchases changed from 5% to 9%");
  assert.equal(says({ claim: null }), "No filing has confirmed this link for 456 days");
});

test("rewording an exposure without changing its percentage is no change", () => {
  const claims = { 1: { role: "customer", kind: "asserts", exposure: "10% or more total revenue in 2011" },
    2: { role: "customer", kind: "asserts", exposure: "10% or more revenue in 2011" }, 3: { role: "customer", kind: "asserts", exposure: "major" },
    4: { role: "customer", kind: "asserts", exposure: "primarily" } };
  const times = new Map([[1, at("2012-01-01")], [2, at("2013-01-01")], [3, at("2014-01-01")], [4, at("2015-01-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2, 3, 4])], claims, times, opts);
  assert.equal(changes.filter((c) => c.kind === "exposure").length, 0);
});

const exposureChanges = (stated: [date: string, exposure: string][]) => {
  const claims = Object.fromEntries(stated.map(([, exposure], i) => [i + 1, { role: "customer", kind: "asserts", exposure }]));
  const times = new Map(stated.map(([date], i) => [i + 1, at(date)]));
  return companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", stated.map((_, i) => i + 1))], claims, times, opts)
    .filter((change) => change.kind === "exposure").map((change) => [change.before?.value, change.after?.value]);
};

test("shares of different measures, or for different years of one filing, are no change", () => {
  assert.deepEqual(exposureChanges([["2020-01-01", "12% revenue"], ["2020-01-01", "40% receivables"], ["2020-01-01", "9% revenue"]]), []);
  assert.deepEqual(exposureChanges([["2020-01-01", "12% revenue"], ["2020-01-01", "9% revenue"], ["2021-01-01", "15% revenue"], ["2021-01-01", "12% revenue"]]),
    [[12, 15]]);
  assert.deepEqual(exposureChanges([["2020-01-01", "12% of wafers"], ["2021-01-01", "30% of backlog"], ["2022-01-01", "14% of wafers"]]), [[12, 14]]);
});

test("endings count relationships, and one filing's repeated ending is one event", () => {
  const claims = Object.fromEntries([1, 2, 3].map((id) => [id, { role: "customer", kind: "terminates" }]));
  const times = new Map([[1, at("2020-01-01")], [2, at("2020-01-01")], [3, at("2021-01-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "buyer", [1, 2, 3])], claims, times, opts);
  assert.deepEqual(kinds(changes), ["ended:own", "ended:own"]);
  assert.deepEqual(changeCounts(changes), { first_named: 0, ended: 1, exposure: 0 });
});

test("the timeline groups changes by date, newest first", () => {
  const claims = { 1: { role: "customer", kind: "asserts" }, 2: { role: "customer", kind: "asserts" }, 3: { role: "customer", kind: "asserts" } };
  const times = new Map([[1, at("2020-01-01")], [2, at("2021-01-01")], [3, at("2020-01-01")]]);
  const changes = companyChanges("maker", [edge(1, "supplies_to", "maker", "x", [1]), edge(2, "supplies_to", "maker", "y", [2]),
    edge(3, "supplies_to", "maker", "z", [3])], claims, times, opts);
  assert.deepEqual(byDay(changes).map((group) => [group.date, group.changes.map((change) => change.other)]),
    [["2021-01-01", ["y"]], ["2020-01-01", ["x", "z"]]]);
});
