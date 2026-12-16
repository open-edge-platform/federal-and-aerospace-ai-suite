// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import { t } from "../i18n";
import { getJson } from "../lib/api";
import { icon, type IconName } from "../lib/icons";

const ICON: Record<string, IconName> = { ok: "check", warn: "warn", fail: "fail", info: "info" };

/** Prerequisites: host report from `make check` plus live container checks, with Re-run. */
export class PagePrereq extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    report: { state: true },
    loading: { state: true },
    errorText: { state: true },
  };
  report: any = null;
  loading = false;
  errorText = "";

  static styles = [
    shared,
    css`
      .head {
        justify-content: space-between;
      }
      .head h1 {
        margin: 0;
      }
      ul {
        list-style: none;
        padding: 0;
        margin: 0;
        border-top: 1px solid var(--border);
      }
      li {
        display: grid;
        grid-template-columns: 32px 1fr;
        gap: 10px;
        padding: 10px 0;
        border-bottom: 1px solid var(--border);
        align-items: start;
      }
      .icon-box {
        width: 28px;
        height: 28px;
        border-radius: var(--radius-sm);
        display: grid;
        place-items: center;
        border: 1px solid var(--border-strong);
        color: var(--muted);
      }
      .icon-box.ok {
        color: var(--ok);
        border-color: rgba(61, 220, 151, 0.35);
      }
      .icon-box.warn {
        color: var(--warn);
        border-color: rgba(242, 181, 68, 0.35);
      }
      .icon-box.fail {
        color: var(--fail);
        border-color: rgba(255, 107, 107, 0.4);
      }
      .icon-box.info {
        color: var(--accent);
        border-color: rgba(60, 198, 255, 0.35);
      }
      .title {
        font-weight: 500;
      }
      .detail {
        color: var(--muted);
        font-family: var(--mono);
        font-size: 0.8rem;
        overflow-wrap: anywhere;
      }
      .fix {
        font-size: 0.88rem;
        margin-top: 4px;
      }
      .summary {
        display: flex;
        align-items: center;
        gap: 10px;
        font-weight: 500;
        margin: 16px 0 8px;
        padding: 10px 14px;
        border-radius: var(--radius-sm);
        background: var(--surface);
        border: 1px solid var(--border);
      }
      .summary.ok {
        color: var(--ok);
      }
      .summary.fail {
        color: var(--fail);
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.run();
  }

  private async run() {
    this.loading = true;
    this.errorText = "";
    try {
      this.report = await getJson("/api/v1/prereq");
    } catch (e) {
      this.errorText = (e as Error).message;
    } finally {
      this.loading = false;
    }
  }

  render() {
    const r = this.report;
    const groups = ["host", "container"].map((ctx) => ({
      ctx,
      checks: (r?.checks ?? []).filter((c: any) => c.context === ctx),
    }));
    return html`
      <div class="row head">
        <h1>${t("prereq.title")}</h1>
        <button class="primary" ?disabled=${this.loading} @click=${this.run}>
          ${this.loading ? t("common.loading") : t("prereq.rerun")}
        </button>
      </div>
      ${this.errorText ? html`<p class="error">${t("common.error", { message: this.errorText })}</p>` : nothing}
      ${
        r
          ? html`<p class="summary ${r.ok ? "ok" : "fail"}">
              ${icon(r.ok ? "check" : "fail", 18)}
              ${r.ok ? t("prereq.ok") : t("prereq.missing", { list: r.blocking_failures.join(", ") })}
            </p>`
          : nothing
      }
      ${groups
        .filter((g) => g.checks.length)
        .map(
          (g) =>
            html` <h2>${t(`prereq.context.${g.ctx}`)}</h2>
              <ul>
                ${g.checks.map(
                  (c: any) =>
                    html`<li>
                      <span class="icon-box ${c.status}" role="img" aria-label=${c.status}
                        >${icon(ICON[c.status] ?? "info", 16)}</span
                      >
                      <div>
                        <div class="title">${c.title}</div>
                        <div class="detail">${c.detail}</div>
                        ${c.fix && (c.status === "fail" || c.status === "warn") ? html`<div class="fix">${t("prereq.fix")}: <code>${c.fix}</code></div>` : nothing}
                      </div>
                    </li>`,
                )}
              </ul>`,
        )}
    `;
  }
}
customElements.define("page-prereq", PagePrereq);
