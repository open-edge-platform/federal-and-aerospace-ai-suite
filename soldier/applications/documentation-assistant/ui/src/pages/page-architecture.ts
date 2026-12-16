// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import diagramUrl from "../../../docs/user-guide/_assets/architecture.svg?url";
import { BaseElement, shared } from "../components/base";
import { t } from "../i18n";
import { getJson } from "../lib/api";

/** Architecture: static diagram + component, model and store tables. */
export class PageArchitecture extends BaseElement {
  static properties = { ...BaseElement.properties, data: { state: true }, errorText: { state: true } };
  data: any = null;
  errorText = "";

  static styles = [
    shared,
    css`
      .diagram {
        background: var(--surface);
        border: 1px solid var(--border);
        border-radius: var(--radius);
        padding: 16px;
        overflow: auto;
      }
      .diagram img {
        display: block;
        max-width: 100%;
        height: auto;
      }
      td.apis div {
        margin-bottom: 4px;
      }
      td code {
        background: none;
        padding: 0;
        color: var(--muted);
      }
      td.apis code {
        color: var(--accent);
      }
      @media (max-width: 700px) {
        .table-scroll table {
          min-width: 560px;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
  }

  private async load() {
    try {
      this.data = await getJson("/api/v1/architecture");
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  render() {
    const d = this.data;
    return html`
      <h1>${t("arch.title")}</h1>
      <p class="small muted">${t("arch.static_note")}</p>
      ${this.errorText ? html`<p class="error">${t("common.error", { message: this.errorText })}</p>` : nothing}
      <div class="diagram"><img src=${diagramUrl} alt=${t("arch.diagram_alt")} width="1240" height="760" /></div>
      ${
        d
          ? html`
              <h2>${t("arch.components")}</h2>
              <div class="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>${t("arch.col.component")}</th>
                      <th>${t("arch.col.kind")}</th>
                      <th>${t("arch.col.role")}</th>
                      <th>${t("arch.col.apis")}</th>
                      <th>${t("arch.col.image")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${d.components.map(
                      (c: any) =>
                        html`<tr>
                          <td><strong>${c.name}</strong></td>
                          <td>${t(`arch.kind.${c.kind}`)}</td>
                          <td class="small">${c.role}</td>
                          <td class="apis small">
                            ${c.apis.map((a: any) => html`<div><code>${a.interface}</code> · ${a.standard}</div>`)}
                          </td>
                          <td class="small"><code>${c.image ?? "–"}</code></td>
                        </tr>`,
                    )}
                  </tbody>
                </table>
              </div>
              <h2>${t("arch.models")}</h2>
              <div class="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>${t("settings.stage")}</th>
                      <th>${t("settings.model")}</th>
                      <th>${t("settings.device")}</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    ${d.models.map(
                      (m: any) =>
                        html`<tr>
                          <td>${t(`settings.stage.${m.stage}`)}</td>
                          <td>
                            ${m.id}
                            <div class="small muted">${m.params} · ${m.backend} · ${m.license}</div>
                          </td>
                          <td><strong>${m.device}</strong></td>
                          <td class="small">${t(`settings.placement.${m.placement}`)}</td>
                        </tr>`,
                    )}
                  </tbody>
                </table>
              </div>
              <h2>${t("arch.stores")}</h2>
              <div class="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>${t("arch.col.component")}</th>
                      <th>${t("arch.col.holds")}</th>
                      <th>${t("arch.col.persistence")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${d.stores.map(
                      (s: any) =>
                        html`<tr>
                          <td>${s.name}</td>
                          <td class="small">${s.holds}</td>
                          <td class="small">${s.persistence}</td>
                        </tr>`,
                    )}
                  </tbody>
                </table>
              </div>
            `
          : nothing
      }
    `;
  }
}
customElements.define("page-architecture", PageArchitecture);
