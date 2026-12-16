// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { test, expect, note, shot, api, docs, waitIdle, FILES } from "./helpers";
import type { Page } from "@playwright/test";
import { readdirSync, readFileSync } from "node:fs";

const E = `${FILES}/edge`;

async function uploadViaInput(page: Page, paths: string[]) {
  await page.locator('page-library input[type="file"]').setInputFiles(paths);
}

async function uploadRows(page: Page) {
  return page
    .locator("page-library tbody tr")
    .evaluateAll((rows) => rows.map((r) => (r as HTMLElement).innerText.replace(/\s+/g, " ").trim()));
}

async function waitUploadsSettled(page: Page, ms = 120_000) {
  await expect(page.locator("page-library .badge", { hasText: /Uploading/ })).toHaveCount(0, { timeout: ms });
}

test.describe.serial("library", () => {
  test("upload valid public PDFs one by one + multi-select", async ({ page }) => {
    await page.goto("/#/library");
    await page.waitForTimeout(1000);
    await shot(page, "lib-initial");
    note("library", `limits line: ${await page.locator("page-library p.small.muted").first().innerText()}`);
    const t0 = Date.now();
    await uploadViaInput(page, [`${FILES}/dummy.pdf`]);
    await page.waitForTimeout(300);
    await shot(page, "lib-uploading-dummy");
    await waitUploadsSettled(page);
    note(
      "library",
      `dummy upload took ${Date.now() - t0} ms; rows=${JSON.stringify(await uploadRows(page)).slice(0, 600)}`,
    );
    await uploadViaInput(
      page,
      ["tracemonkey.pdf", "1706.03762.pdf", "fw4.pdf", "160F-2019.pdf", "p17.pdf"].map((f) => `${FILES}/${f}`),
    );
    await page.waitForTimeout(500);
    await shot(page, "lib-uploading-multi");
    await waitUploadsSettled(page, 300_000);
    await shot(page, "lib-after-multi");
    const statuses: Record<string, string[]> = {};
    const t1 = Date.now();
    while (Date.now() - t1 < 20 * 60_000) {
      const d = await docs(page);
      for (const x of d) (statuses[x.name] ??= []).at(-1) !== x.status && statuses[x.name].push(x.status);
      if (!d.some((x) => ["queued", "indexing", "validating"].includes(x.status))) break;
      if ((Date.now() - t1) % 30000 < 3000) await shot(page, "lib-indexing-progress");
      await page.waitForTimeout(3000);
    }
    note("library", "status transitions", statuses);
    const d = await docs(page);
    note("library", "after index", {
      docs: d.map((x) => `${x.name}|${x.status}|${x.pages}p|${x.index_seconds}s|${x.error}`),
    });
    await shot(page, "lib-indexed");
  });

  test("edge files via input", async ({ page }) => {
    await page.goto("/#/library");
    await page.waitForTimeout(1000);
    const edge = [
      "dummy_duplicate_copy.pdf",
      "empty.pdf",
      "encrypted.pdf",
      "truncated.pdf",
      "garbage.pdf",
      "text_renamed.pdf",
      "fake.exe.pdf",
      "script.html",
      "image_only_no_text.pdf",
      "1250_pages.pdf",
      "instrukcja_ekspres_PL.pdf",
      "zażółć gęślą jaźń 日本語 (copy).pdf",
      "widget_x_mixed_orientation.pdf",
      "notes.txt",
      "pump_p9_sop.docx",
      readdirSync(E).find((f) => f.startsWith("very_long"))!,
      "<img src=x onerror=alert(1)>.pdf",
    ];
    for (const f of edge) {
      await uploadViaInput(page, [`${E}/${f}`]);
      await waitUploadsSettled(page);
      await page.waitForTimeout(700);
      const rej = await page
        .locator("page-library tbody tr", { hasText: "Not added" })
        .evaluateAll((r) => r.map((x) => (x as HTMLElement).innerText.replace(/\s+/g, " ")));
      note("upload-edge", `${f.slice(0, 50)} -> rejected rows now: ${rej.length}`, { last: rej.at(-1) });
    }
    await shot(page, "lib-edge-results");
    await page.locator("page-library").screenshot({ path: `${FILES}/../shots/lib-edge-full.png` });
    await waitIdle(page);
    await page.reload();
    await page.waitForTimeout(1500);
    const d = await docs(page);
    note("library", "after edge", {
      docs: d.map((x) => `${x.name.slice(0, 50)}|${x.kind}|${x.status}|${x.pages}p|${x.error}`),
    });
    await shot(page, "lib-after-edge-indexed");
    // dismiss rejected rows via ✕
    await page.goto("/#/library");
  });

  test("dismiss rejected rows, drag-and-drop, oversized, batch11", async ({ page }) => {
    await page.goto("/#/library");
    await uploadViaInput(page, [`${E}/empty.pdf`, `${E}/garbage.pdf`]);
    await waitUploadsSettled(page);
    const x = page.locator("page-library td.actions button", { hasText: "✕" });
    note("library", `rejected rows with ✕: ${await x.count()}`);
    while (await x.count()) await x.first().click();
    // drag & drop
    const bytes = readFileSync(`${E}/notes.txt`).toString("base64");
    const dt = await page.evaluateHandle((b64) => {
      const d = new DataTransfer();
      d.items.add(
        new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], "dropped-notes-copy.txt", {
          type: "text/plain",
        }),
      );
      return d;
    }, bytes);
    const drop = page.locator("page-library .drop");
    await drop.dispatchEvent("dragover", { dataTransfer: dt });
    await shot(page, "lib-dragover");
    note("library", `drop zone class during dragover: ${await drop.getAttribute("class")}`);
    await drop.dispatchEvent("drop", { dataTransfer: dt });
    await waitUploadsSettled(page);
    note("library", "drop result", {
      rows: (await uploadRows(page)).filter((r) => r.includes("dropped") || r.includes("Not added")),
    });
    // oversize
    const t0 = Date.now();
    await uploadViaInput(page, [`${E}/oversize_260MB.pdf`]);
    await page.waitForTimeout(1500);
    await shot(page, "lib-oversize-progress");
    await waitUploadsSettled(page, 300_000);
    note("library", `oversize finished in ${Date.now() - t0} ms`, {
      rows: (await uploadRows(page)).filter((r) => r.includes("oversize")),
    });
    await shot(page, "lib-oversize-result");
    // batch 11 via input (UI sends one request per file)
    const batch = readdirSync(`${E}/batch11`)
      .sort()
      .map((f) => `${E}/batch11/${f}`);
    await uploadViaInput(page, batch);
    await waitUploadsSettled(page, 300_000);
    const d = await docs(page);
    note("library", `after batch11: ${d.length} docs`, {
      rows: (await uploadRows(page)).filter((r) => r.includes("batch") || r.includes("Not added")),
    });
    await shot(page, "lib-batch11");
    note("library", `usage line: ${await page.locator("page-library .toolbar").innerText()}`);
  });

  test("api-level upload validation", async ({ page, baseURL }) => {
    const multi = readdirSync(`${E}/batch11`)
      .sort()
      .map((f) => ({ name: f, mimeType: "application/pdf", buffer: readFileSync(`${E}/batch11/${f}`) }));
    let r = await page.request.post("/api/v1/documents", {
      multipart: Object.fromEntries(multi.map((m, i) => [`files`, m])) as any,
    });
    note("api", `single multipart files=... status ${r.status()}`);
    const form = new FormData();
    for (const m of multi) form.append("files", new Blob([m.buffer], { type: "application/pdf" }), m.name);
    const resp = await fetch(`${baseURL}/api/v1/documents`, { method: "POST", body: form });
    note("api", `11 files one request -> ${resp.status}`, { body: (await resp.text()).slice(0, 500) });
    for (const [m, p] of [
      ["GET", "/api/v1/documents/doesnotexist/file"],
      ["DELETE", "/api/v1/documents/doesnotexist"],
      ["POST", "/api/v1/documents/doesnotexist/retry"],
      ["DELETE", "/api/v1/documents"],
      ["GET", "/api/v1/documents/..%2F..%2Fetc%2Fpasswd/file"],
      ["POST", "/api/v1/demo/load"],
      ["GET", "/api/v1/nope"],
    ]) {
      r = await page.request.fetch(p, { method: m });
      note("api", `${m} ${p} -> ${r.status()} ${(await r.text()).slice(0, 200)}`);
    }
    const d = await docs(page);
    const idx = d.find((x) => x.status === "indexed");
    if (idx) {
      r = await page.request.post(`/api/v1/documents/${idx.id}/retry`);
      note("api", `retry on indexed doc -> ${r.status()} ${(await r.text()).slice(0, 200)}`);
      const f = await page.request.get(`/api/v1/documents/${idx.id}/file`, { headers: { Range: "bytes=0-99" } });
      note("api", `range file -> ${f.status()} headers=${JSON.stringify(f.headers()).slice(0, 600)}`);
    }
    for (const q of ["", "   ", "x".repeat(2001)]) {
      r = await page.request.post("/api/v1/ask", { data: { question: q } });
      note("api", `ask len=${q.length} -> ${r.status()} ${(await r.text()).slice(0, 200)}`);
    }
    r = await page.request.post("/api/v1/ask", { data: "not json", headers: { "content-type": "application/json" } });
    note("api", `ask invalid json -> ${r.status()} ${(await r.text()).slice(0, 200)}`);
  });

  test("delete: cancel, backdrop, confirm, delete during indexing, retry failed", async ({ page }) => {
    await page.goto("/#/library");
    await page.waitForTimeout(1500);
    const row = page.locator("page-library tbody tr", { hasText: "batch_00" });
    await row.getByRole("button", { name: "Delete" }).click();
    await shot(page, "lib-delete-confirm");
    await page.getByRole("button", { name: "Cancel" }).click();
    note("delete", `after cancel row count=${await row.count()}`);
    await row.getByRole("button", { name: "Delete" }).click();
    await page.locator("page-library .backdrop").click({ position: { x: 5, y: 5 } });
    note("delete", `after backdrop click dialog=${await page.locator("page-library [role=dialog]").count()}`);
    await row.getByRole("button", { name: "Delete" }).click();
    await page.keyboard.press("Escape");
    note("delete", `after Esc dialog=${await page.locator("page-library [role=dialog]").count()}`);
    if (await page.locator("page-library [role=dialog]").count())
      await page.getByRole("button", { name: "Cancel" }).click();
    await row.getByRole("button", { name: "Delete" }).click();
    await page.locator("page-library [role=dialog]").getByRole("button", { name: "Delete" }).click();
    await page.waitForTimeout(1500);
    note("delete", `after confirm row count=${await row.count()}`);
    // delete remaining batch docs quickly (double click test on one)
    for (let i = 1; i < 11; i++) {
      const r = page.locator("page-library tbody tr", { hasText: `batch_${String(i).padStart(2, "0")}` });
      if (!(await r.count())) continue;
      await r.getByRole("button", { name: "Delete" }).click();
      const c = page.locator("page-library [role=dialog]").getByRole("button", { name: "Delete" });
      if (i === 1) await c.dblclick();
      else await c.click();
      await page.waitForTimeout(300);
    }
    await page.waitForTimeout(2000);
    note(
      "delete",
      `batch rows left=${await page.locator("page-library tbody tr", { hasText: "batch_" }).count()}; error=${await page.locator("page-library [role=alert]").allInnerTexts()}`,
    );
    // delete while indexing: re-upload tracemonkey-like doc (widget) under new name
    const buf = readFileSync(`${FILES}/p17.pdf`);
    await page.locator('page-library input[type="file"]').setInputFiles({
      name: "p17-copy-for-delete.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.concat([buf, Buffer.from("\n%extra\n")]),
    });
    await waitUploadsSettled(page);
    await page.waitForTimeout(1500);
    const r2 = page.locator("page-library tbody tr", { hasText: "p17-copy-for-delete" });
    note(
      "delete",
      `status before delete: ${await r2
        .locator(".status")
        .innerText()
        .catch(() => "?")}`,
    );
    await shot(page, "lib-delete-while-indexing-before");
    await r2.getByRole("button", { name: "Delete" }).click();
    await page.locator("page-library [role=dialog]").getByRole("button", { name: "Delete" }).click();
    await page.waitForTimeout(3000);
    await shot(page, "lib-delete-while-indexing-after");
    note(
      "delete",
      `after delete-while-indexing rows=${await r2.count()} lib=${JSON.stringify((await api(page, "/api/v1/status")).body.library).slice(0, 300)}`,
    );
    const failed = (await docs(page)).filter((x) => x.status === "failed");
    for (const f of failed) {
      const rr = page.locator("page-library tbody tr", { hasText: f.name.slice(0, 20) });
      if (await rr.getByRole("button", { name: "Retry" }).count()) {
        await rr.getByRole("button", { name: "Retry" }).click();
        await page.waitForTimeout(3000);
        note("retry", `${f.name}: after retry ${await rr.locator(".status").innerText()}`);
      }
    }
    await waitIdle(page);
  });

  test("two tabs sync via SSE", async ({ page, context }) => {
    await page.goto("/#/library");
    const other = await context.newPage();
    await other.goto("/#/library");
    await page.waitForTimeout(1000);
    await page.locator('page-library input[type="file"]').setInputFiles({
      name: "sync-test.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Sync test doc: valve Z-42 must be closed.\n"),
    });
    await other.waitForTimeout(4000);
    note(
      "sync",
      `other tab sees upload: ${await other.locator("page-library tbody tr", { hasText: "sync-test" }).count()}`,
    );
    const row = page.locator("page-library tbody tr", { hasText: "sync-test" });
    await row.getByRole("button", { name: "Delete" }).click();
    await page.locator("page-library [role=dialog]").getByRole("button", { name: "Delete" }).click();
    await other.waitForTimeout(3000);
    note(
      "sync",
      `other tab after delete rows: ${await other.locator("page-library tbody tr", { hasText: "sync-test" }).count()}`,
    );
    await other.goto("/#/ask");
    await other.waitForTimeout(500);
  });
});
