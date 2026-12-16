// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect, note, shot, api, waitReady, waitIdle, shadowText } from "./helpers";
import type { Page } from "@playwright/test";

async function settingsPage(page: Page) {
  await page.goto("/#/settings");
  await page.locator("page-settings table.pipeline").waitFor();
}

const applyBtn = (p: Page) => p.locator("page-settings .footer button.primary");
const discardBtn = (p: Page) => p.locator("page-settings .footer button").nth(1);
const footer = (p: Page) => p.locator("page-settings .footer").innerText();

async function watchSwitch(page: Page, label: string, maxMs = 40 * 60_000) {
  const t0 = Date.now();
  const phases: string[] = [];
  let polled409 = false;
  for (;;) {
    const s = (await api(page, "/api/v1/status")).body;
    const ph = `${s?.chatqna}/${s?.switch?.phase}`;
    if (phases.at(-1) !== ph) {
      phases.push(ph);
      await shot(page, `switch-${label}-${s?.switch?.phase}`);
    }
    if (!polled409 && s?.switch?.phase && !["idle", "ready", "failed"].includes(s.switch.phase)) {
      const r = await page.request.post("/api/v1/ask", { data: { question: "What is a hot start?" } });
      note("switch", `${label}: ask during switch -> ${r.status()} ${(await r.text()).slice(0, 160)}`);
      polled409 = true;
    }
    if (Date.now() - t0 > 5000 && s?.chatqna === "ready" && ["idle", "ready", "failed"].includes(s?.switch?.phase))
      break;
    if (Date.now() - t0 > maxMs) {
      phases.push("TIMEOUT");
      break;
    }
    await page.waitForTimeout(2000);
  }
  const s = (await api(page, "/api/v1/status")).body;
  note(
    "switch",
    `${label}: ${Math.round((Date.now() - t0) / 1000)}s phases=${phases.join(" > ")} final=${JSON.stringify(s.switch)}`,
  );
  return s;
}

test.describe.serial("settings", () => {
  test("inspect controls and validation", async ({ page }) => {
    await settingsPage(page);
    await shot(page, "settings-initial");
    const selects = page.locator("page-settings table.pipeline select");
    for (let i = 0; i < (await selects.count()); i++) {
      const s = selects.nth(i);
      const opts = await s.locator("option").allInnerTexts();
      note("settings", `stage ${i}: disabled=${await s.isDisabled()} options=${opts.join(", ")}`);
      for (const o of opts) {
        if (await s.isDisabled()) break;
        await s.selectOption(o);
        await page.waitForTimeout(200);
        const row = page.locator("page-settings table.pipeline tbody tr").nth(i);
        note(
          "settings",
          `  select ${o}: devices=${(await row.locator(".devices").innerText()).replace(/\s+/g, " ")} footer='${(await footer(page)).replace(/\s+/g, " ")}'`,
        );
      }
      await shot(page, `settings-select-${i}`);
      await discardBtn(page)
        .click()
        .catch(() => {});
    }
    const devBtns = page.locator("page-settings .devices button");
    const states = await devBtns.evaluateAll((bs) =>
      bs.map(
        (b) =>
          `${b.textContent}:${(b as HTMLButtonElement).disabled ? "disabled" : "enabled"}:${b.getAttribute("aria-pressed")}`,
      ),
    );
    note("settings", `device buttons ${states.join(" ")}`);
    // numeric validation
    const numeric = page.locator("page-settings input[type=number]");
    const labels = await page.locator("page-settings label.field").allInnerTexts();
    note("settings", `fields: ${labels.map((l) => l.split("\n")[0]).join(" | ")}`);
    const cases: [number, string][] = [
      [0, "10"],
      [0, "5000"],
      [0, "abc"],
      [0, "-64"],
      [1, "1.5"],
      [1, "-0.2"],
      [2, "0"],
      [2, "-5"],
      [2, "100000"],
      [4, "0"],
      [5, "1"],
      [6, "0"],
      [6, "1000"],
    ];
    for (const [i, v] of cases) {
      await settingsPage(page);
      const inp = numeric.nth(i);
      const before = await inp.inputValue();
      await inp.fill(v).catch(async () => {
        await inp.focus();
        await page.keyboard.type(v);
      });
      await inp.blur();
      await page.waitForTimeout(200);
      const enabled = await applyBtn(page).isEnabled();
      let result = "apply disabled";
      if (enabled) {
        const resp = page
          .waitForResponse((r) => r.url().includes("/api/v1/settings") && r.request().method() === "PUT", {
            timeout: 10_000,
          })
          .catch(() => null);
        await applyBtn(page).click();
        const r = await resp;
        await page.waitForTimeout(800);
        result = `PUT ${r?.status()} ${(await r?.text().catch(() => ""))?.slice(0, 200)} footer='${(await footer(page)).replace(/\s+/g, " ").slice(0, 200)}'`;
      }
      note("settings-validate", `field#${i} ${labels[i]?.split("\n")[0]} ${before} -> '${v}': ${result}`);
      if (enabled) await shot(page, `settings-validate-${i}-${v}`);
      const st = (await api(page, "/api/v1/status")).body;
      if (st.switch.phase !== "idle" && st.switch.phase !== "ready") await watchSwitch(page, `accidental-${i}-${v}`);
    }
    const now = (await api(page, "/api/v1/settings")).body.settings;
    note(
      "settings",
      `settings after validation cases: ${JSON.stringify({ max_tokens: now.max_tokens, min_relevance: now.min_relevance, limits: now.limits })}`,
    );
  });

  test("non-restart change then restore", async ({ page }) => {
    await settingsPage(page);
    const mr = page.locator("page-settings input[type=number]").nth(1);
    await mr.fill("0.15");
    await mr.blur();
    note("settings", `footer before apply='${(await footer(page)).replace(/\s+/g, " ")}'`);
    await applyBtn(page).click();
    await page.waitForTimeout(1500);
    note(
      "settings",
      `after apply min_relevance: footer='${(await footer(page)).replace(/\s+/g, " ")}' status=${JSON.stringify((await api(page, "/api/v1/status")).body.switch)}`,
    );
    await shot(page, "settings-saved");
    await settingsPage(page);
    await mr.fill("0.1");
    await mr.blur();
    await applyBtn(page).click();
    await page.waitForTimeout(1500);
  });

  test("language switch pl (restart) + ask + nav during switch", async ({ page }) => {
    await settingsPage(page);
    await page.locator("page-settings label.field select").selectOption("pl");
    note("settings", `restart note='${(await footer(page)).replace(/\s+/g, " ")}'`);
    await applyBtn(page).click();
    await page.waitForTimeout(500);
    await applyBtn(page)
      .click({ force: true, timeout: 2000 })
      .catch(() => note("settings", "second Apply click blocked (ok)"));
    await shot(page, "switch-lang-started");
    await page.locator('nav a[href="#/ask"]').click();
    await page.waitForTimeout(1500);
    await shot(page, "switch-lang-ask-page");
    note(
      "switch",
      `ask page during switch: submit disabled=${await page
        .locator("page-ask button.primary")
        .isDisabled()
        .catch(() => "?")} notices=${(await page.locator("page-ask p.notice").allInnerTexts()).join(" | ")}`,
    );
    await watchSwitch(page, "lang-pl");
    await page.goto("/#/ask");
    await page.reload();
    await page.waitForTimeout(2000);
    await shot(page, "after-lang-pl-ask");
    note(
      "switch",
      `after PL: notices=${(await page.locator("page-ask p.notice").allInnerTexts()).join(" | ")} lang btn=${await page.getByRole("button", { name: "Language" }).innerText()}`,
    );
    for (const q of ["How do I tie down a small aircraft outdoors?", "Jak przywiązać mały samolot na zewnątrz?"]) {
      const ta = page.locator("page-ask textarea");
      await ta.fill(q);
      await ta.press("Enter");
      await page
        .locator("page-ask .actions button", { hasText: /^(Stop|Zatrzymaj)$/ })
        .waitFor({ state: "detached", timeout: 600_000 })
        .catch(() => {});
      await page.waitForTimeout(500);
      note(
        "ask-pl",
        `${q} => ${(await shadowText(page.locator("page-ask answer-view"))).slice(0, 500).replace(/\s+/g, " ")} err=${await page.locator("page-ask p.error").allInnerTexts()}`,
      );
      await shot(page, "ask-pl");
    }
    await settingsPage(page);
    await page.locator("page-settings label.field select").selectOption("en");
    await applyBtn(page).click();
    await watchSwitch(page, "lang-en");
  });

  test("model and device switch (LLM) then revert", async ({ page }) => {
    const orig = (await api(page, "/api/v1/settings")).body.settings;
    await settingsPage(page);
    const llm = page.locator("page-settings table.pipeline select").first();
    const opts = await llm.locator("option").allInnerTexts();
    const target = opts.find((o) => o !== orig.models.llm);
    if (!target || (await llm.isDisabled())) {
      note("settings", "no alternative LLM");
      return;
    }
    await llm.selectOption(target);
    await applyBtn(page).click();
    await page.waitForTimeout(1500);
    note("settings", `switch to ${target}: footer='${(await footer(page)).replace(/\s+/g, " ")}'`);
    const s = await watchSwitch(page, "llm");
    if (s.switch.phase === "ready") {
      await page.goto("/#/ask");
      const ta = page.locator("page-ask textarea");
      await ta.fill("What is a hot start on a turbine engine?");
      await ta.press("Enter");
      await page
        .locator("page-ask .actions button", { hasText: "Stop" })
        .waitFor({ state: "detached", timeout: 900_000 })
        .catch(() => {});
      note(
        "ask",
        `with ${target}: ${(await shadowText(page.locator("page-ask answer-view"))).slice(0, 400).replace(/\s+/g, " ")} err=${await page.locator("page-ask p.error").allInnerTexts()}`,
      );
      await shot(page, "ask-alt-llm");
    }
    await settingsPage(page);
    await shot(page, "settings-after-llm-switch");
    note(
      "settings",
      `history: ${(await page.locator("page-settings table:not(.pipeline)").allInnerTexts()).join(" | ").replace(/\s+/g, " ")}`,
    );
    const r = await api(page, "/api/v1/settings", {
      method: "PUT",
      data: { ...(await api(page, "/api/v1/settings")).body.settings, models: orig.models, devices: orig.devices },
    });
    note("settings", `revert PUT ${r.status}`);
    await watchSwitch(page, "llm-revert");
  });
});

test("prereq, architecture, demo", async ({ page }) => {
  await page.goto("/#/prereq");
  await page.locator("page-prereq li").first().waitFor({ timeout: 60_000 });
  await shot(page, "prereq");
  const t0 = Date.now();
  await page.getByRole("button", { name: /Re-run/ }).click();
  await page.getByRole("button", { name: /Re-run/ }).waitFor({ timeout: 120_000 });
  note("prereq", `rerun ${Date.now() - t0}ms summary='${await page.locator("page-prereq .summary").innerText()}'`);
  const items = await page.locator("page-prereq li").allInnerTexts();
  note("prereq", `checks: ${items.map((i) => i.replace(/\s+/g, " ").slice(0, 160)).join(" || ")}`);
  await page.locator("page-prereq").screenshot({ path: `${process.env.DA_OUT}/shots/prereq-full.png` });

  await page.goto("/#/architecture");
  await page.waitForTimeout(3000);
  note(
    "arch",
    `img=${await page.locator("page-architecture .diagram img").count()} err=${await page.locator("page-architecture .error").allInnerTexts()}`,
  );
  await page.locator("page-architecture").screenshot({ path: `${process.env.DA_OUT}/shots/arch-full.png` });

  await page.goto("/#/demo");
  await page.locator("page-demo h1").waitFor();
  await shot(page, "demo");
  const ask = page.getByRole("button", { name: "Ask this" }).first();
  const q = await page.locator("page-demo .q span").first().innerText();
  await ask.click();
  await page.waitForTimeout(1000);
  note(
    "demo",
    `Ask this -> hash=${await page.evaluate(() => location.hash)} textarea='${await page.locator("page-ask textarea").inputValue()}' expected='${q}'`,
  );
  await page.goto("/#/demo");
  await page.locator("page-demo .corpora button").first().waitFor();
  for (const name of ["C-S", "C-M"]) {
    const b = page.locator("page-demo .corpora button", { hasText: name });
    await b.click();
    await page.waitForTimeout(3000);
    note(
      "demo",
      `load ${name}: results=${(await page.locator("page-demo ul").last().innerText()).replace(/\s+/g, " ")} err=${await page.locator("page-demo .error").allInnerTexts()}`,
    );
    await shot(page, `demo-load-${name}`);
  }
  await page.locator("page-demo .corpora button", { hasText: "C-M" }).click();
  await page.waitForTimeout(2000);
  note("demo", `re-load C-M: ${(await page.locator("page-demo ul").last().innerText()).replace(/\s+/g, " ")}`);
  await page.goto("/#/library");
  await page.waitForTimeout(3000);
  await shot(page, "lib-demo-loading");
  const d = await waitIdle(page, 60 * 60_000);
  note("demo", "after C-M indexed", {
    docs: d.map((x: any) => `${x.name.slice(0, 40)}|${x.status}|${x.pages}|${x.index_seconds}s`),
  });
  await page.reload();
  await page.waitForTimeout(2000);
  await shot(page, "lib-after-demo-cm");
});
