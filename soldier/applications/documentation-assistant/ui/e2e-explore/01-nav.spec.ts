// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect, note, shot, api } from "./helpers";

const ROUTES = ["ask", "library", "settings", "prereq", "architecture", "demo"];

test("nav: rail buttons, deep links, refresh, history", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("header .badge")).toBeVisible();
  note(
    "nav",
    `initial hash='${await page.evaluate(() => location.hash)}' badge='${await page.locator("header .badge").innerText()}'`,
  );
  for (const r of ROUTES) {
    const link = page.locator(`nav a[href="#/${r}"]`);
    if (!(await link.count())) {
      note("nav", `missing nav link ${r}`);
      continue;
    }
    await link.click();
    await page.waitForTimeout(800);
    const cur = await page.locator('nav a[aria-current="page"]').getAttribute("href");
    const h1 = await page
      .locator("main h1")
      .first()
      .innerText({ timeout: 2000 })
      .catch(() => "(no h1)");
    note("nav", `clicked ${r}: current=${cur} h1=${h1}`);
    await shot(page, `nav-${r}`);
    await page.reload();
    await page.waitForTimeout(800);
    const after = await page.locator('nav a[aria-current="page"]').getAttribute("href");
    if (after !== `#/${r}`) note("nav", `refresh on ${r} lands on ${after}`);
  }
  await page.goBack();
  await page.waitForTimeout(300);
  note("nav", `after back: ${await page.evaluate(() => location.hash)}`);
  await page.goForward();
  await page.waitForTimeout(300);
  note("nav", `after forward: ${await page.evaluate(() => location.hash)}`);
  for (const bad of [
    "#/nonexistent",
    "#/",
    "#/ask?q=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E",
    "#/ask?q=" + "A".repeat(3000),
  ]) {
    await page.goto("/" + bad);
    await page.waitForTimeout(600);
    const q = await page
      .locator("page-ask textarea")
      .inputValue()
      .catch(() => null);
    note(
      "nav",
      `deep link ${bad.slice(0, 60)} -> hash=${(await page.evaluate(() => location.hash)).slice(0, 60)} textareaLen=${q?.length}`,
    );
  }
  await shot(page, "nav-deeplink-long-q");
});

test("nav: header language toggle", async ({ page }) => {
  await page.goto("/#/library");
  const btn = page.getByRole("button", { name: "Language" });
  const before = await btn.innerText();
  await btn.click();
  await page.waitForTimeout(500);
  note(
    "i18n",
    `toggle ${before} -> ${await btn.innerText()}; nav=${(await page.locator("nav").innerText()).replace(/\s+/g, " ")}; html lang=${await page.evaluate(() => document.documentElement.lang)}`,
  );
  await shot(page, "i18n-pl-library");
  await page.goto("/#/ask");
  await page.waitForTimeout(1500);
  note("i18n", `ask in PL: ${(await page.locator("page-ask").innerText()).slice(0, 400).replace(/\s+/g, " ")}`);
  await shot(page, "i18n-pl-ask");
  for (const r of ["settings", "prereq", "architecture", "demo"]) {
    await page.goto(`/#/${r}`);
    await page.waitForTimeout(1500);
    await shot(page, `i18n-pl-${r}`);
    const text = await page.locator("main").innerText();
    const englishy = text.match(/\b(the|and|Loading|Error|Ready|documents?)\b/g);
    if (englishy?.length) note("i18n", `PL page ${r} still has English words: ${[...new Set(englishy)].join(",")}`);
  }
  const settings = (await api(page, "/api/v1/settings")).body.settings.language;
  note("i18n", `server language after header toggle: ${settings}`);
  await page.getByRole("button", { name: "Language" }).click();
  await page.reload();
  note("i18n", `after reload lang btn=${await page.getByRole("button", { name: "Language" }).innerText()}`);
});

test("nav: keyboard only", async ({ page }) => {
  await page.goto("/#/ask");
  const seen: string[] = [];
  for (let i = 0; i < 25; i++) {
    await page.keyboard.press("Tab");
    seen.push(
      await page.evaluate(() => {
        let el: any = document.activeElement;
        while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
        return `${el?.tagName}:${(el?.innerText || el?.getAttribute?.("aria-label") || "").slice(0, 20)}`;
      }),
    );
  }
  note("a11y", `tab order: ${seen.join(" | ")}`);
});

for (const vp of [
  { w: 390, h: 844 },
  { w: 1920, h: 1080 },
  { w: 1024, h: 600 },
]) {
  test(`responsive ${vp.w}x${vp.h}`, async ({ page }) => {
    await page.setViewportSize({ width: vp.w, height: vp.h });
    for (const r of ROUTES) {
      await page.goto(`/#/${r}`);
      await page.waitForTimeout(1500);
      await shot(page, `vp${vp.w}-${r}`);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      if (overflow) note("layout", `${vp.w}x${vp.h} ${r}: horizontal page overflow`);
    }
    if (vp.w < 1100) {
      await page.goto("/#/ask");
      const t = page.getByRole("button", { name: "Metrics" });
      if (await t.isVisible()) {
        await t.click();
        await page.waitForTimeout(500);
        await shot(page, `vp${vp.w}-metrics-drawer`);
        await page.keyboard.press("Escape");
        await page.waitForTimeout(400);
        note("metrics", `${vp.w}: drawer after Esc open=${await page.locator("aside.open").count()}`);
      } else note("metrics", `${vp.w}: metrics toggle not visible`);
    }
  });
}
