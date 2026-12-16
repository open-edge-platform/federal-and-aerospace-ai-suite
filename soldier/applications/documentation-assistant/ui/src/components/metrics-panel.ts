// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing, svg, type TemplateResult } from "lit";
import { BaseElement, shared } from "./base";
import { t } from "../i18n";
import { num } from "../lib/format";

const HISTORY = 60;
const STAGES = ["llm", "embedding", "reranker"];
// Intel GPU engine classes, compute (where inference runs) first.
const ENGINES = ["ccs", "bcs"];

const engineRank = (name: string) => {
  const i = ENGINES.indexOf(name.toLowerCase());
  return i < 0 ? ENGINES.length : i;
};

function engineLabel(name: string): string {
  const key = `metrics.engine.${name.toLowerCase()}`;
  const text = t(key);
  return text === key ? name : text;
}

/**
 * Always-visible device metrics: pipeline placement, CPU, GPU engines, NPU, memory, power and the last
 * answer's KPIs. Missing values show "n/a" with the reason from the backend normaliser.
 * The device used by the active stage is highlighted.
 */
export class MetricsPanel extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    devices: { type: Object },
    models: { type: Object },
    activeStage: { type: String },
    snap: { state: true },
  };
  devices: Record<string, string> = {};
  models: Record<string, string> = {};
  activeStage = "";
  snap: any = null;
  private source: EventSource | null = null;
  private history: Record<string, number[]> = { cpu: [], gpu: [], npu: [] };

  static styles = [
    shared,
    css`
      :host {
        font-family: var(--mono);
        font-size: 0.82rem;
        line-height: 1.55;
      }
      section {
        padding: 12px 16px;
        border-bottom: 1px solid var(--border);
      }
      section.active {
        background: var(--accent-wash);
        box-shadow: inset 2px 0 0 var(--accent);
      }
      h2 {
        font: 500 0.82rem var(--mono);
        color: var(--muted);
        margin: 0;
        padding: 12px 16px 0;
      }
      h3 {
        display: flex;
        align-items: baseline;
        flex-wrap: wrap;
        gap: 4px 8px;
        margin: 0 0 6px;
        font: 600 0.88rem var(--sans);
        color: var(--text);
      }
      h3 .big {
        margin-left: auto;
        font: 500 1.1rem var(--mono);
      }
      h3 .big.na {
        color: var(--muted);
        font-size: 0.85rem;
        font-weight: 400;
      }
      section.active h3 .big {
        color: var(--accent);
      }
      .tag {
        font: 400 0.76rem var(--mono);
        color: var(--muted);
        border: 1px solid var(--border-strong);
        border-radius: 3px;
        padding: 0 5px;
      }
      .tag.on {
        color: var(--accent);
        border-color: rgba(60, 198, 255, 0.45);
      }
      svg.spark {
        display: block;
        width: 100%;
        height: 26px;
        margin: 0 0 6px;
      }
      dl {
        display: grid;
        gap: 1px;
        margin: 0;
      }
      .pair {
        display: grid;
        grid-template-columns: minmax(min-content, max-content) minmax(0, 1fr);
        gap: 0 10px;
        align-items: baseline;
      }
      dt {
        color: var(--muted);
        overflow-wrap: normal;
        hyphens: auto;
      }
      dd {
        margin: 0;
        text-align: right;
        font-variant-numeric: tabular-nums;
        color: var(--text);
        min-width: 0;
        overflow-wrap: anywhere;
      }
      dd.na {
        color: var(--dim);
      }
      .na-reason {
        grid-column: 1 / -1;
        font-size: 0.9em;
        color: var(--dim);
        text-align: right;
      }
      .reason {
        color: var(--dim);
        margin: -2px 0 6px;
        text-align: right;
      }
      .meter {
        display: inline-block;
        width: 56px;
        height: 3px;
        margin-right: 8px;
        vertical-align: middle;
        border-radius: 2px;
        background: var(--border-strong);
        overflow: hidden;
      }
      .meter > i {
        display: block;
        height: 100%;
        background: var(--accent);
      }
      .pipe {
        display: grid;
        grid-template-columns: auto minmax(0, 1fr) auto;
        gap: 2px 10px;
      }
      .pipe span {
        color: var(--muted);
      }
      .pipe .model {
        color: var(--text);
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .pipe .dev {
        color: var(--accent);
      }
      @media (max-height: 800px) {
        section {
          padding: 10px 14px;
        }
        h2 {
          padding: 10px 14px 0;
        }
        svg.spark {
          height: 22px;
          margin-bottom: 4px;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.source = new EventSource("/api/v1/metrics/stream");
    this.source.addEventListener("metrics", (e) => {
      const snap = JSON.parse((e as MessageEvent).data);
      this.push("cpu", snap.cpu?.overall);
      this.push("gpu", snap.gpu?.overall);
      this.push("npu", snap.npu?.utilization);
      this.snap = snap;
    });
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.source?.close();
  }

  private push(key: string, value: number | null | undefined) {
    if (value == null || !isFinite(value)) return;
    const h = this.history[key];
    h.push(Math.min(100, Math.max(0, value)));
    if (h.length > HISTORY) h.shift();
  }

  private spark(key: string, active: boolean): TemplateResult | typeof nothing {
    const h = this.history[key];
    if (h.length < 2) return nothing;
    const pts = h.map((v, i) => `${((HISTORY - h.length + i) / (HISTORY - 1)) * 100},${24 - (v / 100) * 22}`).join(" ");
    const color = active ? "var(--accent)" : "var(--dim)";
    return html`<svg class="spark" viewBox="0 0 100 26" preserveAspectRatio="none" aria-hidden="true">
      ${svg`<polyline points=${pts} fill="none" stroke=${color} stroke-width="1.25" vector-effect="non-scaling-stroke"/>`}
    </svg>`;
  }

  private stagesOn(device: string): string[] {
    return Object.entries(this.devices)
      .filter(([, d]) => d === device)
      .map(([s]) => s);
  }

  private reason(path: string): string {
    const r = this.snap?.na?.[path] ?? this.snap?.na?.all;
    return r ? t(`metrics.na.${r}`) : "";
  }

  private row(label: string, value: string | null, path: string, meter?: number | null): TemplateResult {
    const reason = value == null ? this.reason(path) : "";
    return html`<div class="pair">
      <dt>${label}</dt>
      ${
        value == null
          ? html`<dd class="na" title=${reason}>${t("metrics.na")}</dd>
              ${reason ? html`<div class="na-reason">${reason}</div>` : nothing}`
          : html`<dd>
              ${meter != null ? html`<span class="meter"><i style="width:${Math.min(100, Math.max(0, meter))}%"></i></span>` : nothing}${value}
            </dd>`
      }
    </div>`;
  }

  private device(
    device: string,
    title: string,
    key: string,
    overall: number | null | undefined,
    path: string,
    body: TemplateResult,
  ): TemplateResult {
    const stages = this.stagesOn(device);
    const active = !!this.activeStage && this.devices[this.activeStage] === device;
    const value = num(overall, "%");
    const reason = value == null ? this.reason(path) : "";
    return html`<section class=${active ? "active" : ""}>
      <h3>
        ${title}
        ${stages.map(
          (s) =>
            html`<span
              class="tag ${active && s === this.activeStage ? "on" : ""}"
              title=${active && s === this.activeStage ? t("metrics.active", { stage: t(`settings.stage.${s}`) }) : t(`settings.stage.${s}`)}
              >${s}</span
            >`,
        )} <span class="big ${value == null ? "na" : ""}">${value ?? t("metrics.na")}</span>
      </h3>
      ${reason ? html`<div class="reason">${reason}</div>` : nothing} ${this.spark(key, active)}
      <dl>${body}</dl>
    </section>`;
  }

  render() {
    const s = this.snap;
    if (!s)
      return html`<h2>${t("metrics.title")}</h2>
        <p class="muted" style="padding:0 16px">${t("common.loading")}</p>`;
    const { cpu, gpu, npu, memory, battery, throttle } = s;
    const kpi = s.kpi?.fields;
    const engines = (Object.entries(gpu.engines ?? {}) as [string, number | null][])
      .filter(([name]) => !/^(rcs|vcs|vecs)$|render|video/i.test(name))
      .sort(([a], [b]) => engineRank(a) - engineRank(b));
    const stages = STAGES.filter((st) => this.devices[st]);
    return html`
      ${
        stages.length
          ? html`<section>
              <h3>${t("settings.pipeline")}</h3>
              <div class="pipe">
                ${stages.map(
                  (st) =>
                    html` <span>${st}</span
                      ><span class="model" title=${this.models[st] ?? ""}
                        >${(this.models[st] ?? "–").split("/").pop()}</span
                      >
                      <span class="dev">${this.devices[st]}</span>`,
                )}
              </div>
            </section>`
          : nothing
      }
      ${this.device(
        "GPU",
        t("metrics.gpu"),
        "gpu",
        gpu.overall,
        "gpu.overall",
        html`
          ${this.row(t("metrics.freq"), num(gpu.freq_mhz, "MHz", 0), "gpu.freq_mhz")}
          ${this.row(t("metrics.power"), num(gpu.power_w, "W"), "gpu.power_w")}
          ${engines.map(([name, v]) => this.row(engineLabel(name), num(v, "%"), `gpu.engines.${name}`))}
        `,
      )}
      ${this.device(
        "NPU",
        t("metrics.npu"),
        "npu",
        npu.utilization,
        "npu.utilization",
        html`
          ${this.row(t("metrics.freq"), num(npu.freq_mhz, "MHz", 0), "npu.freq_mhz")}
          ${this.row(t("metrics.power"), num(npu.power_w, "W", 2), "npu.power_w")}
          ${this.row(t("metrics.temp"), num(npu.temp_c, "°C", 0), "npu.temp_c")}
          ${npu.bandwidth_gbps != null ? this.row(t("metrics.bandwidth"), num(npu.bandwidth_gbps, "GB/s"), "npu.bandwidth_gbps") : nothing}
          ${npu.memory_mb != null ? this.row(t("metrics.used"), num(npu.memory_mb, "MB", 0), "npu.memory_mb") : nothing}
        `,
      )}
      ${this.device(
        "CPU",
        t("metrics.cpu"),
        "cpu",
        cpu.overall,
        "cpu.overall",
        html`
          ${this.row(t("metrics.user_sys"), cpu.user != null && cpu.system != null ? `${num(cpu.user)} / ${num(cpu.system)} %` : null, "cpu.user")}
          ${this.row(t("metrics.freq"), num(cpu.freq_mhz, "MHz", 0), "cpu.freq_mhz")}
          ${this.row(t("metrics.temp"), num(cpu.temp_c, "°C", 0), "cpu.temp_c")}
          ${this.row(t("metrics.pkg_power"), num(cpu.power_w, "W"), "cpu.power_w")}
        `,
      )}
      <section>
        <h3>${t("metrics.memory")}</h3>
        <dl>
          ${this.row(
            t("metrics.used"),
            memory.used_gb != null && memory.total_gb != null
              ? `${num(memory.used_gb, "", 1)} / ${num(memory.total_gb, "GB", 1)}`
              : null,
            "memory.used_gb",
            memory.used_pct,
          )}
          ${this.row(t("metrics.bandwidth"), num(memory.bandwidth_gbps, "GB/s"), "memory.bandwidth_gbps")}
        </dl>
      </section>
      ${
        battery?.capacity_pct != null || throttle?.package != null
          ? html`<section>
              <h3>${t("metrics.power")}</h3>
              <dl>
                ${battery?.capacity_pct != null ? this.row(t("metrics.battery"), `${num(battery.capacity_pct, "%", 0)}${battery.power_w != null ? `, ${num(battery.power_w, "W")}` : ""}`, "battery.capacity_pct") : nothing}
                ${throttle?.package != null ? this.row(t("metrics.throttle"), `${throttle.package} / ${throttle.core_max ?? "–"}`, "throttle.package") : nothing}
              </dl>
            </section>`
          : nothing
      }
      <section>
        <h3>${t("metrics.last_answer")}</h3>
        <dl>
          ${this.row(t("metrics.tokens_per_s"), kpi ? num(kpi.tokens_per_s) : null, "kpi")}
          ${this.row(t("metrics.ttft"), kpi?.ttft_ms != null ? `${Math.round(kpi.ttft_ms)} ms` : null, "kpi")}
          ${this.row(
            t("metrics.tokens"),
            kpi?.completion_tokens != null
              ? `${kpi.completion_tokens}${s.kpi.tags?.tokens === "estimate" ? ` (${t("ask.estimate")})` : ""}`
              : null,
            "kpi",
          )}
        </dl>
      </section>
    `;
  }
}
customElements.define("metrics-panel", MetricsPanel);
