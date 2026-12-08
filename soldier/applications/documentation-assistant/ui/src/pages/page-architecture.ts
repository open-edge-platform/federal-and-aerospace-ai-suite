import { html, css, nothing } from "lit";
import { unsafeSVG } from "lit/directives/unsafe-svg.js";
import { BaseElement, shared } from "../components/base";
import { t } from "../i18n";
import { getJson } from "../lib/api";

const CLASSES = [
  "classDef business fill:#10243A,stroke:#3CC6FF,stroke-width:1.5px,color:#E6EDF5",
  "classDef oep fill:#0E2620,stroke:#3DDC97,stroke-width:1.5px,color:#E6EDF5",
  "classDef support fill:#142030,stroke:#74839A,stroke-width:1.5px,color:#E6EDF5",
  "classDef store fill:#0A0F16,stroke:#98A6B8,stroke-width:1.5px,stroke-dasharray:4 3,color:#E6EDF5",
];

/** The backend ships light node classes; swap them for the dark theme. */
function darkClasses(source: string): string {
  const lines = source.split("\n").filter((l) => !l.trim().startsWith("classDef "));
  return [...lines, ...CLASSES.map((c) => `  ${c}`)].join("\n");
}

/** Architecture: bundled Mermaid diagram + component, model and store tables (static). */
export class PageArchitecture extends BaseElement {
  static properties = { ...BaseElement.properties, data: { state: true }, svg: { state: true }, errorText: { state: true } };
  data: any = null;
  svg = "";
  errorText = "";

  static styles = [shared, css`
    .diagram { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 16px; overflow: auto; }
    .diagram svg { max-width: 100%; height: auto; }
    td.apis div { margin-bottom: 4px; }
    td code { background: none; padding: 0; color: var(--muted); }
    td.apis code { color: var(--accent); }
    @media (max-width: 700px) { .table-scroll table { min-width: 560px; } }
  `];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
  }

  private async load() {
    try {
      this.data = await getJson("/api/v1/architecture");
      const mermaid = (await import("mermaid")).default;
      mermaid.initialize({
        startOnLoad: false, securityLevel: "strict", theme: "base",
        themeVariables: {
          fontFamily: "Geist Sans, system-ui, sans-serif", background: "#0E151F", primaryColor: "#142030",
          primaryTextColor: "#E6EDF5", primaryBorderColor: "#3CC6FF", secondaryColor: "#0E151F", tertiaryColor: "#0A0F16",
          lineColor: "#74839A", textColor: "#E6EDF5", edgeLabelBackground: "#0E151F", clusterBkg: "#0A0F16", clusterBorder: "#304359",
        },
      });
      const { svg } = await mermaid.render(`arch-${Date.now()}`, darkClasses(this.data.mermaid));
      this.svg = svg;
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
      ${this.svg ? html`<div class="diagram">${unsafeSVG(this.svg)}</div>` : d && !this.errorText ? html`<p class="muted">${t("common.loading")}</p>` : nothing}
      ${d ? html`
        <h2>${t("arch.components")}</h2>
        <div class="table-scroll"><table><thead><tr><th>${t("arch.col.component")}</th><th>${t("arch.col.kind")}</th><th>${t("arch.col.role")}</th>
          <th>${t("arch.col.apis")}</th><th>${t("arch.col.image")}</th></tr></thead>
          <tbody>${d.components.map((c: any) => html`<tr>
            <td><strong>${c.name}</strong></td><td>${t(`arch.kind.${c.kind}`)}</td><td class="small">${c.role}</td>
            <td class="apis small">${c.apis.map((a: any) => html`<div><code>${a.interface}</code> · ${a.standard}</div>`)}</td>
            <td class="small"><code>${c.image ?? "–"}</code></td></tr>`)}</tbody></table></div>
        <h2>${t("arch.models")}</h2>
        <div class="table-scroll"><table><thead><tr><th>${t("settings.stage")}</th><th>${t("settings.model")}</th><th>${t("settings.device")}</th><th></th></tr></thead>
          <tbody>${d.models.map((m: any) => html`<tr><td>${t(`settings.stage.${m.stage}`)}</td>
            <td>${m.id}<div class="small muted">${m.params} · ${m.backend} · ${m.license}</div></td>
            <td><strong>${m.device}</strong></td><td class="small">${t(`settings.placement.${m.placement}`)}</td></tr>`)}</tbody></table></div>
        <h2>${t("arch.stores")}</h2>
        <div class="table-scroll"><table><thead><tr><th>${t("arch.col.component")}</th><th>${t("arch.col.holds")}</th><th>${t("arch.col.persistence")}</th></tr></thead>
          <tbody>${d.stores.map((s: any) => html`<tr><td>${s.name}</td><td class="small">${s.holds}</td><td class="small">${s.persistence}</td></tr>`)}</tbody></table></div>
      ` : nothing}
    `;
  }
}
customElements.define("page-architecture", PageArchitecture);
