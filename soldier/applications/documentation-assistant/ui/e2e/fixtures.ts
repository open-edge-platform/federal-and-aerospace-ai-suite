// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";

// Responses captured from a running stack (make run), trimmed where noted, so layout tests need no backend.
const load = (name: string) => JSON.parse(readFileSync(new URL(`./fixtures/${name}.json`, import.meta.url), "utf8"));

const status = load("status");
const settings = load("settings");
const prereq = load("prereq");
const architecture = load("architecture");
const demo = load("demo");
const demoQuestions = load("demo-questions");
// Options from the backend with fakes; runs are synthetic, sized like a full standard run over all stages.
const benchmarkOptions = load("benchmark-options");
const benchmarks = load("benchmarks");
const benchmarkRun = load("benchmark-run");
export const RUNNING_RUN = {
  ...benchmarkRun,
  id: "d".repeat(32),
  status: "running",
  finished_at: null,
  progress: { done: 3, total: 8, current: 3, phase: "asking" },
  jobs: benchmarkRun.jobs.map((j: any, i: number) => ({
    ...j,
    metrics: i < 3 ? j.metrics : {},
    status: j.status === "skipped" ? "skipped" : i < 3 ? "ok" : i === 3 ? "running" : "pending",
  })),
};

const demoDoc = load("documents").documents.find((d: any) => d.demo);
// Worst-case rows for layout: very long unbroken name, a failed upload with an error, an estimated page count.
const documents = {
  documents: [
    demoDoc,
    {
      ...demoDoc,
      id: "a1",
      demo: false,
      name: "Very_Long_Maintenance_Manual_Name_Without_Any_Spaces_Revision_C_2026_Final_Approved.pdf",
      pages: 1180,
      bytes: 240_000_000,
    },
    {
      ...demoDoc,
      id: "a2",
      demo: false,
      kind: "docx",
      name: "Line maintenance checklist.docx",
      pages: 14,
      pages_estimated: true,
      bytes: 88_000,
      status: "failed",
      error: "too_many_pages",
    },
    { ...demoDoc, id: "a3", demo: false, kind: "txt", name: "notes.txt", pages: 2, bytes: 3_000, status: "queued" },
  ],
  summary: { ...status.library, documents: 4 },
};

// All metrics populated so the side panel is at its tallest.
const metrics = {
  ...load("metrics"),
  cpu: { user: 31.2, system: 6.4, idle: 62.4, overall: 37.6, freq_mhz: 3900, temp_c: 71, power_w: 18.4 },
  gpu: { engines: { ccs: 88.2, bcs: 2.5 }, overall: 88.2, overall_method: "max_engine", freq_mhz: 2050, power_w: 11.3 },
  npu: { utilization: 42, freq_mhz: 1400, power_w: 2.35, temp_c: 55, bandwidth_gbps: 12.1, memory_mb: 900 },
  memory: { used_gb: 17.2, total_gb: 31.3, used_pct: 55, bandwidth_gbps: 41.8 },
  battery: { capacity_pct: 76, power_w: 34.1 },
  throttle: { package: 0, core_max: 0 },
  na: {},
};

const pdfDoc = demoDoc.id;
const answer = {
  grounded: true,
  summary: "Secure the aircraft facing into the wind using the tie-down rings on both wings and the tail [S1].",
  steps: [
    { text: "Park the aircraft facing into the wind and chock the main wheels.", citations: ["S1"], warning: false },
    {
      text: "Attach ropes or chains to the wing tie-down rings at roughly 45° to the ground, leaving about one inch of slack.",
      citations: ["S1", "S2"],
      warning: false,
    },
    {
      text: "Do not use knots that slip under load; use a bowline or an anti-slip knot.",
      citations: ["S2"],
      warning: true,
    },
    {
      text: "Secure the tail tie-down and lock the flight controls with the gust lock.",
      citations: ["S3"],
      warning: false,
    },
  ],
  uncited_steps: [],
  citations: [
    {
      id: "S1",
      doc_id: pdfDoc,
      doc_name: demoDoc.name,
      page: 12,
      page_label: "1-8",
      viewable: true,
      snippet: "Tie-down procedures for land planes: the aircraft should be headed into the wind…",
    },
    {
      id: "S2",
      doc_id: pdfDoc,
      doc_name: demoDoc.name,
      page: 13,
      page_label: "1-9",
      viewable: true,
      snippet: "Ropes should be tied with an anti-slip knot such as a bowline…",
    },
    {
      id: "S3",
      doc_id: "a2",
      doc_name: "Line maintenance checklist.docx",
      page: null,
      page_label: null,
      viewable: false,
      snippet:
        "Install gust locks on all control surfaces before leaving the aircraft unattended overnight or in winds above 15 knots.",
    },
  ],
  metrics: {
    ttft_ms: 812,
    tokens_per_s: 21.4,
    completion_tokens: 197,
    token_count_method: "tokenizer",
    e2e_ms: 9800,
    devices: { llm: "GPU" },
  },
};

/** Portrait letter pages except landscape page 13; no xref table (pdf.js rebuilds it). */
export const PDF_PAGES: [number, number][] = Array.from({ length: 20 }, (_, i) => (i === 12 ? [792, 612] : [612, 792]));
const PDF = (() => {
  const objs = [
    "<</Type/Catalog/Pages 2 0 R>>",
    `<</Type/Pages/Kids[${PDF_PAGES.map((_, i) => `${4 + 2 * i} 0 R`).join(" ")}]/Count ${PDF_PAGES.length}>>`,
    "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
  ];
  PDF_PAGES.forEach(([w, h], i) => {
    const text = `BT /F1 24 Tf 72 ${h - 92} Td (Page ${i + 1}: Tie-down procedures) Tj ET`;
    objs.push(
      `<</Type/Page/Parent 2 0 R/MediaBox[0 0 ${w} ${h}]/Contents ${5 + 2 * i} 0 R/Resources<</Font<</F1 3 0 R>>>>>>`,
    );
    objs.push(`<</Length ${text.length}>>stream\n${text}\nendstream`);
  });
  return `%PDF-1.4\n${objs.map((o, i) => `${i + 1} 0 obj${o}\nendobj`).join("\n")}\ntrailer<</Root 1 0 R>>\n%%EOF`;
})();

export interface MockOptions {
  locale?: "en" | "pl";
  connected?: boolean;
  /** Stream the recorded CPU-only snapshot (most values n/a with a reason) instead of a full one. */
  sparseMetrics?: boolean;
  /** A benchmark is running (pushed on the event stream, chatqna locked). */
  benchmarkRunning?: boolean;
}

/** Mocks every /api/v1 call and replaces EventSource with an in-page fake that never drops. */
export async function mockApi(page: Page, opts: MockOptions = {}): Promise<void> {
  const connected = opts.connected ?? true;
  const locale = opts.locale ?? "en";
  const running = opts.benchmarkRunning ?? false;
  const streams = connected
    ? {
        "/api/v1/events": [
          ["status", { chatqna: running ? "benchmarking" : "ready" }],
          ["library", documents.summary],
          ["benchmark", running ? RUNNING_RUN : { id: null }],
        ],
        "/api/v1/metrics/stream": [["metrics", opts.sparseMetrics ? load("metrics") : metrics]],
      }
    : null;

  await page.addInitScript(
    ({ locale, streams }) => {
      localStorage.setItem("doc-assistant.locale", locale);
      class FakeEventSource extends EventTarget {
        readyState = 0;
        constructor(public url: string) {
          super();
          setTimeout(() => {
            const events = streams?.[url as keyof typeof streams];
            if (!events) {
              this.dispatchEvent(new Event("error"));
              return;
            }
            this.readyState = 1;
            this.dispatchEvent(new Event("open"));
            for (const [type, data] of events)
              this.dispatchEvent(new MessageEvent(type as string, { data: JSON.stringify(data) }));
          }, 0);
        }
        close() {
          this.readyState = 2;
        }
      }
      (window as any).EventSource = FakeEventSource;
    },
    { locale, streams },
  );

  const json = (body: unknown) => ({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/v1/**", (route) => {
    if (!connected) return route.fulfill({ status: 503, contentType: "application/json", body: "{}" });
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/ask") {
      const body = `event: status\ndata: {"state":"retrieving"}\n\nevent: answer\ndata: ${JSON.stringify(answer)}\n\n`;
      return route.fulfill({ status: 200, contentType: "text/event-stream", body });
    }
    if (/^\/documents\/[^/]+\/file$/.test(path))
      return route.fulfill({ status: 200, contentType: "application/pdf", body: PDF });
    const runMatch = /^\/benchmarks\/([0-9a-f]{32})$/.exec(path);
    if (runMatch) {
      const id = runMatch[1];
      const run =
        id === RUNNING_RUN.id
          ? RUNNING_RUN
          : { ...benchmarkRun, id, ...benchmarks.runs.find((r: any) => r.id === id), jobs: benchmarkRun.jobs };
      return route.fulfill(json(run));
    }
    const runs = running
      ? {
          active: RUNNING_RUN.id,
          runs: [
            {
              ...benchmarks.runs[0],
              id: RUNNING_RUN.id,
              status: "running",
              finished_at: null,
              progress: RUNNING_RUN.progress,
              by_status: { ok: 3, running: 1, pending: 4, skipped: 1 },
            },
            ...benchmarks.runs,
          ],
        }
      : benchmarks;
    const routes: Record<string, unknown> = {
      "/status": {
        ...status,
        library: documents.summary,
        language: locale,
        ...(running ? { chatqna: "benchmarking" } : {}),
      },
      "/settings": settings,
      "/documents": documents,
      "/prereq": prereq,
      "/architecture": architecture,
      "/demo": demo,
      "/demo/questions": demoQuestions,
      "/benchmarks/options": { ...benchmarkOptions, active: running ? RUNNING_RUN.id : null },
      "/benchmarks": runs,
    };
    return path in routes ? route.fulfill(json(routes[path])) : route.fulfill({ status: 404, body: "{}" });
  });
}
