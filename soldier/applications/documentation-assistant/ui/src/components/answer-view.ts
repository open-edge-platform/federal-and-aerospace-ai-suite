// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "./base";
import { t } from "../i18n";
import { formatDuration, pageRef } from "../lib/format";

/** Refusals whose localized summary from the backend is the headline. */
const OWN_SUMMARY = ["no_documents", "not_a_question"];

export interface Citation {
  id: string;
  doc_id: string | null;
  doc_name: string;
  page: number | null;
  page_label?: string | null;
  snippet: string;
  relevance_score?: number | null;
  viewable: boolean;
}

/** Renders the structured answer: numbered steps with citation chips, or a refusal. */
export class AnswerView extends BaseElement {
  static properties = { ...BaseElement.properties, answer: { type: Object } };
  answer: any = null;

  static styles = [
    shared,
    css`
      .summary {
        white-space: pre-wrap;
        font-size: 1.05rem;
        color: var(--muted);
        margin: 0 0 20px;
        max-width: 68ch;
      }
      ol {
        list-style: none;
        margin: 0;
        padding: 0;
        counter-reset: step;
        border-top: 1px solid var(--border);
      }
      li {
        counter-increment: step;
        display: grid;
        grid-template-columns: 44px minmax(0, 1fr);
        padding: 14px 0 12px;
        border-bottom: 1px solid var(--border);
      }
      li::before {
        content: counter(step, decimal-leading-zero);
        font: 500 0.85rem/1.9 var(--mono);
        color: var(--dim);
      }
      li .text {
        margin: 0 0 8px;
        max-width: 68ch;
      }
      li.warning {
        box-shadow: inset 2px 0 0 var(--warn);
        background: linear-gradient(90deg, var(--warning-bg), transparent 75%);
      }
      li.warning::before {
        color: var(--warn);
        padding-left: 12px;
      }
      .cites {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
      }
      .chip {
        min-height: 36px;
        min-width: 0;
        padding: 0 10px;
        gap: 8px;
        border-radius: var(--radius-sm);
        font: 400 0.8rem var(--mono);
        border: 1px solid var(--border-strong);
        color: var(--text);
        background: var(--surface);
      }
      .chip:hover:not(:disabled) {
        border-color: var(--accent);
      }
      .chip.short {
        min-height: 29px;
        min-width: 35px;
        padding: 0 6px;
        margin-left: 6px;
        justify-content: center;
        vertical-align: middle;
        position: relative;
      }
      /* keeps a larger touch area around the compact chip */
      .chip.short::after {
        content: "";
        position: absolute;
        inset: -4px;
      }
      .chip .id {
        color: var(--accent);
        font-weight: 500;
      }
      .chip .doc {
        max-width: 28ch;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .chip .pg {
        color: var(--muted);
        white-space: nowrap;
      }
      .refusal {
        border-left: 2px solid var(--warn);
        padding: 4px 0 4px 16px;
      }
      h3 {
        font: 500 0.8rem var(--mono);
        color: var(--muted);
        margin: 20px 0 8px;
      }
      .refusal h3.head {
        font: 600 1.1rem var(--sans);
        color: var(--text);
        margin: 0 0 4px;
      }
      .uncited {
        color: var(--warn);
      }
      .trace {
        display: flex;
        flex-wrap: wrap;
        gap: 4px 20px;
        margin-top: 18px;
        font: 400 0.82rem var(--mono);
        color: var(--dim);
      }
      .trace span:first-child {
        color: var(--muted);
      }
      @media (max-width: 700px) {
        li {
          grid-template-columns: 36px minmax(0, 1fr);
        }
        .chip .doc {
          max-width: 18ch;
        }
      }
    `,
  ];

  private chip(c: Citation, short = false) {
    const doc = c.doc_name.replace(/\.(pdf|docx|txt)$/i, "");
    const page = pageRef(c.page, c.page_label);
    // Chips are at least 36 px high inside a 48 px row; the step text keeps the full target size.
    return html`<button
      class=${short ? "chip short" : "chip"}
      title=${short ? `${doc} ${page}\n${c.snippet}`.trim() : c.snippet}
      aria-label=${`${c.id}: ${doc} ${page}`.trim()}
      @click=${() => this.dispatchEvent(new CustomEvent("open-citation", { detail: c, bubbles: true, composed: true }))}
    >
      <span class="id">${c.id}</span
      >${short ? nothing : html`<span class="doc">${doc}</span>${page ? html`<span class="pg">${page}</span>` : nothing}`}
    </button>`;
  }

  render() {
    const a = this.answer;
    if (!a) return nothing;
    const byId = new Map<string, Citation>((a.citations ?? []).map((c: Citation) => [c.id, c]));
    if (!a.grounded) {
      return html`<div class="refusal">
          <h3 class="head">${OWN_SUMMARY.includes(a.refusal_reason) ? a.summary : t("ask.not_found")}</h3>
          ${
            a.refusal_reason && a.refusal_reason !== "no_documents"
              ? html`<p class="muted">${t(`ask.reason.${a.refusal_reason}`)}</p>`
              : nothing
          }
          ${
            a.suggestions?.length
              ? html`<h3>${t("ask.closest_pages")}</h3>
                  <div class="cites">${a.suggestions.slice(0, 5).map((c: Citation) => this.chip(c))}</div>`
              : nothing
          }
        </div>
        ${this.metrics(a)}`;
    }
    return html`
      ${a.summary ? html`<p class="summary">${a.summary.replace(/\s*\[S\d+\]/g, "")}</p>` : nothing}
      ${
        a.steps?.length
          ? html`<ol aria-label=${t("ask.steps")}>
              ${a.steps.map(
                (s: any) =>
                  html`<li class=${s.warning ? "warning" : ""}>
                    <div>
                      <p class="text">
                        ${s.text}${s.citations.map((id: string) => (byId.has(id) ? this.chip(byId.get(id)!, true) : nothing))}
                      </p>
                    </div>
                  </li>`,
              )}
            </ol>`
          : nothing
      }
      ${a.uncited_steps?.length ? html`<p class="small uncited">${t("ask.uncited")}</p>` : nothing}
      <h3>${t("ask.sources")}</h3>
      <div class="cites">${(a.citations ?? []).map((c: Citation) => this.chip(c))}</div>
      ${this.metrics(a)}
    `;
  }

  private metrics(a: any) {
    const m = a.metrics ?? {};
    if (m.e2e_ms == null) return nothing;
    const text = t("ask.metrics", {
      ttft: m.ttft_ms != null ? `${Math.round(m.ttft_ms)} ms` : "–",
      tps: m.tokens_per_s ?? "–",
      tokens: m.completion_tokens ?? "–",
      method: m.token_count_method === "tokenizer" ? t("ask.exact") : t("ask.estimate"),
      e2e: formatDuration(m.e2e_ms / 1000),
      device: m.devices?.llm ?? "–",
    });
    return html`<p class="trace">${text.split(" · ").map((part) => html`<span>${part}</span>`)}</p>`;
  }
}
customElements.define("answer-view", AnswerView);
