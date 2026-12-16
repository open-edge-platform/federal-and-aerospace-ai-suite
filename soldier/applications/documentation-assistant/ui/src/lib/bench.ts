// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/** Benchmark metric catalogue and helpers shared by the Benchmark page and its chart (mirrors backend bench_report). */

export const STAGES = ["llm", "embedding", "reranker"] as const;
export type Stage = (typeof STAGES)[number];
/** Run statuses during which a run cannot be deleted and the pipeline is locked. */
export const ACTIVE = ["queued", "running", "restoring"];

export interface MetricDef {
  unit: string;
  digits: number;
  higher: boolean | null;
}

export const METRICS: Record<string, MetricDef> = {
  load_s: { unit: "s", digits: 1, higher: false },
  index_s: { unit: "s", digits: 2, higher: false },
  pages_per_s: { unit: "pages/s", digits: 2, higher: true },
  ttft_p50_ms: { unit: "ms", digits: 0, higher: false },
  ttft_p95_ms: { unit: "ms", digits: 0, higher: false },
  tpot_p50_ms: { unit: "ms", digits: 1, higher: false },
  tokens_per_s_mean: { unit: "tok/s", digits: 1, higher: true },
  e2e_p50_ms: { unit: "ms", digits: 0, higher: false },
  e2e_p95_ms: { unit: "ms", digits: 0, higher: false },
  completion_tokens_mean: { unit: "tokens", digits: 0, higher: null },
  samples: { unit: "", digits: 0, higher: null },
  cpu_util_pct: { unit: "%", digits: 0, higher: null },
  gpu_util_pct: { unit: "%", digits: 0, higher: null },
  npu_util_pct: { unit: "%", digits: 0, higher: null },
  cpu_power_w: { unit: "W", digits: 1, higher: false },
  gpu_power_w: { unit: "W", digits: 1, higher: false },
  npu_power_w: { unit: "W", digits: 2, higher: false },
  mem_peak_gb: { unit: "GB", digits: 1, higher: false },
};

export const STAGE_VIEW: Record<Stage, { columns: string[]; charts: string[] }> = {
  llm: {
    columns: [
      "load_s",
      "ttft_p50_ms",
      "ttft_p95_ms",
      "tpot_p50_ms",
      "tokens_per_s_mean",
      "e2e_p50_ms",
      "completion_tokens_mean",
    ],
    charts: ["tokens_per_s_mean", "ttft_p50_ms"],
  },
  embedding: {
    columns: ["load_s", "index_s", "pages_per_s", "ttft_p50_ms", "e2e_p50_ms"],
    charts: ["pages_per_s", "index_s"],
  },
  reranker: { columns: ["load_s", "ttft_p50_ms", "ttft_p95_ms", "e2e_p50_ms"], charts: ["ttft_p50_ms", "load_s"] },
};
export const PLATFORM = [
  "cpu_util_pct",
  "gpu_util_pct",
  "npu_util_pct",
  "cpu_power_w",
  "gpu_power_w",
  "npu_power_w",
  "mem_peak_gb",
];

export interface Job {
  idx: number;
  stage: Stage;
  model: string;
  device: string;
  status: string;
  error: string | null;
  metrics: Record<string, number | string | null>;
}

export function fmtMetric(key: string, value: unknown): string {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  const digits = METRICS[key]?.digits ?? 1;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

const value = (job: Job, key: string): number | null => {
  const v = job.metrics?.[key];
  return job.status === "ok" && typeof v === "number" && isFinite(v) ? v : null;
};

/** Best value of `key` among completed jobs, or null when the metric has no direction or nothing differs. */
export function bestValue(jobs: Job[], key: string): number | null {
  const higher = METRICS[key]?.higher;
  const values = jobs.map((j) => value(j, key)).filter((v): v is number => v !== null);
  if (higher == null || new Set(values).size < 2) return null;
  return higher ? Math.max(...values) : Math.min(...values);
}

export interface ChartRow {
  label: string;
  model: string;
  device: string;
  value: number;
  text: string;
  fraction: number;
  best: boolean;
}

/** Bars scaled to the largest value; completed jobs only. */
export function chartRows(jobs: Job[], key: string): ChartRow[] {
  const rows = jobs.map((j) => ({ j, v: value(j, key) })).filter((r): r is { j: Job; v: number } => r.v !== null);
  const top = Math.max(0, ...rows.map((r) => r.v)) || 1;
  const best = bestValue(jobs, key);
  return rows.map(({ j, v }) => ({
    label: `${shortModel(j.model)} · ${j.device}`,
    model: shortModel(j.model),
    device: j.device,
    value: v,
    text: fmtMetric(key, v),
    fraction: Math.max(0.01, v / top),
    best: v === best,
  }));
}

export function shortModel(id: string): string {
  return id.split("/").pop() ?? id;
}

export interface StageOptions {
  stage: Stage;
  current: { model: string; device: string };
  models: {
    id: string;
    installed: boolean;
    devices: { device: string; selectable: boolean; present: boolean; installed: boolean; status: string }[];
  }[];
}
export type Selection = Record<Stage, { models: string[]; devices: string[] }>;

/** Combinations a selection produces, split into runnable and unavailable ones (same rules as the backend plan). */
export function planJobs(stages: StageOptions[], selection: Selection) {
  const run: { stage: Stage; model: string; device: string }[] = [];
  const skipped: { stage: Stage; model: string; device: string; reason: string }[] = [];
  for (const s of stages) {
    const sel = selection[s.stage];
    for (const id of sel?.models ?? []) {
      const model = s.models.find((m) => m.id === id);
      for (const device of sel.devices) {
        const cell = model?.devices.find((d) => d.device === device);
        if (cell?.selectable) run.push({ stage: s.stage, model: id, device });
        else
          skipped.push({
            stage: s.stage,
            model: id,
            device,
            reason: !cell
              ? "unsupported"
              : !cell.present
                ? "not_present"
                : !cell.installed
                  ? "not_installed"
                  : cell.status,
          });
      }
    }
  }
  return { run, skipped };
}

export function groupByStage(jobs: Job[]): [Stage, Job[]][] {
  return STAGES.map((s) => [s, jobs.filter((j) => j.stage === s)] as [Stage, Job[]]).filter(([, js]) => js.length);
}

/** Stages with models but no devices (or the reverse): they produce no jobs. */
export function incompleteStages(selection: Selection): Stage[] {
  return STAGES.filter((s) => !selection[s].models.length !== !selection[s].devices.length);
}

/** Default selection: the model in use in every stage; devices only for the LLM (all it can run on). */
export function defaultSelection(stages: StageOptions[]): Selection {
  const out = Object.fromEntries(STAGES.map((s) => [s, { models: [], devices: [] }])) as unknown as Selection;
  for (const s of stages) {
    const model = s.models.find((m) => m.id === s.current.model && m.installed);
    if (!model) continue;
    out[s.stage] = {
      models: [model.id],
      devices: s.stage === "llm" ? model.devices.filter((d) => d.selectable).map((d) => d.device) : [],
    };
  }
  return out;
}
