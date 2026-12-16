// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import "../components/bench-chart";
import { t } from "../i18n";
import { ApiError, getJson, sendJson } from "../lib/api";
import {
  ACTIVE,
  bestValue,
  defaultSelection,
  fmtMetric,
  groupByStage,
  incompleteStages,
  METRICS,
  PLATFORM,
  planJobs,
  shortModel,
  STAGE_VIEW,
  STAGES,
  type Job,
  type Selection,
  type Stage,
  type StageOptions,
} from "../lib/bench";
import { formatDuration } from "../lib/format";
import { icon } from "../lib/icons";
import { store, type AppState } from "../lib/store";

const REPORTS = ["html", "csv"] as const;
const STATUS_BADGE: Record<string, string> = {
  done: "ok",
  ok: "ok",
  failed: "fail",
  cancelled: "warn",
  skipped: "",
  running: "info",
  restoring: "info",
  queued: "info",
  pending: "",
};

const emptySelection = (): Selection => ({
  llm: { models: [], devices: [] },
  embedding: { models: [], devices: [] },
  reranker: { models: [], devices: [] },
});

/** Benchmark: pick models and devices per stage, run, follow progress, browse saved runs and download reports. */
export class PageBenchmark extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    options: { state: true },
    runs: { state: true },
    detail: { state: true },
    selection: { state: true },
    preset: { state: true },
    errorText: { state: true },
    starting: { state: true },
    confirmDelete: { state: true },
  };
  options: any = null;
  runs: any[] = [];
  detail: any = null;
  selection: Selection = emptySelection();
  preset = "quick";
  errorText = "";
  starting = false;
  confirmDelete = "";

  static styles = [
    shared,
    css`
      .lede {
        color: var(--muted);
        max-width: 70ch;
        margin: -6px 0 24px;
      }
      .config {
        display: grid;
        gap: 20px;
      }
      .stages {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr));
        gap: 16px;
      }
      fieldset {
        margin: 0;
        padding: 14px 16px 16px;
        border: 1px solid var(--border);
        border-radius: var(--radius);
        min-width: 0;
        background: var(--bg);
      }
      fieldset.on {
        border-color: var(--border-strong);
      }
      legend {
        padding: 0 6px;
        margin-left: -6px;
        font-weight: 600;
      }
      .label {
        font-family: var(--mono);
        font-size: 0.78rem;
        color: var(--dim);
        margin: 10px 0 6px;
      }
      .toggles {
        display: flex;
        flex-direction: column;
        gap: 6px;
      }
      .toggles button {
        justify-content: space-between;
        text-align: left;
        font-family: var(--mono);
        font-size: 0.84rem;
        width: 100%;
      }
      .toggles .tag {
        font-size: 0.75rem;
        color: var(--dim);
        white-space: nowrap;
      }
      .devs {
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 6px;
      }
      .devs button {
        font-family: var(--mono);
        font-size: 0.85rem;
      }
      button[aria-pressed="true"] {
        background: var(--accent-wash);
        color: var(--accent);
        border-color: var(--accent);
      }
      button[aria-pressed="true"] .tag {
        color: var(--accent);
      }
      .workload {
        display: flex;
        flex-wrap: wrap;
        gap: 8px 16px;
        align-items: center;
      }
      .seg {
        display: inline-flex;
      }
      .seg button {
        border-radius: 0;
      }
      .seg button:first-child {
        border-radius: var(--radius-sm) 0 0 var(--radius-sm);
      }
      .seg button:last-child {
        border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
        margin-left: -1px;
      }
      .plan {
        font-family: var(--mono);
        font-size: 0.85rem;
      }
      .notice {
        font-size: 0.88rem;
        color: var(--warn);
        background: var(--warning-bg);
        border: 1px solid rgba(242, 181, 68, 0.25);
        border-radius: var(--radius-sm);
        padding: 8px 12px;
        margin: 0;
        display: flex;
        gap: 10px;
        align-items: flex-start;
      }
      .notice svg {
        margin-top: 3px;
      }
      .go {
        display: flex;
        gap: 12px;
        align-items: center;
        flex-wrap: wrap;
      }

      .live {
        border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
        display: grid;
        gap: 12px;
      }
      .live header {
        display: flex;
        gap: 12px;
        align-items: center;
        flex-wrap: wrap;
      }
      .live .count {
        font-family: var(--mono);
        font-size: 1.6rem;
        font-variant-numeric: tabular-nums;
        letter-spacing: -0.02em;
      }
      .live .now {
        flex: 1 1 240px;
        min-width: 0;
      }
      .meter {
        height: 6px;
        border-radius: 3px;
        background: var(--surface-2);
        overflow: hidden;
      }
      .meter span {
        display: block;
        height: 100%;
        background: var(--accent);
        width: calc(var(--p) * 100%);
        transition: width 0.4s var(--ease);
      }
      .jobs {
        list-style: none;
        margin: 0;
        padding: 0;
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
      }
      .jobs li {
        font-family: var(--mono);
        font-size: 0.78rem;
        padding: 2px 8px;
        border: 1px solid var(--border);
        border-radius: var(--radius-sm);
        color: var(--muted);
      }
      .jobs li.running {
        color: var(--accent);
        border-color: var(--accent);
      }
      .jobs li.ok {
        color: var(--ok);
        border-color: rgba(61, 220, 151, 0.35);
      }
      .jobs li.failed {
        color: var(--fail);
        border-color: rgba(255, 107, 107, 0.4);
      }

      table.runs td {
        vertical-align: middle;
        padding-top: 6px;
        padding-bottom: 6px;
      }
      table.runs tr.sel td {
        background: var(--accent-wash);
      }
      table.runs td.when {
        font-family: var(--mono);
        font-size: 0.85rem;
        white-space: nowrap;
      }
      table.runs td.acts {
        text-align: right;
        white-space: nowrap;
      }
      table.runs td.acts button {
        margin-left: 6px;
      }

      .head {
        display: flex;
        flex-wrap: wrap;
        gap: 8px 16px;
        align-items: baseline;
        justify-content: space-between;
        margin-top: 32px;
      }
      .head h2 {
        margin: 0;
      }
      .downloads {
        display: flex;
        gap: 6px;
        flex-wrap: wrap;
        align-items: center;
      }
      .downloads a.btn {
        text-decoration: none;
        font-family: var(--mono);
        font-size: 0.85rem;
        text-transform: uppercase;
      }
      section.stage {
        margin-top: 24px;
        border-top: 1px solid var(--border);
        padding-top: 4px;
      }
      section.stage h3 {
        font-size: 1.05rem;
        font-weight: 600;
        margin: 16px 0 14px;
      }
      .charts {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr));
        gap: 20px 40px;
        margin-bottom: 18px;
      }
      table.results th,
      table.results td {
        white-space: nowrap;
      }
      table.results td.num,
      table.results th.num {
        text-align: right;
        font-family: var(--mono);
        font-variant-numeric: tabular-nums;
      }
      table.results td.best {
        color: var(--ok);
        font-weight: 600;
      }
      table.results tr.off td {
        color: var(--dim);
      }
      table.results td.err {
        white-space: normal;
        min-width: 16ch;
        max-width: 40ch;
        font-size: 0.82rem;
      }
      details {
        margin-top: 10px;
      }
      summary {
        min-height: 44px;
        display: flex;
        align-items: center;
        cursor: pointer;
        color: var(--muted);
        font-size: 0.9rem;
      }
      .note {
        color: var(--dim);
        font-size: 0.82rem;
        margin-top: 20px;
        max-width: 80ch;
      }
      @media (max-width: 700px) {
        .go button.primary {
          flex: 1 1 100%;
        }
        table.runs td.stg {
          display: none;
        }
        table.runs th.stg {
          display: none;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
  }

  protected appChanged(prev: AppState, next: AppState): void {
    const was = prev.benchmark;
    const now = next.benchmark;
    if (now && was && was.id === now.id && ACTIVE.includes(was.status) && !ACTIVE.includes(now.status)) {
      this.loadRuns(now.id);
    }
  }

  private get active(): any | null {
    const run = this.app.benchmark;
    return run && ACTIVE.includes(run.status) ? run : null;
  }

  private async load() {
    try {
      this.options = await getJson("/api/v1/benchmarks/options");
      if (!STAGES.some((s) => this.selection[s].models.length)) this.selection = defaultSelection(this.options.stages);
      await this.loadRuns();
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private async loadRuns(select?: string) {
    const body = await getJson("/api/v1/benchmarks");
    this.runs = body.runs;
    const id = select ?? this.detail?.id ?? this.runs.find((r) => !ACTIVE.includes(r.status))?.id;
    if (id && this.runs.some((r) => r.id === id)) await this.show(id);
    else this.detail = null;
  }

  private async show(id: string) {
    this.confirmDelete = "";
    this.detail = await getJson(`/api/v1/benchmarks/${id}`);
  }

  private toggle(stage: Stage, key: "models" | "devices", value: string) {
    const cur = this.selection[stage][key];
    const next = cur.includes(value) ? cur.filter((v) => v !== value) : [...cur, value];
    this.selection = { ...this.selection, [stage]: { ...this.selection[stage], [key]: next } };
  }

  private async run() {
    this.errorText = "";
    this.starting = true;
    try {
      const selection = Object.fromEntries(
        STAGES.filter((s) => this.selection[s].models.length && this.selection[s].devices.length).map((s) => [
          s,
          this.selection[s],
        ]),
      );
      const run = await sendJson("POST", "/api/v1/benchmarks", { preset: this.preset, selection });
      if (!this.app.benchmark || this.app.benchmark.id !== run.id) store.set({ benchmark: run });
      await this.loadRuns();
    } catch (e) {
      this.errorText = e instanceof ApiError ? `${e.message} (${e.code})` : String(e);
    } finally {
      this.starting = false;
    }
  }

  private async cancel(id: string) {
    try {
      await sendJson("POST", `/api/v1/benchmarks/${id}/cancel`);
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private async deleteRun(id: string) {
    if (this.confirmDelete !== id) {
      this.confirmDelete = id;
      return;
    }
    try {
      await sendJson("DELETE", `/api/v1/benchmarks/${id}`);
      if (this.detail?.id === id) this.detail = null;
      await this.loadRuns();
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private when(ts: number): string {
    return new Date(ts * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  private renderStage(s: StageOptions, locked: boolean) {
    const sel = this.selection[s.stage];
    const devices = ["CPU", "GPU", "NPU"];
    return html`<fieldset class=${sel.models.length ? "on" : ""}>
      <legend>${t(`settings.stage.${s.stage}`)}</legend>
      <div class="label">${t("bench.models")}</div>
      <div class="toggles">
        ${s.models.map(
          (m) =>
            html` <button
              aria-pressed=${String(sel.models.includes(m.id))}
              ?disabled=${locked || !m.installed}
              title=${m.id}
              @click=${() => this.toggle(s.stage, "models", m.id)}
            >
              <span>${shortModel(m.id)}</span>
              <span class="tag"
                >${!m.installed ? t("settings.not_installed") : m.id === s.current.model ? t("bench.in_use") : ""}</span
              >
            </button>`,
        )}
      </div>
      <div class="label">${t("bench.devices")}</div>
      <div class="devs">
        ${devices.map(
          (d) =>
            html` <button
              aria-pressed=${String(sel.devices.includes(d))}
              ?disabled=${locked}
              @click=${() => this.toggle(s.stage, "devices", d)}
            >
              ${d}
            </button>`,
        )}
      </div>
    </fieldset>`;
  }

  private renderConfig() {
    const stages = this.options.stages as StageOptions[];
    const locked = !!this.active || this.starting;
    const plan = planJobs(stages, this.selection);
    const preset = this.options.presets[this.preset];
    const corpus = this.options.corpus;
    const skipped = plan.skipped
      .map((j) => `${shortModel(j.model)} · ${j.device} (${t(`bench.reason.${j.reason}`)})`)
      .join(", ");
    const incomplete = incompleteStages(this.selection);
    return html`<section class="card config" aria-labelledby="cfg">
      <h2 id="cfg" style="margin:0">${t("bench.configure")}</h2>
      <div class="stages">${stages.map((s) => this.renderStage(s, locked))}</div>
      <div class="workload">
        <span class="label" style="margin:0">${t("bench.workload")}</span>
        <span class="seg" role="group" aria-label=${t("bench.workload")}
          >${Object.keys(this.options.presets).map(
            (p) =>
              html` <button
                aria-pressed=${String(this.preset === p)}
                ?disabled=${locked}
                @click=${() => (this.preset = p)}
              >
                ${t(`bench.preset.${p}`)}
              </button>`,
          )}
        </span>
        <span class="small muted">${t("bench.preset.detail", preset)}</span>
      </div>
      <p class="small muted" style="margin:0">
        ${t("bench.corpus", {
          pages: corpus.pages,
          from: corpus.source_pages[0],
          to: corpus.source_pages[1],
          source: corpus.source,
        })}
      </p>
      <div>
        <p class="plan" role="status">
          ${plan.run.length ? t("bench.plan", { run: plan.run.length }) : t("bench.plan.none")}
        </p>
        ${plan.skipped.length ? html`<p class="small muted">${t("bench.plan.skipped", { list: skipped })}</p>` : nothing}
        ${
          incomplete.length
            ? html`<p class="small incomplete" style="color:var(--warn)">
                ${t("bench.plan.incomplete", { stages: incomplete.map((s) => t(`settings.stage.${s}`)).join(", ") })}
              </p>`
            : nothing
        }
      </div>
      <p class="notice">${icon("warn", 16)}<span>${t("bench.notice")}</span></p>
      <div class="go">
        <button class="primary" ?disabled=${locked || !plan.run.length} @click=${this.run}>
          ${icon("benchmark", 18)}${t("bench.run")}
        </button>
        ${this.errorText ? html`<span class="error" role="alert">${this.errorText}</span>` : nothing}
      </div>
    </section>`;
  }

  private renderLive(run: any) {
    const p = run.progress ?? {};
    const current = run.jobs?.find((j: Job) => j.idx === p.current);
    const fraction = p.total ? p.done / p.total : 0;
    return html`<section class="card live" aria-live="polite">
      <header>
        <span class="count">${p.done ?? 0}/${p.total ?? 0}</span>
        <div class="now">
          <div>
            ${current ? t("bench.current", { model: shortModel(current.model), device: current.device }) : t("bench.title")}
          </div>
          <div class="small muted">${t(`bench.phase.${p.phase ?? "starting"}`)}</div>
        </div>
        <button
          class="danger"
          ?disabled=${p.phase === "cancelling" || run.status === "restoring"}
          @click=${() => this.cancel(run.id)}
        >
          ${icon("stop", 16)}${t("bench.cancel")}
        </button>
      </header>
      <div
        class="meter"
        role="progressbar"
        aria-valuemin="0"
        aria-valuemax=${p.total ?? 0}
        aria-valuenow=${p.done ?? 0}
        aria-label=${t("bench.progress", { done: p.done ?? 0, total: p.total ?? 0 })}
      >
        <span style=${`--p:${fraction}`}></span>
      </div>
      <ol class="jobs">
        ${(run.jobs ?? [])
          .filter((j: Job) => j.status !== "skipped")
          .map((j: Job) => html` <li class=${j.status}>${shortModel(j.model)} · ${j.device}</li>`)}
      </ol>
    </section>`;
  }

  private renderRuns() {
    if (!this.runs.length) return html`<p class="muted">${t("bench.runs.empty")}</p>`;
    return html`<div class="table-scroll">
      <table class="runs">
        <thead>
          <tr>
            <th>${t("bench.col.when")}</th>
            <th>${t("bench.col.preset")}</th>
            <th class="stg">${t("bench.col.stages")}</th>
            <th>${t("bench.col.jobs")}</th>
            <th>${t("bench.col.status")}</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          ${this.runs.map(
            (r) =>
              html`<tr class=${this.detail?.id === r.id ? "sel" : ""}>
                <td class="when">${this.when(r.created_at)}</td>
                <td>${t(`bench.preset.${r.preset}`)}</td>
                <td class="stg small">${r.stages.map((s: string) => t(`settings.stage.${s}`)).join(", ")}</td>
                <td class="mono small">${r.by_status?.ok ?? 0}/${r.jobs}</td>
                <td><span class="badge ${STATUS_BADGE[r.status] ?? ""}">${t(`bench.status.${r.status}`)}</span></td>
                <td class="acts">
                  <button class="quiet" ?disabled=${this.detail?.id === r.id} @click=${() => this.show(r.id)}>
                    ${t("bench.view")}
                  </button>
                  ${
                    !ACTIVE.includes(r.status)
                      ? html`<button
                          class=${this.confirmDelete === r.id ? "danger" : "quiet"}
                          @click=${() => this.deleteRun(r.id)}
                        >
                          ${t(this.confirmDelete === r.id ? "bench.delete_confirm" : "bench.delete")}
                        </button>`
                      : nothing
                  }
                </td>
              </tr>`,
          )}
        </tbody>
      </table>
    </div>`;
  }

  private renderTable(jobs: Job[], cols: string[]) {
    const bests = Object.fromEntries(cols.map((k) => [k, bestValue(jobs, k)]));
    return html`<div class="table-scroll">
      <table class="results">
        <thead>
          <tr>
            <th>${t("bench.col.model")}</th>
            <th>${t("bench.col.device")}</th>
            ${cols.map((k) => html`<th class="num">${t(`bench.metric.${k}`)}${METRICS[k].unit ? html`<br /><span class="small">${METRICS[k].unit}</span>` : nothing}</th>`)}
            <th>${t("bench.col.status")}</th>
          </tr>
        </thead>
        <tbody>
          ${jobs.map((j) => {
            const off = j.status !== "ok";
            return html`<tr class=${off ? "off" : ""}>
              <td class="mono small" title=${j.model}>${shortModel(j.model)}</td>
              <td class="mono small">${j.device}</td>
              ${cols.map((k) => {
                const v = j.metrics?.[k];
                const best = !off && typeof v === "number" && v === bests[k];
                return html`<td class="num ${best ? "best" : ""}">${fmtMetric(k, v)}</td>`;
              })}
              <td class=${j.error ? "err" : ""}>
                <span class="badge ${STATUS_BADGE[j.status] ?? ""}">${t(`bench.job.${j.status}`)}</span>
                ${j.error ? html`<div class="muted">${j.error}</div>` : nothing}
              </td>
            </tr>`;
          })}
        </tbody>
      </table>
    </div>`;
  }

  private renderDetail(run: any) {
    const ok = run.jobs.filter((j: Job) => j.status === "ok").length;
    const duration = run.finished_at ? formatDuration(run.finished_at - run.created_at) : "–";
    return html` <div class="head">
        <h2>${this.when(run.created_at)}</h2>
        <div class="downloads">
          <span class="small muted">${icon("download", 16)} ${t("bench.download")}</span>
          ${REPORTS.map((f) => html`<a class="btn" href=${`/api/v1/benchmarks/${run.id}/report.${f}`} download>${f}</a>`)}
        </div>
      </div>
      <p class="small muted">
        ${t("bench.summary", { when: this.when(run.created_at), duration, ok, total: run.jobs.length })}
        ${run.error ? html`<span class="error">${run.error}</span>` : nothing}
      </p>
      ${groupByStage(run.jobs).map(
        ([stage, jobs]) =>
          html`<section class="stage">
            <h3>${t(`settings.stage.${stage}`)}</h3>
            <div class="charts">
              ${STAGE_VIEW[stage].charts.map((k) => html`<bench-chart .jobs=${jobs} metric=${k}></bench-chart>`)}
            </div>
            ${this.renderTable(jobs, STAGE_VIEW[stage].columns)}
            <details>
              <summary>${t("bench.platform")}</summary>
              ${this.renderTable(jobs, PLATFORM)}
            </details>
          </section>`,
      )}
      <p class="note">${t("bench.ttft_note")}</p>`;
  }

  render() {
    if (!this.options) {
      return html`<h1>${t("bench.title")}</h1>
        ${
          this.errorText
            ? html`<p class="error">${t("common.error", { message: this.errorText })}</p>`
            : html`<p class="muted">${t("common.loading")}</p>`
        }`;
    }
    const active = this.active;
    return html`
      <h1>${t("bench.title")}</h1>
      <p class="lede">${t("bench.lede")}</p>
      ${active ? this.renderLive(active) : this.renderConfig()}
      <h2>${t("bench.runs")}</h2>
      ${this.renderRuns()} ${this.detail ? this.renderDetail(this.detail) : nothing}
    `;
  }
}
customElements.define("page-benchmark", PageBenchmark);
