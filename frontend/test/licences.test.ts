import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { licenceOf, packagesOf } from "../licences.ts";

test("bundled files give each npm package once, scoped names whole and own source left out", () => {
  assert.deepEqual(packagesOf(["/app/node_modules/react/index.js", "/app/node_modules/react/cjs/react.js", "/app/src/main.tsx",
    "/app/node_modules/@scope/font/index.css", "/app/node_modules/a/node_modules/b/x.js"]),
  [["@scope/font", "/app/node_modules/@scope/font"], ["b", "/app/node_modules/a/node_modules/b"], ["react", "/app/node_modules/react"]]);
});

test("a package's licence is read, and one without a licence stops the build", () => {
  const folder = mkdtempSync(join(tmpdir(), "licence-"));
  assert.throws(() => licenceOf("acme", folder), /acme .* no licence file/);
  writeFileSync(join(folder, "LICENSE.md"), "Copyright Acme\n");
  assert.equal(licenceOf("acme", folder), "Copyright Acme");
});
