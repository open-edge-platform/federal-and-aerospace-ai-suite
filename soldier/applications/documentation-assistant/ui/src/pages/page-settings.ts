// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import { t, setLocale } from "../i18n";
import { ApiError, getJson, sendJson } from "../lib/api";
import { SWITCH_BUSY as BUSY, type AppState } from "../lib/store";

const LIMIT_KEYS = [
  "max_file_mb",
  "max_pages_per_document",
  "max_documents",
  "max_total_pages",
  "max_files_per_request",
];
const DISMISSED_KEY = "doc-assistant.switch-dismissed";

/** Settings: pipeline table (stage → model card → device), language, limits; Apply = switch. */
export class PageSettings extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    data: { state: true },
    draft: { state: true },
    message: { state: true },
    errorText: { state: true },
  };
  data: any = null;
  draft: any = null;
  message = "";
  errorText = "";

  static styles = [
    shared,
    css`
      .card-text {
        font-size: 0.82rem;
        color: var(--muted);
        margin-top: 6px;
        max-width: 60ch;
      }
      .devices {
        display: flex;
        gap: 6px;
        flex-wrap: wrap;
      }
      .devices > div {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 2px;
        flex: 1 1 0;
        min-width: 5rem;
        max-width: 7.5rem;
      }
      .devices button {
        width: 100%;
        font-family: var(--mono);
        font-size: 0.85rem;
      }
      .devices button[aria-pressed="true"] {
        background: var(--accent-wash);
        color: var(--accent);
        border-color: var(--accent);
      }
      .reason {
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--dim);
      }
      table.pipeline td:first-child {
        font-weight: 500;
      }
      table.pipeline select {
        font-family: var(--mono);
        font-size: 0.85rem;
      }
      .grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr));
        gap: 16px;
      }
      label.field {
        display: flex;
        flex-direction: column;
        gap: 6px;
        font-size: 0.88rem;
        color: var(--muted);
        min-width: 0;
      }
      label.field select,
      label.field input {
        color: var(--text);
      }
      .footer {
        position: sticky;
        bottom: 0;
        background: var(--bg);
        padding: 12px 0;
        display: flex;
        gap: 12px;
        align-items: center;
        flex-wrap: wrap;
        border-top: 1px solid var(--border-strong);
        box-shadow: 0 16px 0 0 var(--bg);
        margin-top: 24px;
      }
      select {
        max-width: 100%;
      }
      .phase {
        font-family: var(--mono);
        font-size: 0.85rem;
        color: var(--accent);
      }
      .history td {
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--muted);
      }
      @media (max-width: 700px) {
        table.pipeline thead {
          display: none;
        }
        table.pipeline,
        table.pipeline tbody,
        table.pipeline tr,
        table.pipeline td {
          display: block;
          width: 100%;
        }
        table.pipeline tr {
          border: 1px solid var(--border);
          border-radius: var(--radius);
          background: var(--surface);
          padding: 8px 12px;
          margin-bottom: 10px;
        }
        table.pipeline td {
          border: 0;
          padding: 4px 0;
        }
        table.pipeline td[data-label]::before {
          content: attr(data-label);
          display: block;
          color: var(--muted);
          font-family: var(--mono);
          font-size: 0.82rem;
          margin-bottom: 2px;
        }
        table.pipeline select {
          width: 100%;
        }
        .footer {
          padding-bottom: max(12px, env(safe-area-inset-bottom));
        }
        .footer button {
          flex: 1 1 auto;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
  }

  protected appChanged(prev: AppState, next: AppState): void {
    const was = prev.switch?.phase;
    const now = next.switch?.phase;
    if (was !== now && (now === "ready" || now === "reverted" || now === "failed")) this.load();
  }

  private async load() {
    try {
      this.data = await getJson("/api/v1/settings");
      this.draft = structuredClone(this.data.settings);
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private get dirty(): boolean {
    return !!this.data && JSON.stringify(this.draft) !== JSON.stringify(this.data.settings);
  }

  private get needsRestart(): boolean {
    if (!this.data) return false;
    return (this.data.restart_keys as string[]).some(
      (k) => JSON.stringify(this.draft[k]) !== JSON.stringify(this.data.settings[k]),
    );
  }

  private set(path: string[], value: unknown) {
    const next = structuredClone(this.draft);
    let obj = next;
    for (const key of path.slice(0, -1)) obj = obj[key];
    obj[path[path.length - 1]] = value;
    this.draft = next;
    this.message = "";
  }

  private async apply() {
    this.errorText = "";
    this.message = "";
    try {
      const res = await sendJson("PUT", "/api/v1/settings", this.draft);
      if (this.draft.language !== this.data.settings.language) setLocale(this.draft.language);
      if (!res.restart) {
        this.message = t("settings.saved");
        await this.load();
      }
    } catch (e) {
      this.errorText = e instanceof ApiError ? `${e.message} (${e.code})` : String(e);
    }
  }

  private phaseText(): string {
    const s = this.app.switch;
    if (!s || s.phase === "idle" || this.dismissed) return "";
    return t(`settings.phase.${s.phase}`, { s: s.load_s ?? "–", error: s.error ?? "" });
  }

  private get dismissed(): boolean {
    const s = this.app.switch;
    return !!s?.finished_at && sessionStorage.getItem(DISMISSED_KEY) === String(s.finished_at);
  }

  private dismiss() {
    sessionStorage.setItem(DISMISSED_KEY, String(this.app.switch.finished_at));
    this.requestUpdate();
  }

  render() {
    if (!this.data || !this.draft) {
      return html`<h1>${t("settings.title")}</h1>
        ${
          this.errorText
            ? html`<p class="error">${t("common.error", { message: this.errorText })}</p>`
            : html`<p class="muted">${t("common.loading")}</p>`
        }`;
    }
    const busy = BUSY.includes(this.app.switch?.phase);
    const llm = this.data.pipeline
      .find((r: any) => r.stage === "llm")
      ?.options.find((o: any) => o.id === this.draft.models.llm);
    const languageLimited = llm?.languages && !llm.languages.includes(this.draft.language);
    return html`
      <h1>${t("settings.title")}</h1>
      <h2>${t("settings.pipeline")}</h2>
      <table class="pipeline">
        <thead>
          <tr>
            <th>${t("settings.stage")}</th>
            <th>${t("settings.model")}</th>
            <th>${t("settings.device")}</th>
          </tr>
        </thead>
        <tbody>
          ${this.data.pipeline.map((row: any) => {
            const model = row.options.find((o: any) => o.id === this.draft.models[row.stage]) ?? row.options[0];
            return html`<tr>
              <td>${t(`settings.stage.${row.stage}`)}</td>
              <td data-label=${t("settings.model")}>
                <select
                  ?disabled=${busy || row.options.length < 2}
                  .value=${this.draft.models[row.stage]}
                  @change=${(e: Event) => this.set(["models", row.stage], (e.target as HTMLSelectElement).value)}
                >
                  ${row.options.map(
                    (o: any) =>
                      html`<option
                        value=${o.id}
                        ?selected=${o.id === this.draft.models[row.stage]}
                        ?disabled=${o.installed === false}
                      >
                        ${o.id}${o.installed === false ? ` (${t("settings.not_installed")})` : ""}
                      </option>`,
                  )}
                </select>
                <div class="card-text">${model.card} · ${model.license}</div>
                ${model.installed === false ? html`<div class="card-text" style="color:var(--warn)">${t("settings.not_installed_hint", { model: model.id })}</div>` : nothing}
              </td>
              <td data-label=${t("settings.device")}>
                <div class="devices">
                  ${model.devices.map(
                    (d: any) =>
                      html` <div>
                        <button
                          aria-pressed=${String(this.draft.devices[row.stage] === d.device)}
                          ?disabled=${busy || !d.selectable}
                          @click=${() => this.set(["devices", row.stage], d.device)}
                        >
                          ${d.device}
                        </button>
                        <div class="reason">
                          ${
                            !d.present
                              ? t("settings.not_present")
                              : model.installed === false || d.installed === false
                                ? t("settings.not_installed")
                                : d.status === "expected"
                                  ? nothing
                                  : t(`settings.placement.${d.status}`)
                          }
                        </div>
                      </div>`,
                  )}
                </div>
              </td>
            </tr>`;
          })}
        </tbody>
      </table>

      <h2>${t("settings.answers")}</h2>
      <div class="grid">
        <label class="field"
          >${t("settings.language")}
          <select
            ?disabled=${busy}
            @change=${(e: Event) => this.set(["language"], (e.target as HTMLSelectElement).value)}
          >
            ${this.data.languages.map((l: string) => html`<option value=${l} ?selected=${l === this.draft.language}>${l === "en" ? "English" : "Polski"}</option>`)}
          </select>
          ${languageLimited ? html`<span class="small" style="color:var(--warn)">${t("settings.language_limited", { model: llm.id })}</span>` : nothing}
        </label>
        <label class="field"
          >${t("settings.max_tokens")}
          <input
            type="number"
            min="64"
            max="4096"
            step="64"
            .value=${String(this.draft.max_tokens)}
            ?disabled=${busy}
            @change=${(e: Event) => this.set(["max_tokens"], Number((e.target as HTMLInputElement).value))}
          />
        </label>
        <label class="field"
          >${t("settings.min_relevance")}
          <input
            type="number"
            min="0"
            max="1"
            step="0.01"
            .value=${String(this.draft.min_relevance)}
            ?disabled=${busy}
            @change=${(e: Event) => this.set(["min_relevance"], Number((e.target as HTMLInputElement).value))}
          />
        </label>
      </div>

      <h2>${t("settings.limits")}</h2>
      <div class="grid">
        ${LIMIT_KEYS.map(
          (k) =>
            html` <label class="field"
              >${t(`settings.limit.${k}`)}
              <input
                type="number"
                min="1"
                .value=${this.draft.limits[k] == null ? "" : String(this.draft.limits[k])}
                placeholder=${k === "max_total_pages" ? String(this.data.limits.max_total_pages) : ""}
                ?disabled=${busy}
                @change=${(e: Event) => {
                  const v = (e.target as HTMLInputElement).value;
                  this.set(["limits", k], v === "" ? null : Number(v));
                }}
              />
            </label>`,
        )}
      </div>

      <h2>${t("settings.storage")}</h2>
      <p class="small">${this.app.ephemeral ? t("settings.ephemeral_on") : t("settings.ephemeral_off")}</p>

      ${
        this.data.history?.length
          ? html`<h2>${t("settings.history")}</h2>
              <div class="table-scroll history">
                <table>
                  <tbody>
                    ${this.data.history
                      .slice(-5)
                      .reverse()
                      .map(
                        (h: any) =>
                          html`<tr>
                            <td class="small">${new Date(h.ts * 1000).toLocaleString()}</td>
                            <td class="small">
                              ${h.models.llm.split("/").pop()} · LLM ${h.devices.llm} · emb ${h.devices.embedding} · rr
                              ${h.devices.reranker} · ${h.language}
                            </td>
                            <td>
                              <span class="badge ${h.ok ? "ok" : "fail"}"
                                >${h.ok ? t("settings.history.ready_in", { s: h.load_s ?? "–" }) : "failed"}</span
                              >
                            </td>
                          </tr>`,
                      )}
                  </tbody>
                </table>
              </div>`
          : nothing
      }

      <div class="footer">
        <button class="primary" ?disabled=${!this.dirty || busy} @click=${this.apply}>${t("settings.apply")}</button>
        <button ?disabled=${!this.dirty || busy} @click=${() => (this.draft = structuredClone(this.data.settings))}>
          ${t("settings.reset")}
        </button>
        ${this.dirty && this.needsRestart ? html`<span class="small" style="color:var(--warn)">${t("settings.restart_note")}</span>` : nothing}
        <span class="phase" role="status">${this.phaseText()}</span>
        ${
          this.phaseText() && ["reverted", "failed"].includes(this.app.switch.phase)
            ? html`<button @click=${this.dismiss}>${t("settings.dismiss")}</button>`
            : nothing
        }
        ${this.message ? html`<span class="badge ok">${this.message}</span>` : nothing}
        ${this.errorText ? html`<span class="error">${this.errorText}</span>` : nothing}
      </div>
    `;
  }
}
customElements.define("page-settings", PageSettings);
