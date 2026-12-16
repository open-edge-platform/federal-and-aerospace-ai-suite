// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";
import { pipelineState, type AppState } from "../src/lib/store";

const base: AppState = {
  connected: true,
  chatqna: "ready",
  switch: { phase: "idle", error: null },
  library: null,
  ephemeral: false,
  language: "en",
  demoAvailable: false,
  version: "",
};

describe("pipelineState", () => {
  it("reports switching for the whole switch, re-indexing included", () => {
    for (const phase of ["validating", "loading_models", "reindexing", "reverting"]) {
      expect(pipelineState({ ...base, switch: { phase, error: null } })).toBe("switching");
    }
  });

  it("follows chatqna once the switch is done", () => {
    for (const phase of ["idle", "ready", "reverted", "failed"]) {
      expect(pipelineState({ ...base, switch: { phase, error: null } })).toBe("ready");
    }
    expect(pipelineState({ ...base, chatqna: "down" })).toBe("down");
  });

  it("reports benchmarking for the whole run, model restarts included", () => {
    for (const phase of ["benchmarking", "restarting", "loading_models"]) {
      expect(pipelineState({ ...base, chatqna: "benchmarking", switch: { phase, error: null } })).toBe("benchmarking");
    }
  });
});
