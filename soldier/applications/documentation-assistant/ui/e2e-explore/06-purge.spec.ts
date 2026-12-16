// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, note, shot, api, docs, waitIdle, shadowText, OUT } from "./helpers";
import { readdirSync } from "node:fs";

test("purge, empty-library behaviour, restore original corpus", async ({ page }) => {
  await page.goto("/#/library");
  await page.waitForTimeout(1500);
  const purge = page.getByRole("button", { name: "Delete all documents" });
  await purge.click();
  await shot(page, "purge-confirm");
  note("purge", `dialog text='${await page.locator("page-library [role=dialog] p").innerText()}'`);
  await page.getByRole("button", { name: "Cancel" }).click();
  note("purge", `after cancel docs=${(await docs(page)).length}`);
  await purge.click();
  await page.locator("page-library [role=dialog]").getByRole("button", { name: "Delete" }).click();
  await page.waitForTimeout(3000);
  await shot(page, "purge-done");
  note(
    "purge",
    `after purge docs=${(await docs(page)).length} purge disabled=${await purge.isDisabled()} empty='${await page.locator("page-library p.muted").allInnerTexts()}' status=${JSON.stringify((await api(page, "/api/v1/status")).body.library).slice(0, 200)}`,
  );

  await page.goto("/#/ask");
  await page.waitForTimeout(1500);
  note(
    "empty",
    `ask notices=${(await page.locator("page-ask p.notice").allInnerTexts()).join(" | ")} demo buttons=${await page.locator("page-ask .demo button").count()}`,
  );
  await shot(page, "ask-empty-library");
  const ta = page.locator("page-ask textarea");
  await ta.fill("How do I tie down a small aircraft outdoors?");
  const t0 = Date.now();
  await ta.press("Enter");
  await page
    .locator("page-ask .actions button", { hasText: "Stop" })
    .waitFor({ state: "detached", timeout: 300_000 })
    .catch(() => {});
  await page.waitForTimeout(500);
  note(
    "empty",
    `ask with empty library ${Date.now() - t0}ms => '${(await shadowText(page.locator("page-ask answer-view"))).slice(0, 300)}' err=${await page.locator("page-ask p.error").allInnerTexts()}`,
  );
  await shot(page, "ask-empty-library-answer");
  await page
    .locator("page-ask .notice button")
    .click()
    .catch(() => note("empty", "no Open Library button"));
  await page.waitForTimeout(500);
  note("empty", `Open Library -> ${await page.evaluate(() => location.hash)}`);

  // ask while a doc is indexing
  await page.goto("/#/library");
  const backup = `${OUT}/backup`;
  await page.locator('page-library input[type="file"]').setInputFiles(readdirSync(backup).map((f) => `${backup}/${f}`));
  await page
    .locator("page-library .badge", { hasText: /Uploading/ })
    .first()
    .waitFor({ state: "detached", timeout: 300_000 })
    .catch(() => {});
  await page.waitForTimeout(2000);
  await page.goto("/#/ask");
  await ta.fill("How do I start the engine of the M1 tank?");
  await ta.press("Enter");
  await page.waitForTimeout(4000);
  note(
    "indexing",
    `phase while indexing='${await page
      .locator("page-ask p.phase")
      .innerText({ timeout: 1000 })
      .catch(() => "")}'`,
  );
  await shot(page, "ask-while-indexing");
  await page
    .locator("page-ask .actions button", { hasText: "Stop" })
    .waitFor({ state: "detached", timeout: 900_000 })
    .catch(() => {});
  note(
    "indexing",
    `answer='${(await shadowText(page.locator("page-ask answer-view"))).slice(0, 300)}' err=${await page.locator("page-ask p.error").allInnerTexts()}`,
  );
  await shot(page, "ask-after-indexing");

  await page.goto("/#/demo");
  await page.locator("page-demo .corpora button", { hasText: "C-S" }).click();
  await page.waitForTimeout(3000);
  note("restore", `demo C-S: ${(await page.locator("page-demo ul").last().innerText()).replace(/\s+/g, " ")}`);
  const d = await waitIdle(page, 60 * 60_000);
  note("restore", "final docs", { docs: d.map((x: any) => `${x.name}|${x.status}|${x.pages}`) });
});
