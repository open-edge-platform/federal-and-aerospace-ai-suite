// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";
import {
  bestValue,
  chartRows,
  defaultSelection,
  fmtMetric,
  groupByStage,
  incompleteStages,
  planJobs,
  type Job,
  type StageOptions,
} from "../src/lib/bench";

const job = (
  device: string,
  metrics: Record<string, number | null>,
  status = "ok",
  stage: Job["stage"] = "llm",
): Job => ({ idx: 0, stage, model: "google/gemma-4-E2B-it", device, status, error: null, metrics });

describe("bench helpers", () => {
  it("picks the best value by direction and ignores ties, failures and undirected metrics", () => {
    const jobs = [
      job("CPU", { ttft_p50_ms: 900, tokens_per_s_mean: 12, samples: 5 }),
      job("GPU", { ttft_p50_ms: 300, tokens_per_s_mean: 30, samples: 5 }),
      job("NPU", { ttft_p50_ms: 100, tokens_per_s_mean: 99 }, "failed"),
    ];
    expect(bestValue(jobs, "ttft_p50_ms")).toBe(300);
    expect(bestValue(jobs, "tokens_per_s_mean")).toBe(30);
    expect(bestValue(jobs, "samples")).toBeNull();
    expect(bestValue([jobs[0], { ...jobs[1], metrics: { ttft_p50_ms: 900 } }], "ttft_p50_ms")).toBeNull();
  });

  it("scales bars to the largest value and marks the best one", () => {
    const rows = chartRows(
      [
        job("CPU", { tokens_per_s_mean: 10 }),
        job("GPU", { tokens_per_s_mean: 40 }),
        job("NPU", { tokens_per_s_mean: null }),
      ],
      "tokens_per_s_mean",
    );
    expect(rows.map((r) => [r.device, r.fraction, r.best, r.text])).toEqual([
      ["CPU", 0.25, false, "10.0"],
      ["GPU", 1, true, "40.0"],
    ]);
    expect(rows[0].model).toBe("gemma-4-E2B-it");
  });

  it("formats with the metric's digits and a dash for missing values", () => {
    expect(fmtMetric("ttft_p50_ms", 1234.4)).toBe("1,234");
    expect(fmtMetric("npu_power_w", 1.5)).toBe("1.50");
    expect(fmtMetric("load_s", null)).toBe("–");
  });

  it("plans runnable and unavailable combinations like the backend", () => {
    const stages: StageOptions[] = [
      {
        stage: "llm",
        current: { model: "m", device: "GPU" },
        models: [
          {
            id: "m",
            installed: true,
            devices: [
              { device: "CPU", selectable: true, present: true, installed: true, status: "expected" },
              { device: "NPU", selectable: false, present: true, installed: false, status: "expected" },
              { device: "GPU", selectable: false, present: false, installed: true, status: "expected" },
            ],
          },
        ],
      },
    ];
    const plan = planJobs(stages, {
      llm: { models: ["m"], devices: ["CPU", "NPU", "GPU"] },
      embedding: { models: [], devices: [] },
      reranker: { models: [], devices: ["CPU"] },
    });
    expect(plan.run).toEqual([{ stage: "llm", model: "m", device: "CPU" }]);
    expect(plan.skipped.map((s) => s.reason)).toEqual(["not_installed", "not_present"]);
  });

  it("groups jobs by stage in pipeline order", () => {
    const groups = groupByStage([job("CPU", {}, "ok", "reranker"), job("CPU", {}, "ok", "llm")]);
    expect(groups.map(([s]) => s)).toEqual(["llm", "reranker"]);
  });

  it("preselects the model in use in every stage, so picking devices alone measures the stage", () => {
    const cell = (device: string, selectable = true) => ({
      device,
      selectable,
      present: true,
      installed: true,
      status: "expected",
    });
    const stage = (s: StageOptions["stage"], id: string): StageOptions => ({
      stage: s,
      current: { model: id, device: "CPU" },
      models: [{ id, installed: true, devices: [cell("CPU"), cell("GPU"), cell("NPU", false)] }],
    });
    const sel = defaultSelection([stage("llm", "l"), stage("embedding", "e"), stage("reranker", "r")]);
    expect(sel.llm).toEqual({ models: ["l"], devices: ["CPU", "GPU"] });
    expect(sel.embedding).toEqual({ models: ["e"], devices: [] });
    expect(incompleteStages(sel)).toEqual(["embedding", "reranker"]);
    expect(
      incompleteStages({
        ...sel,
        embedding: { models: ["e"], devices: ["CPU"] },
        reranker: { models: [], devices: [] },
      }),
    ).toEqual([]);
    expect(incompleteStages({ ...sel, reranker: { models: [], devices: ["GPU"] } })).toContain("reranker");
  });
});
