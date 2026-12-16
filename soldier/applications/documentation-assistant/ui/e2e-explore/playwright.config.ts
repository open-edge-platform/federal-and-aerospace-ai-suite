// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { defineConfig } from "@playwright/test";
import { readFileSync } from "node:fs";

for (const key of ["NO_PROXY", "no_proxy"])
  process.env[key] = [process.env[key], "127.0.0.1,localhost"].filter(Boolean).join(",");
const TS = readFileSync("/tmp/da_ts", "utf8").trim();
process.env.DA_OUT = new URL(`../../reports/${TS}/explore`, import.meta.url).pathname;

export default defineConfig({
  testDir: ".",
  outputDir: `${process.env.DA_OUT}/pw`,
  workers: 1,
  fullyParallel: false,
  timeout: 60 * 60 * 1000,
  reporter: [["list"]],
  use: {
    baseURL: process.env.DA_URL ?? "http://127.0.0.1:8090",
    viewport: { width: 1280, height: 720 },
    hasTouch: true,
    actionTimeout: 15_000,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});
