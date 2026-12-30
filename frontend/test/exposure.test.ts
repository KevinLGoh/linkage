import assert from "node:assert/strict";
import { test } from "node:test";
import { byMetric, exposureCsv, exposureView, needsWording, parseExposure, splitQuote } from "../src/exposure.ts";
import type { RangedEdge, Unnamed } from "../src/types.ts";

const at = (date: string) => Date.parse(`${date}T00:00:00Z`);
const edge = (id: number, source: string, target: string, range: number[]): RangedEdge => ({
  id, type: "supplies_to", source, target, claims: range, range, status: "active", evidence_count: range.length, exposure: null,
  valid_from: null, valid_to: null, last_confirmed_at: null,
});
const label = (id: string) => id.toUpperCase();
const opts = { start: null, cutoff: at("2030-01-01") };

test("a stated share gives its percentage, whether it is a floor, and its measure", () => {
  assert.deepEqual(parseExposure("12% revenue"), { value: 12, amount: "12%", bounded: false, atLeast: false, metric: "revenue", text: "12% revenue" });
  assert.equal(parseExposure("more than 10% net accounts receivable")?.atLeast, true);
  assert.equal(parseExposure("more than 10% net accounts receivable")?.metric, "receivables");
  assert.equal(parseExposure(">10% total revenues")?.atLeast, true);
  assert.equal(parseExposure("11% net sales")?.metric, "revenue");
  assert.equal(parseExposure("turnover 14%")?.atLeast, false);
  assert.equal(parseExposure("% SalesRevenueNet"), null);
  assert.equal(parseExposure("named"), null);
});

test("bounds and ranges keep their wording and are not read as exact shares", () => {
  const read = (text: string) => { const figure = parseExposure(text)!; return [figure.value, figure.amount, figure.bounded, figure.atLeast]; };
  assert.deepEqual(read("10% or more of total revenue"), [10, "10% or more", true, true]);
  assert.deepEqual(read(">10% total revenues"), [10, "more than 10%", true, true]);
  assert.deepEqual(read("10% or less of revenue"), [10, "10% or less", true, false]);
  assert.deepEqual(read("less than 10% revenue"), [10, "less than 10%", true, false]);
  assert.deepEqual(read("not more than 10% revenue"), [10, "not more than 10%", true, false]);
  assert.deepEqual(read("12% to 18%, inclusive, of revenue"), [12, "12% to 18%, inclusive", true, false]);
  assert.deepEqual(read("more than 12%, less than 18% of revenue"), [12, "more than 12%, less than 18%", true, false]);
  assert.deepEqual(read("51%–73% of annual sales"), [51, "51%–73%", true, false]);
  assert.deepEqual(read("approximately 12% revenue"), [12, "approximately 12%", false, false]);
});

test("only the first percentage's own bound counts", () => {
  assert.equal(parseExposure("88% sales collectively in 2008; >10% total sales in 2008")?.bounded, false);
  assert.equal(parseExposure("39%, 30% and 26% of revenue")?.amount, "39%");
  assert.equal(parseExposure("12% revenue (2017); 11% (2016)")?.amount, "12%");
});

test("a quote is split around its figure, or not at all when it does not state it", () => {
  assert.deepEqual(splitQuote("In 2025, 8% and 10 percent or less of sales", parseExposure("10% or less of sales")!),
    ["In 2025, 8% and ", "10 percent or less", " of sales"]);
  assert.equal(splitQuote("Acme 110% 24.5%", parseExposure("24% revenue")!), null);
});

test("a share that may not be of the whole total needs its wording", () => {
  assert.deepEqual(["24% revenue", "24% of segment revenue", "40% sales combined", "14% of wafers", "14%"].map((text) => needsWording(parseExposure(text)!)),
    [false, true, true, true, false]);
});

test("the latest filing's shares come first, and older figures are kept apart", () => {
  const claims = {
    1: { role: "customer", exposure: "20% revenue", document_id: "k2019" },
    2: { role: "customer", exposure: "15% revenue", document_id: "k2021" },
    3: { role: "customer", exposure: "11% revenue", document_id: "k2019" },
  };
  const times = new Map([[1, at("2019-02-01")], [2, at("2021-02-01")], [3, at("2019-02-01")]]);
  const unnamed: Unnamed[] = [{ document_id: "k2021", issuer: "maker", role: "customer", label: "Customer A", method: "text", quote: "", exposure: "18% revenue" }];
  const view = exposureView("maker", [edge(1, "maker", "big", [1, 2]), edge(2, "maker", "old", [3])], claims, times, unnamed,
    (doc) => doc === "k2021" ? at("2021-02-01") : at("2019-02-01"), label, opts);
  assert.equal(view.latest?.document, "k2021");
  assert.deepEqual(view.latest?.rows.map((row) => [row.label, row.figure.value]), [["Customer A", 18], ["BIG", 15]]);
  assert.deepEqual(view.earlier.map((row) => [row.label, row.figure.value]), [["OLD", 11]]);
});

test("a share another filer states about the company is on the others' side", () => {
  const claims = { 1: { role: "customer", exposure: "30% revenue", document_id: "s2020" }, 2: { role: "customer", exposure: "35% revenue", document_id: "s2022" } };
  const times = new Map([[1, at("2020-03-01")], [2, at("2022-03-01")]]);
  const view = exposureView("buyer", [edge(1, "seller", "buyer", [1, 2])], claims, times, [], () => NaN, label, opts);
  assert.equal(view.latest, null);
  assert.deepEqual(view.others.map((row) => [row.label, row.figure.value]), [["SELLER", 35]]);
});

test("shares outside the range or after the cutoff are left out", () => {
  const unnamed: Unnamed[] = [{ document_id: "late", issuer: "maker", role: "customer", label: "Customer B", method: "text", quote: "", exposure: "40% revenue" }];
  const view = exposureView("maker", [], {}, new Map(), unnamed, () => at("2031-01-01"), label, opts);
  assert.equal(view.latest, null);
});

test("CSV cells that look like formulas are kept as text", () => {
  const view = { latest: { time: at("2021-02-01"), document: "k", rows: [{ other: null, label: "=HYPERLINK(\"x\")", role: "customer",
    figure: parseExposure("12% revenue")!, time: at("2021-02-01"), document: "k", claim: null, quote: "" }] }, earlier: [], others: [] };
  const csv = exposureCsv("Maker", view, (time) => new Date(time).toISOString().slice(0, 10));
  assert.equal(csv.split("\n")[1], `Maker,latest own filing,"'=HYPERLINK(""x"")",customer,12,12%,false,revenue,12% revenue,,,2021-02-01,k`);
});

test("one filing's repeated shares for a counterparty make one row", () => {
  const claims = { 1: { role: "customer", exposure: "91% revenue", document_id: "k" }, 2: { role: "customer", exposure: "91% revenue", document_id: "k" },
    3: { role: "customer", exposure: "87% revenue", document_id: "k" }, 4: { role: "customer", exposure: "40% receivables", document_id: "k" } };
  const times = new Map([1, 2, 3, 4].map((id) => [id, at("2026-05-21")]));
  const view = exposureView("maker", [edge(1, "maker", "apple", [3, 1, 2, 4])], claims, times, [], () => NaN, label, opts);
  assert.deepEqual(view.latest?.rows.map((row) => [row.figure.value, row.figure.metric, row.also]), [[91, "revenue", [87]], [40, "receivables", []]]);
});

test("an exact share comes before a threshold stated first", () => {
  const claims = { 1: { role: "customer", exposure: "10% or more of revenue", document_id: "k" }, 2: { role: "customer", exposure: "21.7% revenue", document_id: "k" } };
  const times = new Map([[1, at("2026-02-23")], [2, at("2026-02-23")]]);
  const view = exposureView("maker", [edge(1, "maker", "applied", [1, 2])], claims, times, [], () => NaN, label, opts);
  assert.deepEqual(view.latest?.rows.map((row) => [row.figure.value, row.figure.atLeast, row.also]), [[21.7, false, []]]);
});

test("a statement without a name joins the row that has the same exact share", () => {
  const claims = { 1: { role: "customer", exposure: "29.8% net sales", document_id: "k" } };
  const said = (label: string, exposure: string, quote = label): Unnamed =>
    ({ document_id: "k", issuer: "maker", role: "customer", label, method: "llm", quote, exposure });
  const unnamed = [said("one customer accounted for 29.8% of net sales", "29.8% net sales"), said("a second customer, 11.1%", "11.1% net sales"),
    said("11.1% came from another", "11.1% net sales"), said("a customer owed 29.8% of receivables", "29.8% receivables")];
  const view = exposureView("maker", [edge(1, "maker", "apple", [1])], claims, new Map([[1, at("2026-02-20")]]), unnamed,
    () => at("2026-02-20"), label, opts);
  assert.deepEqual(view.latest?.rows.map((row) => [row.label, row.repeats]), [["a customer owed 29.8% of receivables", undefined],
    ["APPLE", ["one customer accounted for 29.8% of net sales"]], ["a second customer, 11.1%", ["11.1% came from another"]]]);
  assert.match(exposureCsv("Maker", view, String), /one customer accounted for 29.8% of net sales/);
});

test("labelled customers and thresholds with equal shares stay apart", () => {
  const said = (label: string, exposure: string, quote = label): Unnamed =>
    ({ document_id: "k", issuer: "maker", role: "customer", label, method: "llm", quote, exposure });
  const unnamed = [said("Customer A", "11% revenue", "Customer A 11%"), said("Customer C", "11% revenue", "Customer C 11%"),
    said("one distributor", "more than 10% revenue"), said("two others", "more than 10% revenue")];
  const view = exposureView("maker", [], {}, new Map(), unnamed, () => at("2026-02-20"), label, opts);
  assert.equal(view.latest?.rows.length, 4);
});

test("a filer's latest filing keeps its share of each measure, grouped with revenue first", () => {
  const claims = { 1: { role: "customer", exposure: "30% revenue", document_id: "old" }, 2: { role: "customer", exposure: "40% receivables", document_id: "new" },
    3: { role: "customer", exposure: "10% or more of revenue", document_id: "new" }, 4: { role: "customer", exposure: "35% revenue", document_id: "new" } };
  const times = new Map([[1, at("2020-03-01")], [2, at("2022-03-01")], [3, at("2022-03-01")], [4, at("2022-03-01")]]);
  const view = exposureView("buyer", [edge(1, "seller", "buyer", [1, 2, 3, 4])], claims, times, [], () => NaN, label, opts);
  assert.deepEqual(byMetric(view.others).map(([metric, rows]) => [metric, rows.map((row) => row.figure.value)]),
    [["revenue", [35]], ["receivables", [40]]]);
});
