// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { defineConfig, devices } from "@playwright/test";

const PORT = 5199;

// The webServer readiness probe honours HTTP(S)_PROXY; keep it off the corporate proxy.
for (const key of ["NO_PROXY", "no_proxy"])
  process.env[key] = [process.env[key], "127.0.0.1"].filter(Boolean).join(",");

// Layout checks at the supported screens: handheld (primary), full HD, and phones.
export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  fullyParallel: true,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${PORT}`, colorScheme: "light" },
  webServer: {
    command: `npx vite --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: !process.env.CI,
  },
  projects: [
    { name: "handheld-1280x720", use: { viewport: { width: 1280, height: 720 }, hasTouch: true } },
    { name: "fullhd-1920x1080", use: { viewport: { width: 1920, height: 1080 } } },
    { name: "phone-390x844", use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } } },
    { name: "phone-375x667", use: { ...devices["Pixel 7"], viewport: { width: 375, height: 667 } } },
  ],
});
