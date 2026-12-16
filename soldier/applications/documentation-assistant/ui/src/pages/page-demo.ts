// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import { t, locale } from "../i18n";
import { getJson, sendJson } from "../lib/api";
import { formatBytes } from "../lib/format";
import { icon } from "../lib/icons";
import { navigate } from "../lib/router";

/** Demo: load the FAA handbooks prepared by `make demo-prereq` and run scripted questions. */
export class PageDemo extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    status: { state: true },
    questions: { state: true },
    results: { state: true },
    busy: { state: true },
    errorText: { state: true },
  };
  status: any = null;
  questions: any[] = [];
  results: any[] = [];
  busy = false;
  errorText = "";

  static styles = [
    shared,
    css`
      .docs {
        list-style: none;
        padding: 0;
        margin: 0 0 16px;
        border-top: 1px solid var(--border);
      }
      .docs li {
        display: flex;
        flex-wrap: wrap;
        gap: 4px 12px;
        align-items: center;
        padding: 10px 0;
        border-bottom: 1px solid var(--border);
      }
      .docs .t {
        flex: 1 1 240px;
        font-weight: 500;
      }
      .docs .m {
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--muted);
      }
      .corpora {
        display: flex;
        gap: 12px;
        flex-wrap: wrap;
        margin: 12px 0;
      }
      .results {
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--muted);
        padding-left: 1.2em;
      }
      .list {
        border-top: 1px solid var(--border);
      }
      .q {
        display: flex;
        flex-wrap: wrap;
        gap: 8px 12px;
        align-items: center;
        justify-content: space-between;
        padding: 6px 0;
        border-bottom: 1px solid var(--border);
      }
      .q span {
        flex: 1 1 240px;
        min-width: 0;
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
  }

  private async load() {
    try {
      this.status = await getJson("/api/v1/demo");
      this.questions = (await getJson(`/api/v1/demo/questions?language=${locale()}`)).questions;
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private async loadCorpus(corpus: string) {
    this.busy = true;
    this.errorText = "";
    try {
      this.results = (await sendJson("POST", "/api/v1/demo/load", { corpus })).results;
      await this.load();
    } catch (e) {
      this.errorText = (e as Error).message;
    } finally {
      this.busy = false;
    }
  }

  render() {
    const s = this.status;
    if (!s)
      return html`<h1>${t("demo.title")}</h1>
        <p class="muted">${this.errorText || t("common.loading")}</p>`;
    if (!s.available)
      return html`<h1>${t("demo.title")}</h1>
        <p>${t("demo.not_prepared")}</p>`;
    return html`
      <h1>${t("demo.title")}</h1>
      <p class="small muted">${t("demo.license")}</p>
      <ul class="docs">
        ${s.documents.map(
          (d: any) =>
            html`<li>
              <span class="t">${d.title}</span> <span class="m">${d.pages} p.</span
              ><span class="m">${formatBytes(d.bytes)}</span>
              ${d.loaded ? html`<span class="badge ok">${t("demo.loaded")}</span>` : d.present ? html`<span class="badge">${t("demo.present")}</span>` : nothing}
            </li>`,
        )}
      </ul>
      <div class="corpora">
        ${Object.entries(s.corpora).map(
          ([name, ids]) =>
            html` <button class="primary" ?disabled=${this.busy} @click=${() => this.loadCorpus(name)}>
              ${t("demo.load", { corpus: name })} <span class="mono">(${(ids as string[]).length})</span>
            </button>`,
        )}
      </div>
      ${
        this.results.length
          ? html`<ul class="results">
              ${this.results.map((r) => html`<li>${r.id}: ${t(`demo.result.${r.status}`)}</li>`)}
            </ul>`
          : nothing
      }
      ${this.errorText ? html`<p class="error">${t("common.error", { message: this.errorText })}</p>` : nothing}
      <h2>${t("demo.questions")}</h2>
      <div class="list">
        ${this.questions.map(
          (q) =>
            html`<div class="q">
              <span>${q.question}</span>
              <button class="quiet" @click=${() => navigate("ask", { q: q.question })}>
                ${t("demo.ask")}${icon("next", 16)}
              </button>
            </div>`,
        )}
      </div>
    `;
  }
}
customElements.define("page-demo", PageDemo);
