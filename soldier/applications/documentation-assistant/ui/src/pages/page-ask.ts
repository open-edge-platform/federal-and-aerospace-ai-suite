// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import "../components/answer-view";
import "../components/metrics-panel";
import "../components/pdf-viewer";
import type { Citation } from "../components/answer-view";
import { t, locale } from "../i18n";
import { ApiError, getJson, postSse } from "../lib/api";
import { formatDuration, splitMarkers } from "../lib/format";
import { icon } from "../lib/icons";
import { navigate } from "../lib/router";
import { pipelineState, type AppState } from "../lib/store";

/** Ask (home): question, streamed answer, cited steps, page viewer, metrics side panel. */
export class PageAsk extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    initialQuestion: { type: String },
    question: { state: true },
    asked: { state: true },
    streaming: { state: true },
    phase: { state: true },
    streamText: { state: true },
    answer: { state: true },
    errorText: { state: true },
    viewer: { state: true },
    devices: { state: true },
    models: { state: true },
    demoQuestions: { state: true },
    snippetOnly: { state: true },
    metricsOpen: { state: true },
  };
  initialQuestion = "";
  question = "";
  asked = "";
  streaming = false;
  phase = "";
  streamText = "";
  answer: any = null;
  errorText = "";
  viewer: Citation | null = null;
  snippetOnly: Citation | null = null;
  metricsOpen = false;
  devices: Record<string, string> = {};
  models: Record<string, string> = {};
  demoQuestions: any[] = [];
  private abort: AbortController | null = null;

  static styles = [
    shared,
    css`
      :host {
        height: 100%;
      }
      .split {
        display: grid;
        grid-template-columns: minmax(0, 1fr) 320px;
        height: 100%;
      }
      main {
        display: grid;
        grid-template-rows: auto minmax(0, 1fr);
        min-width: 0;
        min-height: 0;
      }
      .scroll {
        overflow: auto;
        padding: 16px 40px 28px;
        min-height: 0;
      }
      .content {
        max-width: 800px;
        margin: 0 auto;
      }
      aside {
        overflow: auto;
        overscroll-behavior: contain;
        min-width: 0;
        background: var(--surface);
        border-left: 1px solid var(--border);
      }

      .notice {
        display: flex;
        align-items: center;
        gap: 12px;
        flex-wrap: wrap;
        margin: 0 0 12px;
        padding: 8px 14px;
        font-size: 0.9rem;
        background: var(--surface);
        border: 1px solid var(--border);
        border-left: 2px solid var(--info);
        border-radius: var(--radius-sm);
      }
      .notice span {
        flex: 1 1 240px;
      }
      .q {
        font-size: 1.55rem;
        font-weight: 600;
        line-height: 1.25;
        letter-spacing: -0.015em;
        margin: 0 0 12px;
        overflow-wrap: anywhere;
      }
      .phase {
        display: flex;
        align-items: center;
        gap: 10px;
        color: var(--muted);
        font-family: var(--mono);
        font-size: 0.85rem;
        margin: 8px 0 16px;
      }
      .phase::before {
        content: "";
        width: 12px;
        height: 12px;
        border-radius: 50%;
        border: 2px solid var(--border-strong);
        border-top-color: var(--accent);
        animation: spin 0.8s linear infinite;
        flex-shrink: 0;
      }
      @keyframes spin {
        to {
          transform: rotate(360deg);
        }
      }
      .stream {
        white-space: pre-wrap;
        overflow-wrap: anywhere;
        color: var(--muted);
      }
      .stream.live::after {
        content: "";
        display: inline-block;
        width: 0.5em;
        height: 1.1em;
        margin-left: 2px;
        vertical-align: text-bottom;
        background: var(--accent);
        animation: blink 1s steps(1) infinite;
      }
      @keyframes blink {
        50% {
          opacity: 0;
        }
      }
      .marker {
        font-family: var(--mono);
        font-size: 0.78rem;
        font-weight: 500;
        color: var(--accent);
        vertical-align: super;
      }

      .demo h2 {
        margin: 0 0 6px;
        font-size: 0.85rem;
        font-weight: 500;
        font-family: var(--mono);
        color: var(--muted);
      }
      .demo .list {
        display: flex;
        flex-direction: column;
        border-top: 1px solid var(--border);
      }
      .demo button {
        justify-content: flex-start;
        text-align: left;
        font-weight: 400;
        font-size: 1rem;
        border: 0;
        border-bottom: 1px solid var(--border);
        border-radius: 0;
        background: none;
        padding: 10px 8px;
        gap: 12px;
        color: var(--text);
      }
      .demo button::before {
        content: "›";
        font-family: var(--mono);
        color: var(--accent);
      }
      .demo button:hover:not(:disabled) {
        background: var(--accent-wash);
      }

      .composer {
        padding: 24px 40px 0;
      }
      .box {
        max-width: 800px;
        margin: 0 auto;
        display: flex;
        align-items: flex-end;
        gap: 8px;
        padding: 5px 5px 5px 14px;
        background: var(--surface);
        border: 1px solid var(--border-strong);
        border-radius: var(--radius);
        transition:
          border-color 0.15s var(--ease),
          box-shadow 0.15s var(--ease);
      }
      .box:focus-within {
        border-color: var(--accent);
        box-shadow: 0 0 0 3px var(--accent-wash);
      }
      .prompt {
        font: 500 1.05rem/48px var(--mono);
        color: var(--accent);
      }
      textarea {
        flex: 1;
        display: block;
        min-width: 0;
        height: 48px;
        max-height: 168px;
        font: inherit;
        line-height: 24px;
        padding: 12px 0;
        border: 0;
        background: none;
        color: var(--text);
        resize: none;
        outline: none;
      }
      textarea::placeholder {
        color: var(--dim);
      }
      textarea:placeholder-shown {
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      textarea:focus-visible {
        outline: none;
      }
      .actions {
        display: flex;
        gap: 6px;
      }
      .actions button {
        padding: 0 16px;
      }
      kbd {
        font-family: var(--mono);
        font-size: 0.8rem;
        opacity: 0.7;
      }
      .tools {
        max-width: 800px;
        margin: 2px auto 0;
        display: flex;
        align-items: center;
        gap: 4px;
      }
      .tools .hint {
        flex: 1;
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--dim);
      }
      .tools button {
        min-height: 44px;
        font-size: 0.85rem;
      }
      .metrics-toggle,
      .drawer-head,
      .scrim {
        display: none;
      }

      @media (max-height: 800px) {
        .composer {
          padding-top: 16px;
        }
        .q {
          font-size: 1.4rem;
        }
      }
      @media (min-width: 1600px) {
        .split {
          grid-template-columns: minmax(0, 1fr) 400px;
        }
      }
      @media (max-width: 1100px) {
        .split {
          grid-template-columns: minmax(0, 1fr);
        }
        .metrics-toggle {
          display: inline-flex;
        }
        aside {
          position: fixed;
          top: 0;
          right: 0;
          bottom: 0;
          width: min(380px, 100%);
          z-index: 45;
          border-left: 1px solid var(--border-strong);
          padding: 0 0 max(12px, env(safe-area-inset-bottom));
          box-shadow: -16px 0 48px rgba(0, 0, 0, 0.5);
          transform: translateX(100%);
          visibility: hidden;
          transition:
            transform 0.2s var(--ease),
            visibility 0.2s;
        }
        aside.open {
          transform: none;
          visibility: visible;
        }
        .drawer-head {
          display: flex;
          justify-content: flex-end;
          position: sticky;
          top: 0;
          z-index: 1;
          background: var(--surface);
          padding: max(6px, env(safe-area-inset-top)) 8px 6px;
          border-bottom: 1px solid var(--border);
        }
        .scrim {
          display: block;
          position: fixed;
          inset: 0;
          z-index: 44;
          background: rgba(3, 6, 11, 0.6);
        }
      }
      @media (max-width: 700px) {
        .scroll {
          padding: 8px 12px 16px;
        }
        .composer {
          padding: 10px 8px 0;
        }
        .tools .hint {
          display: none;
        }
        .q {
          font-size: 1.25rem;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.question = this.initialQuestion || "";
    this.loadDevices();
    this.loadDemoQuestions();
    window.addEventListener("keydown", this.onEscape);
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    window.removeEventListener("keydown", this.onEscape);
  }

  private onEscape = (e: KeyboardEvent) => {
    if (e.key !== "Escape") return;
    if (this.snippetOnly) this.snippetOnly = null;
    else if (this.metricsOpen) this.metricsOpen = false;
  };

  protected appChanged(prev: AppState, next: AppState): void {
    if (prev.switch?.phase !== next.switch?.phase && next.switch?.phase === "ready") this.loadDevices();
    if (prev.demoAvailable !== next.demoAvailable) this.loadDemoQuestions();
  }

  private async loadDevices() {
    try {
      const s = await getJson("/api/v1/settings");
      this.devices = s.settings.devices;
      this.models = s.settings.models ?? {};
    } catch {
      /* the panel still renders without stage tags */
    }
  }

  private async loadDemoQuestions() {
    if (!this.app.demoAvailable) {
      this.demoQuestions = [];
      return;
    }
    try {
      this.demoQuestions = (await getJson(`/api/v1/demo/questions?language=${locale()}`)).questions;
    } catch {
      this.demoQuestions = [];
    }
  }

  private async ask() {
    const question = this.question.trim();
    if (!question || this.streaming) return;
    this.asked = question;
    this.question = "";
    this.streaming = true;
    this.answer = null;
    this.streamText = "";
    this.errorText = "";
    this.phase = t("ask.retrieving");
    this.abort = new AbortController();
    try {
      await postSse(
        "/api/v1/ask",
        { question },
        (event, data) => {
          if (event === "status") {
            this.phase =
              data.state !== "waiting_for_index"
                ? t("ask.retrieving")
                : data.eta_s > 0
                  ? t("ask.waiting_for_index", { doc: data.doc_name, eta: formatDuration(data.eta_s) })
                  : t("ask.waiting_for_index_late", { doc: data.doc_name });
          } else if (event === "token") {
            this.phase = t("ask.generating");
            this.streamText += data.text;
          } else if (event === "answer") {
            this.answer = data;
          } else if (event === "error") {
            this.errorText = data.message ?? data.code;
          }
        },
        this.abort.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        this.errorText = e instanceof ApiError ? e.message : String(e);
      }
    } finally {
      this.streaming = false;
      this.phase = "";
      this.abort = null;
    }
  }

  private onKey(e: KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      this.ask();
    }
  }

  private onInput(e: Event) {
    const el = e.target as HTMLTextAreaElement;
    this.question = el.value;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }

  private clear() {
    this.question = "";
    this.asked = "";
    this.answer = null;
    this.streamText = "";
    this.errorText = "";
    const el = this.renderRoot.querySelector("textarea");
    if (el) el.style.height = "";
  }

  private openCitation(e: CustomEvent<Citation>) {
    const c = e.detail;
    if (c.viewable && c.doc_id) this.viewer = c;
    else this.snippetOnly = c;
  }

  render() {
    const lib = this.app.library;
    const empty = lib && lib.documents === 0;
    const state = pipelineState(this.app);
    const ready = state === "ready";
    const idle = !this.asked && !this.answer && !this.streaming;
    return html`<div class="split">
      <main @open-citation=${this.openCitation}>
        <div class="composer">
          <div class="box">
            <span class="prompt" aria-hidden="true">›</span>
            <textarea
              rows="1"
              .value=${this.question}
              placeholder=${t("ask.placeholder")}
              maxlength="2000"
              @input=${this.onInput}
              @keydown=${this.onKey}
              aria-label=${t("ask.submit")}
            ></textarea>
            <div class="actions">
              ${
                this.streaming
                  ? html`<button @click=${() => this.abort?.abort()}>${icon("stop", 16)}${t("ask.stop")}</button>`
                  : html`<button class="primary" @click=${this.ask} ?disabled=${!this.question.trim() || !ready}>
                      ${t("ask.submit")} <kbd aria-hidden="true">↵</kbd>
                    </button>`
              }
            </div>
          </div>
          <div class="tools">
            <span class="hint">${t("ask.hint")}</span>
            ${!idle ? html`<button class="quiet" @click=${this.clear} ?disabled=${this.streaming}>${t("ask.clear")}</button>` : nothing}
            <button
              class="quiet metrics-toggle"
              aria-expanded=${String(this.metricsOpen)}
              aria-controls="metrics"
              @click=${() => (this.metricsOpen = !this.metricsOpen)}
            >
              ${icon("metrics", 16)}${t("metrics.show")}
            </button>
          </div>
        </div>
        <div class="scroll">
          <div class="content">
            ${
              empty
                ? html`<p class="notice">
                    <span>${t("ask.empty_library")}</span>
                    <button @click=${() => navigate("library")}>${t("ask.go_library")}</button>
                  </p>`
                : nothing
            }
            ${
              state === "switching"
                ? html`<p class="notice" role="status">
                    <span>${t("ask.switching", { phase: t(`settings.phase.${this.app.switch.phase}`) })}</span>
                  </p>`
                : !ready
                  ? html`<p class="notice"><span>${t("ask.not_ready", { state: t(`state.${state}`) })}</span></p>`
                  : nothing
            }
            ${this.app.language !== "en" ? html`<p class="notice small"><span>${t("ask.query_english")}</span></p>` : nothing}
            ${
              idle && this.demoQuestions.length
                ? html`<div class="demo">
                    <h2>${t("ask.demo_questions")}</h2>
                    <div class="list">
                      ${this.demoQuestions.slice(0, 6).map(
                        (q) =>
                          html`<button
                            ?disabled=${!ready}
                            @click=${() => {
                              this.question = q.question;
                              this.ask();
                            }}
                          >
                            ${q.question}
                          </button>`,
                      )}
                    </div>
                  </div>`
                : nothing
            }
            ${this.asked ? html`<h1 class="q">${this.asked}</h1>` : nothing}
            ${this.phase ? html`<p class="phase" role="status">${this.phase}</p>` : nothing}
            ${this.errorText ? html`<p class="error" role="alert">${t("common.error", { message: this.errorText })}</p>` : nothing}
            <div class="answer" ?hidden=${!this.answer && !this.streamText}>
              ${
                this.answer
                  ? html`<answer-view .answer=${this.answer}></answer-view>`
                  : html`<div class="stream ${this.streaming ? "live" : ""}">
                      ${splitMarkers(this.streamText).map((p) =>
                        p.marker ? html`<span class="marker">${p.marker}</span>` : p.text,
                      )}
                    </div>`
              }
            </div>
          </div>
        </div>
      </main>
      ${this.metricsOpen ? html`<div class="scrim" @click=${() => (this.metricsOpen = false)}></div>` : nothing}
      <aside id="metrics" class=${this.metricsOpen ? "open" : ""}>
        <div class="drawer-head">
          <button class="quiet" @click=${() => (this.metricsOpen = false)}>
            ${icon("close", 16)}${t("metrics.hide")}
          </button>
        </div>
        <metrics-panel
          .devices=${this.devices}
          .models=${this.models}
          activeStage=${this.streaming ? "llm" : lib?.indexing ? "embedding" : ""}
        ></metrics-panel>
      </aside>
      ${
        this.viewer
          ? html`<pdf-viewer
              docId=${this.viewer.doc_id!}
              docName=${this.viewer.doc_name}
              page=${this.viewer.page ?? 1}
              snippet=${this.viewer.snippet}
              @close=${() => (this.viewer = null)}
            ></pdf-viewer>`
          : nothing
      }
      ${
        this.snippetOnly
          ? html`<div
              class="backdrop"
              @click=${(e: Event) => {
                if (e.target === e.currentTarget) this.snippetOnly = null;
              }}
            >
              <div class="dialog" role="dialog" aria-modal="true">
                <p>
                  <span class="badge info">${this.snippetOnly.id}</span> <strong>${this.snippetOnly.doc_name}</strong>
                </p>
                <p class="muted small">${t("ask.not_viewable")}</p>
                <p>${this.snippetOnly.snippet}</p>
                <div class="row">
                  <button class="primary" @click=${() => (this.snippetOnly = null)}>${t("viewer.close")}</button>
                </div>
              </div>
            </div>`
          : nothing
      }
    </div>`;
  }
}
customElements.define("page-ask", PageAsk);
