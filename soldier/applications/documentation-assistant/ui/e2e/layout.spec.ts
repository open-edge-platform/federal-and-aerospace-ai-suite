// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { mockApi, PDF_PAGES } from "./fixtures";

const ROUTES = ["ask", "library", "settings", "benchmark", "prereq", "architecture", "demo"] as const;
const READY: Record<(typeof ROUTES)[number], string> = {
  ask: "page-ask .demo button",
  library: "table.docs tbody tr:nth-child(4)",
  settings: "page-settings .footer",
  benchmark: "page-benchmark section.stage bench-chart li",
  prereq: "page-prereq li",
  architecture: "page-architecture .diagram img",
  demo: "page-demo .q",
};

/**
 * Walks the whole page including shadow roots and reports layout defects inside `scope`
 * ("host-selector" or "host-selector|selector-in-its-shadow-root"; default: whole page): horizontal overflow or clipping, touch targets under 44 px
 * (36 px for citation chips), controls covered by other elements, and overlapping shell regions.
 */
async function audit(page: Page, scope?: string): Promise<string[]> {
  return page.evaluate((scope) => {
    const W = innerWidth;
    const H = innerHeight;
    const issues = new Set<string>();
    const parentOf = (el: Element): Element | null =>
      el.parentElement ?? (el.parentNode as ShadowRoot | null)?.host ?? null;
    const all: Element[] = [];
    const walk = (root: Document | ShadowRoot) => {
      for (const el of Array.from(root.querySelectorAll("*"))) {
        all.push(el);
        if (el.shadowRoot) walk(el.shadowRoot);
      }
    };
    walk(document);
    const [hostSel, innerSel] = scope?.split("|") ?? [];
    const host = hostSel ? all.find((e) => e.matches(hostSel)) : null;
    const scopeEl = host && innerSel ? (host.shadowRoot?.querySelector(innerSel) ?? null) : host;
    if (scope && !scopeEl) return [`scope ${scope} not found`];
    const inScope = (el: Element) => {
      if (!scopeEl) return true;
      for (let p: Element | null = el; p; p = parentOf(p)) if (p === scopeEl) return true;
      return false;
    };
    const label = (el: Element) => {
      const cls =
        typeof el.className === "string" && el.className.trim() ? `.${el.className.trim().split(/\s+/).join(".")}` : "";
      return `${el.tagName.toLowerCase()}${cls} "${(el.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 40)}"`;
    };
    const visible = (el: Element) => {
      const cs = getComputedStyle(el);
      if (cs.visibility !== "visible" || cs.display === "none" || cs.display === "contents") return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };
    const SCROLL_OK = ".table-scroll, .diagram, pdf-viewer .body";
    const isScroll = (v: string) => v === "auto" || v === "scroll";

    // Clip rectangle from the viewport and every ancestor that clips; flags unintended horizontal overflow.
    const clipFor = (el: Element) => {
      let [l, t, r, b] = [0, 0, W, H];
      let hScroll = false;
      if (getComputedStyle(el).position === "fixed") return { l, t, r, b, hScroll };
      for (let p = parentOf(el); p && p !== document.documentElement; p = parentOf(p)) {
        const cs = getComputedStyle(p);
        if (cs.position === "fixed") {
          // fixed ancestors escape outer clipping
          const pr = p.getBoundingClientRect();
          if (cs.overflowX !== "visible") {
            l = Math.max(l, pr.left);
            r = Math.min(r, pr.right);
          }
          if (cs.overflowY !== "visible") {
            t = Math.max(t, pr.top);
            b = Math.min(b, pr.bottom);
          }
          if (isScroll(cs.overflowX) && p.matches(SCROLL_OK)) hScroll = true;
          break;
        }
        const pr = p.getBoundingClientRect();
        if (cs.overflowX !== "visible") {
          if (isScroll(cs.overflowX) && p.matches(SCROLL_OK)) hScroll = true;
          l = Math.max(l, pr.left);
          r = Math.min(r, pr.right);
        }
        if (cs.overflowY !== "visible") {
          t = Math.max(t, pr.top);
          b = Math.min(b, pr.bottom);
        }
      }
      return { l, t, r, b, hScroll };
    };

    const deepHit = (x: number, y: number): Element | null => {
      let el = document.elementFromPoint(x, y);
      while (el?.shadowRoot) {
        const inner = el.shadowRoot.elementFromPoint(x, y);
        if (!inner || inner === el) break;
        el = inner;
      }
      return el;
    };
    const contains = (outer: Element, inner: Element | null) => {
      for (let p = inner; p; p = parentOf(p)) if (p === outer) return true;
      return false;
    };

    const INTERACTIVE = "button, a[href], select, textarea, input:not([type=hidden]):not([type=file]), label.btn";
    for (const el of all) {
      if (!inScope(el) || ["HTML", "BODY", "HEAD", "STYLE", "SCRIPT", "OPTION"].includes(el.tagName) || !visible(el))
        continue;
      const r = el.getBoundingClientRect();
      const clip = clipFor(el);
      if (!clip.hScroll && (r.right > clip.r + 1 || r.left < clip.l - 1) && clip.b > clip.t) {
        // only report elements that are vertically in view of their clip box
        if (r.bottom > clip.t && r.top < clip.b)
          issues.add(
            `clipped horizontally: ${label(el)} [${Math.round(r.left)}..${Math.round(r.right)}] vs [${Math.round(clip.l)}..${Math.round(clip.r)}]`,
          );
      }
      const cs = getComputedStyle(el);
      if (isScroll(cs.overflowX) && el.scrollWidth > el.clientWidth + 1 && !el.matches(SCROLL_OK)) {
        issues.add(`unexpected horizontal scroll: ${label(el)} (${el.scrollWidth} > ${el.clientWidth})`);
      }
      if (!el.matches(INTERACTIVE)) continue;
      const min = el.matches(".chip.short") ? 28 : el.matches(".chip") ? 36 : 44;
      if (r.height < min - 0.5 || r.width < min - 0.5)
        issues.add(`small target ${Math.round(r.width)}x${Math.round(r.height)}: ${label(el)}`);
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      if (cx > clip.l && cx < clip.r && cy > clip.t && cy < clip.b) {
        const hit = deepHit(cx, cy);
        // content scrolling under a sticky bar is expected; it can be scrolled into view
        let underSticky = false;
        for (let p = hit; p && !underSticky; p = parentOf(p))
          underSticky = getComputedStyle(p).position === "sticky" && !contains(p, el);
        if (!contains(el, hit) && !underSticky) issues.add(`covered: ${label(el)} by ${hit ? label(hit) : "nothing"}`);
      }
    }

    if (!scopeEl) {
      const shell = document.querySelector("doc-app")!.shadowRoot!;
      const parts = ["header", "nav", "main"].map((s) => [s, shell.querySelector(s)!.getBoundingClientRect()] as const);
      for (let i = 0; i < parts.length; i++) {
        for (let j = i + 1; j < parts.length; j++) {
          const [a, ra] = parts[i];
          const [b, rb] = parts[j];
          const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
          const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
          if (w > 1 && h > 1) issues.add(`shell overlap: ${a} / ${b}`);
        }
        const [n, r] = parts[i];
        if (r.left < -1 || r.right > W + 1 || r.top < -1 || r.bottom > H + 1)
          issues.add(`shell outside viewport: ${n}`);
      }
      for (const a of Array.from(shell.querySelectorAll("nav a"))) {
        const r = a.getBoundingClientRect();
        if (r.bottom > H + 1 || r.right > W + 1) issues.add(`nav item off screen: ${label(a)}`);
      }
    }
    return [...issues];
  }, scope);
}

async function shot(page: Page, info: TestInfo, name: string) {
  await page.screenshot({ path: info.outputPath(`${name}.png`) });
}

async function openAsk(page: Page) {
  await page.goto("/#/ask");
  await page.locator(READY.ask).first().waitFor();
  await page.locator("page-ask textarea").fill("How do I tie down a small aircraft outdoors?");
  await page.locator("page-ask .actions button.primary").click();
  await page.locator("answer-view li").first().waitFor();
}

for (const locale of ["en", "pl"] as const) {
  for (const route of ROUTES) {
    test(`${route} (${locale})`, async ({ page }, info) => {
      await mockApi(page, { locale });
      await page.goto(`/#/${route}`);
      await page.locator(READY[route]).first().waitFor();
      await page.evaluate(() => document.fonts.ready);
      await shot(page, info, `${route}-${locale}`);
      expect(await audit(page)).toEqual([]);
    });
  }

  test(`disconnected banner (${locale})`, async ({ page }, info) => {
    await mockApi(page, { locale, connected: false });
    await page.goto("/#/ask");
    await page.locator("doc-app .banner").waitFor();
    await shot(page, info, `disconnected-${locale}`);
    expect(await audit(page)).toEqual([]);
  });
}

test("ask with answer", async ({ page }, info) => {
  await mockApi(page);
  await openAsk(page);
  await shot(page, info, "ask-answer");
  expect(await audit(page)).toEqual([]);
});

test("pdf viewer", async ({ page }, info) => {
  await mockApi(page);
  await openAsk(page);
  await page.locator("answer-view .chip").first().click();
  await page.locator("pdf-viewer .page canvas").first().waitFor();
  await shot(page, info, "pdf-viewer");
  expect(await audit(page, "pdf-viewer")).toEqual([]);
});

test("pdf viewer keeps page aspect ratio and renders lazily", async ({ page }) => {
  await mockApi(page);
  await openAsk(page);
  await page.locator("answer-view .chip").first().click();
  const viewer = page.locator("pdf-viewer");
  await expect(viewer.locator(".pos")).toHaveText(/12\D+20/);
  for (const n of [12, 13]) {
    if (n === 13) await viewer.getByRole("button", { name: "Next page" }).click();
    const canvas = viewer.locator(`.page[data-page="${n}"] canvas`);
    await canvas.waitFor();
    const box = (await canvas.boundingBox())!;
    const [w, h] = PDF_PAGES[n - 1];
    expect(Math.abs(box.width / box.height - w / h)).toBeLessThan(0.02);
  }
  expect(await viewer.locator(".page[data-page='1'] canvas").count()).toBe(0);
  expect(await viewer.locator(".page canvas").count()).toBeLessThan(PDF_PAGES.length);

  await viewer.getByRole("button", { name: "Zoom in" }).click();
  await viewer.getByRole("button", { name: "Zoom in" }).click();
  await expect(viewer.locator(".pos")).toHaveText(/13\D+20/);
  const zoomed = viewer.locator('.page[data-page="13"] canvas');
  await expect
    .poll(async () => (await zoomed.boundingBox())!.width)
    .toBeGreaterThan(1.4 * (await viewer.locator(".body").evaluate((b) => b.clientWidth - 24)));
  const box = (await zoomed.boundingBox())!;
  expect(Math.abs(box.width / box.height - 792 / 612)).toBeLessThan(0.02);
});

test("snippet dialog", async ({ page }, info) => {
  await mockApi(page);
  await openAsk(page);
  await page.locator("answer-view .chip", { hasText: "Line maintenance" }).first().click();
  await page.locator("page-ask .dialog").waitFor();
  await shot(page, info, "snippet-dialog");
  expect(await audit(page, "page-ask|.dialog")).toEqual([]);
});

for (const [locale, sparseMetrics] of [
  ["en", false],
  ["pl", false],
  ["en", true],
  ["pl", true],
] as const) {
  test(`metrics panel or drawer (${locale}${sparseMetrics ? ", n/a values" : ""})`, async ({ page }, info) => {
    await mockApi(page, { locale, sparseMetrics });
    await page.goto("/#/ask");
    await page.locator("metrics-panel section").first().waitFor({ state: "attached" });
    const toggle = page.locator("page-ask .metrics-toggle");
    if (await toggle.isVisible()) {
      await toggle.click();
      await page.locator("page-ask aside.open").waitFor();
      await page.waitForTimeout(300); // slide-in transition
    }
    await shot(page, info, `metrics-${locale}${sparseMetrics ? "-na" : ""}`);
    expect(await audit(page, "page-ask|aside")).toEqual([]);
    // Labels may wrap between words, never inside one ("Frequenc/y", one letter per line).
    const broken = await page.locator("metrics-panel dt").evaluateAll((dts) => {
      const ctx = document.createElement("canvas").getContext("2d")!;
      return dts
        .filter((dt) => {
          const cs = getComputedStyle(dt);
          ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
          const widest = Math.max(...(dt.textContent ?? "").split(/\s+/).map((w) => ctx.measureText(w).width));
          return widest > dt.getBoundingClientRect().width + 1;
        })
        .map((dt) => dt.textContent);
    });
    expect(broken).toEqual([]);
  });
}

test("library delete confirmation", async ({ page }, info) => {
  await mockApi(page, { locale: "pl" });
  await page.goto("/#/library");
  await page.locator(READY.library).waitFor();
  await page.locator("table.docs td.actions button.danger").nth(1).click();
  await page.locator("page-library .dialog").waitFor();
  await shot(page, info, "library-confirm");
  expect(await audit(page, "page-library|.dialog")).toEqual([]);
});

for (const locale of ["en", "pl"] as const) {
  test(`benchmark running (${locale})`, async ({ page }, info) => {
    await mockApi(page, { locale, benchmarkRunning: true });
    await page.goto("/#/benchmark");
    await page.locator("page-benchmark .live .jobs li").first().waitFor();
    await expect(page.locator("doc-app .status")).toHaveText(
      locale === "en" ? "Benchmark running…" : "Trwa test wydajności…",
    );
    await expect(page.locator("page-benchmark .config")).toHaveCount(0);
    await page.evaluate(() => document.fonts.ready);
    await shot(page, info, `benchmark-running-${locale}`);
    expect(await audit(page)).toEqual([]);
  });
}

test("benchmark results, full page", async ({ page }, info) => {
  await mockApi(page);
  await page.goto("/#/benchmark");
  await page.locator(READY.benchmark).first().waitFor();
  const main = page.locator("doc-app main");
  // Scroll through the results so every section is audited in view.
  for (const sel of [
    "page-benchmark table.runs",
    "page-benchmark section.stage >> nth=1",
    "page-benchmark section.stage >> nth=2",
  ]) {
    await page.locator(sel).scrollIntoViewIfNeeded();
    expect(await audit(page)).toEqual([]);
  }
  await page.locator("page-benchmark details summary").first().click();
  expect(await audit(page, "page-benchmark")).toEqual([]);
  await main.evaluate((m) => m.scrollTo(0, 0));
  await shot(page, info, "benchmark-results-top");
  await page.locator("page-benchmark section.stage").first().scrollIntoViewIfNeeded();
  await shot(page, info, "benchmark-results-llm");

  const href = await page.locator("page-benchmark .downloads a", { hasText: "html" }).getAttribute("href");
  expect(href).toBe("/api/v1/benchmarks/3f2a9c1e5b7d4a608e1f2c3d4b5a6978/report.html");
  await page.locator("page-benchmark table.runs button", { hasText: "Delete" }).first().click();
  await expect(page.locator("page-benchmark table.runs button.danger")).toHaveText("Delete for good");
});

test("benchmark sends every stage that has devices selected", async ({ page }) => {
  await mockApi(page);
  await page.goto("/#/benchmark");
  const bench = page.locator("page-benchmark");
  await bench.locator("fieldset").first().waitFor();
  await expect(bench.locator(".incomplete")).toContainText("Embedding");
  for (const n of [1, 2])
    for (const d of ["CPU", "GPU", "NPU"])
      await bench.locator("fieldset").nth(n).locator(".devs button", { hasText: d }).click();
  await expect(bench.locator(".incomplete")).toHaveCount(0);
  const posted = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/api/v1/benchmarks"));
  await bench.locator(".go button.primary").click();
  const body = (await posted).postDataJSON();
  expect(Object.keys(body.selection)).toEqual(["llm", "embedding", "reranker"]);
  expect(body.selection.embedding).toEqual({
    models: ["ibm-granite/granite-embedding-125m-english"],
    devices: ["CPU", "GPU", "NPU"],
  });
});
