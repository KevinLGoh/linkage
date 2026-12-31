import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { Plugin } from "vite";

const PACKAGE = /^(.*\/node_modules\/((?:@[^/]+\/)?[^/]+))\//;

/** The name and folder of each npm package these files come from, in name order. */
export function packagesOf(files: Iterable<string>): [string, string][] {
  const found = new Map<string, string>();
  for (const file of files) {
    const match = PACKAGE.exec(file.replaceAll("\\", "/"));
    if (match) found.set(match[2], match[1]);
  }
  return [...found].sort(([a], [b]) => (a < b ? -1 : 1));
}

/** A package's own licence text. Throws when it ships none, so the page is never built without a notice it owes. */
export function licenceOf(name: string, folder: string): string {
  const file = existsSync(folder) && readdirSync(folder).find((entry) => /^(licen[cs]e|copying)(\.|$)/i.test(entry));
  if (!file) throw new Error(`${name} is bundled in the page but ships no licence file`);
  return readFileSync(join(folder, file), "utf8").trim();
}

/** Puts the licence of every bundled package in the page, as minifying strips the notices from the code. */
export function licences(): Plugin {
  return {
    name: "licences",
    apply: "build",
    transformIndexHtml: {
      order: "post",
      handler(_, { bundle }) {
        // A stylesheet renders no code, but its rules and fonts are in the page. Import a package's stylesheet from the code:
        // one imported by another stylesheet is not a module, so its licence would be missed.
        const files = Object.values(bundle ?? {}).flatMap((output) => output.type !== "chunk" ? []
          : Object.entries(output.modules).filter(([id, module]) => module.renderedLength > 0 || id.endsWith(".css")).map(([id]) => id));
        const notices = packagesOf(files).map(([name, folder]) => `${name}\n\n${licenceOf(name, folder)}`);
        return [{ tag: "script", attrs: { type: "text/plain", id: "licences" }, injectTo: "body",
          children: `\n${notices.join("\n\n----\n\n").replaceAll("</script", "<\\/script")}\n` }];
      },
    },
  };
}
