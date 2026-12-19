import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { zlibSync } from "fflate";
import { decodeMeasure, readPacked } from "../src/packed.ts";
import { companyIndex, search } from "../src/search.ts";

const encode = (value: unknown) => Buffer.from(zlibSync(new TextEncoder().encode(JSON.stringify(value)))).toString("base64");
const node = (id: string) => ({ id, label: id, kind: "issuer", community: null, colour: null });
const snapshot = (...ids: string[]) => encode({ communities_by: "leiden", communities: [], nodes: ids.map(node), edges: [] });
const core = { types: ["owns", "supplies_to"], community_types: ["supplies_to"], documents: {}, failures: [], stale_after_days: 456,
  cutoffs: ["2020-01-01T00:00:00+00:00", "2021-01-01T00:00:00+00:00"], companies: [], claim_blocks: [{ filing: [1] }, { later: [3] }] };
const chunks = { "snapshot-0": snapshot("a"), "snapshot-1": snapshot("a", "b"), "claims-0": encode({ 1: { quote: "Müller buys “wafers”" } }),
  "claims-1": encode({ 3: { quote: "Later" } }),
  unnamed: encode([]) };
const owns = { owns: encode({ companies: [], claim_blocks: [{ exhibit: [2] }] }), "owns-claims-0": encode({ 2: { quote: "A subsidiary" } }),
  "owns-snapshot-0": encode({ nodes: [], edges: [] }), "owns-snapshot-1": encode({ nodes: [node("sub")], edges: [] }) };
const page = (held: Record<string, string>) => JSON.stringify({ core: encode(core), chunks: held });
const decoded = () => performance.getEntriesByType("measure").map((entry) => entry.name);

beforeEach(() => performance.clearMeasures());

test("opening a page decodes the core alone, then each part once when it is first read", () => {
  const data = readPacked(page({ ...chunks, ...owns }));
  assert.deepEqual(data.snapshots.map((snap) => snap.cutoff), core.cutoffs);
  assert.deepEqual(decoded(), ["core"].map(decodeMeasure));
  assert.deepEqual(data.snapshots[1].nodes.map(({ id }) => id), ["a", "b"]);
  assert.equal(data.snapshots[1].nodes, data.snapshots[1].nodes);
  assert.deepEqual(decoded(), ["core", "snapshot-1"].map(decodeMeasure));
  assert.equal(data.claims["1"].quote, "Müller buys “wafers”");
  assert.deepEqual(decoded(), ["core", "snapshot-1", "claims-0"].map(decodeMeasure));
  assert.deepEqual(data.owns?.snapshot(1).nodes.map(({ id }) => id), ["sub"]);
  assert.deepEqual(decoded(), ["core", "snapshot-1", "claims-0", "owns-snapshot-1"].map(decodeMeasure));
  assert.equal(data.claims["2"].quote, "A subsidiary");
  assert.equal(data.claims["9"], undefined);
  assert.deepEqual(decoded().slice(4), ["owns", "owns-claims-0"].map(decodeMeasure));
});

test("a page without ownership says so", () => assert.equal(readPacked(page(chunks)).owns, undefined));

test("the page's search finds a company by any name, and the first list describes one in both", () => {
  const company = (id: string, label: string, degree: number, ...aliases: string[]) => ({ id, label, kind: "counterparty" as const, degree, aliases });
  const index = companyIndex([company("name:a", "Avago", 3, "Hewlett Semi", "HEWLETT SEMI")], [company("name:a", "Other", 9), company("name:s", "Sub Ltd", 1)]);
  assert.deepEqual(index.map(({ id, label, degree, aliases }) => [id, label, degree, aliases.length]), [["name:a", "Avago", 3, 1], ["name:s", "Sub Ltd", 1, 0]]);
  assert.deepEqual(search(index, "hewlett", () => true).map((hit) => hit.entry.id), ["name:a"]);
});
