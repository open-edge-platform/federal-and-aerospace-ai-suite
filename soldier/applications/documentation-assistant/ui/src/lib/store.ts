// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { getJson } from "./api";

/** App-wide live state fed by GET /api/v1/status and the /api/v1/events stream. */
export interface AppState {
  connected: boolean;
  chatqna: string; // starting | ready | switching | benchmarking | down
  switch: {
    phase: string;
    error: string | null;
    started_at?: number | null;
    finished_at?: number | null;
    load_s?: number;
  };
  library: any | null;
  ephemeral: boolean;
  language: string;
  demoAvailable: boolean;
  version: string;
  /** Latest run pushed by the `benchmark` event (the active one while a benchmark runs). */
  benchmark?: any | null;
}

type Listener = (state: AppState) => void;
type DocListener = (doc: any) => void;

/** Switch phases during which /ask answers 409 (mirrors Switcher.busy in the backend). */
export const SWITCH_BUSY = [
  "validating",
  "writing_config",
  "restarting",
  "loading_models",
  "reindexing",
  "reverting",
  "benchmarking",
];

/** chatqna state as the user sees it: "switching" for the whole settings switch, re-indexing included. */
export function pipelineState(s: AppState): string {
  if (s.chatqna === "benchmarking" || s.switch?.phase === "benchmarking") return "benchmarking";
  return SWITCH_BUSY.includes(s.switch?.phase) ? "switching" : s.chatqna;
}

class Store {
  state: AppState = {
    connected: false,
    chatqna: "starting",
    switch: { phase: "idle", error: null },
    library: null,
    ephemeral: false,
    language: "en",
    demoAvailable: false,
    version: "",
  };
  private listeners = new Set<Listener>();
  private docListeners = new Set<DocListener>();
  private source: EventSource | null = null;
  private retry = 0;

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    fn(this.state);
    return () => this.listeners.delete(fn);
  }

  onDocument(fn: DocListener): () => void {
    this.docListeners.add(fn);
    return () => this.docListeners.delete(fn);
  }

  set(patch: Partial<AppState>): void {
    this.state = { ...this.state, ...patch };
    for (const fn of this.listeners) fn(this.state);
  }

  async refresh(): Promise<void> {
    try {
      const s = await getJson("/api/v1/status");
      this.set({
        connected: true,
        chatqna: s.chatqna,
        switch: s.switch,
        library: s.library,
        ephemeral: s.ephemeral,
        language: s.language,
        demoAvailable: s.demo_available,
        version: s.version,
      });
    } catch {
      this.set({ connected: false });
    }
  }

  connect(): void {
    this.source?.close();
    const es = new EventSource("/api/v1/events");
    this.source = es;
    es.addEventListener("open", () => {
      this.retry = 0;
      this.refresh();
    });
    es.addEventListener("status", (e) =>
      this.set({ connected: true, chatqna: JSON.parse((e as MessageEvent).data).chatqna }),
    );
    es.addEventListener("switch", (e) => this.set({ switch: JSON.parse((e as MessageEvent).data) }));
    es.addEventListener("library", (e) => this.set({ library: JSON.parse((e as MessageEvent).data) }));
    es.addEventListener("benchmark", (e) => {
      const run = JSON.parse((e as MessageEvent).data);
      this.set({ benchmark: run?.id ? run : null });
    });
    es.addEventListener("document", (e) => {
      const doc = JSON.parse((e as MessageEvent).data);
      for (const fn of this.docListeners) fn(doc);
    });
    es.addEventListener("error", () => {
      es.close();
      this.set({ connected: false });
      const delay = Math.min(10000, 1000 * 2 ** this.retry++);
      setTimeout(() => this.connect(), delay);
    });
  }
}

export const store = new Store();
