import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";
import { licences } from "./licences.ts";

// One self-contained page: `page()` in linkgraph/store/view.py fills dist/index.html with each graph's data.
export default defineConfig({
  plugins: [react(), licences(), viteSingleFile()],
});
