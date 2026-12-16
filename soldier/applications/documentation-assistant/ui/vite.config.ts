// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { defineConfig, type Plugin } from "vite";

// pdf.js data loaded at runtime: image decoders (JBIG2/JPEG 2000 scans render white without them), fonts, CMaps.
const PDFJS_DIRS = ["wasm", "standard_fonts", "cmaps", "iccs"];
const pdfjsRoot = dirname(createRequire(import.meta.url).resolve("pdfjs-dist/package.json"));
const pdfjsFiles = () =>
  PDFJS_DIRS.flatMap((dir) =>
    readdirSync(join(pdfjsRoot, dir))
      .filter((name) => !name.startsWith("LICENSE") && !name.startsWith("quickjs"))
      .map((name) => `${dir}/${name}`),
  );

function pdfjsAssets(): Plugin {
  return {
    name: "pdfjs-assets",
    configureServer(server) {
      const files = new Set(pdfjsFiles());
      server.middlewares.use("/pdfjs/", (req, res, next) => {
        const file = decodeURIComponent((req.url ?? "").split("?")[0].slice(1));
        if (!files.has(file)) return next();
        if (file.endsWith(".wasm")) res.setHeader("Content-Type", "application/wasm");
        res.end(readFileSync(join(pdfjsRoot, file)));
      });
    },
    generateBundle() {
      for (const file of pdfjsFiles()) {
        this.emitFile({ type: "asset", fileName: `pdfjs/${file}`, source: readFileSync(join(pdfjsRoot, file)) });
      }
    },
  };
}

// Everything is bundled (pdf.js worker, fonts): the device runs offline and the CSP
// only allows 'self'. The dev server proxies /api to a running backend.
export default defineConfig({
  plugins: [pdfjsAssets()],
  build: {
    outDir: "dist",
    target: "es2022",
    sourcemap: false,
    chunkSizeWarningLimit: 4096,
  },
  server: {
    proxy: {
      "/api": { target: process.env.API_TARGET ?? "http://127.0.0.1:8090", changeOrigin: true },
    },
  },
  test: {
    environment: "happy-dom",
    include: ["test/**/*.test.ts"],
  },
});
