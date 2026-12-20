import assert from "node:assert/strict";
import test from "node:test";
import { companyIndex, search, setLegalForms } from "../src/search.ts";
import type { Company } from "../src/types.ts";

const company = (id: string, label: string, aliases: string[] = []): Company =>
  ({ id, label, kind: "counterparty", degree: 1, aliases });
const found = (query: string, ...companies: Company[]) => search(companyIndex(companies), query, () => true).map((hit) => hit.entry.id);

test("a legal form at a name's end is neither needed nor ranked by", () => {
  setLegalForms(["co ltd", "corp", "co", "inc"]);
  const hon = company("name:hon-hai", "Hon Hai Precision Industry Co., Ltd."), other = company("name:hon-steel", "Hon Steel Corp");
  assert.deepEqual(found("hon hai precision industry", other, hon), ["name:hon-hai"]);
  assert.deepEqual(found("Hon Steel Inc.", hon, other), ["name:hon-steel"]);
  assert.equal(companyIndex([hon])[0].name, "hon hai precision industry");
});

test("a form typed alone or inside a name is kept", () => {
  setLegalForms(["co", "corp"]);
  assert.deepEqual(found("co", company("name:cohu", "Cohu")), ["name:cohu"]);
  assert.equal(companyIndex([company("name:x", "Co Op Systems Corp")])[0].name, "co op systems");
});
