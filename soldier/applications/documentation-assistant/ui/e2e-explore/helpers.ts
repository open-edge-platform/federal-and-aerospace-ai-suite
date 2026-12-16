// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test as base, expect, type Page } from "@playwright/test";
import { appendFileSync, mkdirSync } from "node:fs";

export const OUT = process.env.DA_OUT!;
export const FILES = `${OUT}/files`;
mkdirSync(`${OUT}/shots`, { recursive: true });

export function log(file: string, obj: Record<string, unknown>) {
  appendFileSync(`${OUT}/${file}`, JSON.stringify({ t: new Date().toISOString(), ...obj }) + "\n");
}

export const note = (area: string, msg: string, extra: Record<string, unknown> = {}) => {
  log("observations.jsonl", { area, msg, ...extra });
  console.log(`[${area}] ${msg}`, Object.keys(extra).length ? JSON.stringify(extra).slice(0, 400) : "");
};

let n = 0;
export async function shot(page: Page, name: string) {
  const file = `${OUT}/shots/${String(++n).padStart(3, "0")}-${name.replace(/[^\w-]+/g, "_")}.png`;
  await page.screenshot({ path: file, fullPage: false });
  return file;
}

export const test = base.extend<{ page: Page }>({
  page: async ({ page }, use, info) => {
    const ctx = info.title;
    page.on("console", (m) => {
      if (m.type() === "error" || m.type() === "warning")
        log("events.jsonl", { ctx, kind: `console.${m.type()}`, text: m.text().slice(0, 500) });
    });
    page.on("pageerror", (e) => log("events.jsonl", { ctx, kind: "pageerror", text: String(e).slice(0, 500) }));
    page.on("requestfailed", (r) =>
      log("events.jsonl", { ctx, kind: "requestfailed", url: r.url(), err: r.failure()?.errorText }),
    );
    page.on("response", (r) => {
      if (r.status() >= 400)
        log("events.jsonl", { ctx, kind: "http", status: r.status(), url: r.url(), method: r.request().method() });
    });
    page.on("dialog", (d) => {
      log("events.jsonl", { ctx, kind: "dialog", text: d.message() });
      void d.dismiss();
    });
    await use(page);
  },
});
export { expect };

export async function api(page: Page, path: string, init?: { method?: string; data?: unknown }) {
  const r = await page.request.fetch(path, { method: init?.method ?? "GET", data: init?.data as any });
  let body: any = null;
  try {
    body = await r.json();
  } catch {
    body = await r.text().catch(() => null);
  }
  return { status: r.status(), body };
}

/** innerText of a custom element's shadow root (host innerText skips shadow content). */
export async function shadowText(loc: import("@playwright/test").Locator): Promise<string> {
  if (!(await loc.count())) return "";
  return loc
    .first()
    .evaluate((e) => {
      const root = e.shadowRoot;
      if (!root) return (e as HTMLElement).innerText;
      return [...root.children]
        .map((c) => (c instanceof HTMLElement ? c.innerText : ""))
        .filter(Boolean)
        .join("\n");
    })
    .catch(() => "");
}

export async function docs(page: Page): Promise<any[]> {
  return (await api(page, "/api/v1/documents")).body.documents;
}

/** Waits until nothing is queued/indexing. */
export async function waitIdle(page: Page, maxMs = 30 * 60_000) {
  const t0 = Date.now();
  for (;;) {
    const d = await docs(page);
    const busy = d.filter((x) => ["queued", "indexing", "validating"].includes(x.status));
    if (!busy.length) return d;
    if (Date.now() - t0 > maxMs) throw new Error(`still busy: ${busy.map((b) => b.name).join(", ")}`);
    await page.waitForTimeout(3000);
  }
}

export async function waitReady(page: Page, maxMs = 30 * 60_000) {
  const t0 = Date.now();
  for (;;) {
    const s = (await api(page, "/api/v1/status")).body;
    if (s?.chatqna === "ready" && ["idle", "ready", "failed"].includes(s.switch?.phase)) return s;
    if (Date.now() - t0 > maxMs) throw new Error(`not ready: ${JSON.stringify(s)}`);
    await page.waitForTimeout(5000);
  }
}
