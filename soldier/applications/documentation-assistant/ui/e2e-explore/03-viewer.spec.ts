// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, note, shot, docs } from "./helpers";
import type { Page } from "@playwright/test";

async function openFromLibrary(page: Page, name: string) {
  await page.goto("/#/library");
  const row = page.locator("page-library tbody tr", { hasText: name }).first();
  await row.getByRole("button", { name: "View" }).click();
  const v = page.locator("pdf-viewer");
  const t0 = Date.now();
  await v
    .locator("canvas")
    .first()
    .waitFor({ timeout: 60_000 })
    .catch(() => {});
  return { v, ms: Date.now() - t0 };
}

async function blankCanvas(page: Page) {
  return page
    .locator("pdf-viewer canvas")
    .first()
    .evaluate((c: HTMLCanvasElement) => {
      const ctx = c.getContext("2d")!;
      const d = ctx.getImageData(0, 0, c.width, c.height).data;
      let dark = 0;
      for (let i = 0; i < d.length; i += 4 * 97) if (d[i] < 200) dark++;
      return dark === 0;
    })
    .catch(() => null);
}

test("viewer controls on multiple PDFs", async ({ page }) => {
  const names = (await docs(page)).filter((d) => d.kind === "pdf").map((d) => d.name);
  note("viewer", `pdfs: ${names.join(", ")}`);
  for (const name of names) {
    const { v, ms } = await openFromLibrary(page, name.slice(0, 30));
    const pos = await v.locator(".pos").innerText();
    note(
      "viewer",
      `${name.slice(0, 40)}: first canvas ${ms}ms pos='${pos}' failed=${await v.locator(".status.error").count()} blank=${await blankCanvas(page)}`,
    );
    await shot(page, `viewer-${name.slice(0, 20)}`);
    await v.getByRole("button", { name: "Close" }).click();
  }
  // deep dive on the largest doc
  const { v } = await openFromLibrary(page, "FAA-H-8083-30B");
  const prev = v.getByRole("button", { name: "Previous page" });
  const next = v.getByRole("button", { name: "Next page" });
  note("viewer", `start: prev disabled=${await prev.isDisabled()} pos=${await v.locator(".pos").innerText()}`);
  for (let i = 0; i < 5; i++) await next.click();
  await page.waitForTimeout(1500);
  note("viewer", `after 5x next: pos=${await v.locator(".pos").innerText()}`);
  await shot(page, "viewer-next5");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await page.waitForTimeout(800);
  note(
    "viewer",
    `after 2x ArrowRight (focus ${await page.evaluate(() => document.activeElement?.tagName)}): pos=${await v.locator(".pos").innerText()}`,
  );
  const zin = v.getByRole("button", { name: "Zoom in" });
  const zout = v.getByRole("button", { name: "Zoom out" });
  for (let i = 0; i < 12; i++) await zin.click();
  await page.waitForTimeout(3000);
  note(
    "viewer",
    `zoom max: zoom-in disabled=${await zin.isDisabled()} pos=${await v.locator(".pos").innerText()} pageWidth=${await v
      .locator(".page")
      .first()
      .evaluate((e) => (e as HTMLElement).style.width)}`,
  );
  await shot(page, "viewer-zoom-max");
  for (let i = 0; i < 20; i++) await zout.click();
  await page.waitForTimeout(3000);
  note("viewer", `zoom min: zoom-out disabled=${await zout.isDisabled()} pos=${await v.locator(".pos").innerText()}`);
  await shot(page, "viewer-zoom-min");
  for (let i = 0; i < 2; i++) await zin.click();
  // fast scroll to the end
  const body = v.locator(".body");
  await body.evaluate((b) => (b.scrollTop = b.scrollHeight));
  await page.waitForTimeout(4000);
  note(
    "viewer",
    `scrolled to end: pos=${await v.locator(".pos").innerText()} next disabled=${await next.isDisabled()} blank=${await blankCanvas(page)}`,
  );
  await shot(page, "viewer-end");
  await body.evaluate((b) => (b.scrollTop = b.scrollHeight / 2));
  await page.waitForTimeout(4000);
  note(
    "viewer",
    `scrolled to middle: pos=${await v.locator(".pos").innerText()} canvases=${await v.locator("canvas").count()}`,
  );
  await shot(page, "viewer-middle");
  // wheel scrolling
  for (let i = 0; i < 30; i++) await page.mouse.wheel(0, 800);
  await page.waitForTimeout(2500);
  await shot(page, "viewer-wheel");
  note(
    "viewer",
    `after wheel: pos=${await v.locator(".pos").innerText()} canvases=${await v.locator("canvas").count()}`,
  );
  // close via backdrop
  await page.mouse.click(5, 5);
  await page.waitForTimeout(500);
  note("viewer", `backdrop click closes=${!(await v.count())}`);
  if (await v.count()) {
    await page
      .locator("body")
      .click({ position: { x: 600, y: 360 } })
      .catch(() => {});
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);
    note("viewer", `Esc (after clicking inside page) closes=${!(await v.count())}`);
  }
  if (await v.count()) await v.getByRole("button", { name: "Close" }).click();
  // Esc right after open (focus on Close)
  await openFromLibrary(page, "tracemonkey");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(500);
  note("viewer", `Esc immediately after open closes=${!(await page.locator("pdf-viewer").count())}`);
  if (await page.locator("pdf-viewer").count())
    await page.locator("pdf-viewer").getByRole("button", { name: "Close" }).click();
  // mixed orientation doc
  const w = await openFromLibrary(page, "widget_x");
  for (let i = 0; i < 3; i++) await w.v.getByRole("button", { name: "Next page" }).click();
  await page.waitForTimeout(1500);
  await shot(page, "viewer-landscape-page");
  await w.v.getByRole("button", { name: "Close" }).click();
  // phone viewport
  await page.setViewportSize({ width: 390, height: 844 });
  const p = await openFromLibrary(page, "1706.03762");
  await page.waitForTimeout(1500);
  await shot(page, "viewer-phone");
  note("viewer", `phone: pos=${await p.v.locator(".pos").innerText()}`);
  await p.v.getByRole("button", { name: "Close" }).click();
  // resize while open
  await page.setViewportSize({ width: 1280, height: 720 });
  const r = await openFromLibrary(page, "p17");
  await page.setViewportSize({ width: 800, height: 600 });
  await page.waitForTimeout(2000);
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.waitForTimeout(2000);
  await shot(page, "viewer-resized");
  note("viewer", `after resize pos=${await r.v.locator(".pos").innerText()} blank=${await blankCanvas(page)}`);
  // open viewer, delete doc in another tab while open
  const other = await page.context().newPage();
  await other.goto("/#/library");
  await other.waitForTimeout(1500);
  // just check viewer for a doc that fails: open non-existent via direct url
  const resp = await page.request.get("/api/v1/documents/000000000000/file");
  note("viewer", `missing doc file -> ${resp.status()}`);
  await other.close();
});
