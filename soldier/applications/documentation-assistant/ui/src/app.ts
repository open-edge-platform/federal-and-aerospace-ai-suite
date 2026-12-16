// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "./components/base";
import "./pages/page-ask";
import "./pages/page-library";
import "./pages/page-settings";
import "./pages/page-benchmark";
import "./pages/page-prereq";
import "./pages/page-architecture";
import "./pages/page-demo";
import { t, locale, setLocale } from "./i18n";
import { icon, type IconName } from "./lib/icons";
import { parseHash, ROUTES, type Route } from "./lib/router";
import { pipelineState, store } from "./lib/store";

/** App shell: landscape layout with a navigation rail, status bar and the routed page. */
export class DocApp extends BaseElement {
  static properties = { ...BaseElement.properties, route: { state: true }, params: { state: true } };
  route: Route = "ask";
  params = new URLSearchParams();

  static styles = [
    shared,
    css`
      :host {
        --rail: 72px;
        display: grid;
        grid-template-columns: var(--rail) minmax(0, 1fr);
        grid-template-rows: auto minmax(0, 1fr);
        height: 100%;
      }
      header {
        grid-column: 1 / -1;
        display: flex;
        align-items: center;
        gap: 8px 16px;
        padding: 4px 8px 4px 0;
        min-height: 52px;
        padding-top: max(4px, env(safe-area-inset-top));
        background: var(--surface);
        border-bottom: 1px solid var(--border);
      }
      .mark {
        width: var(--rail);
        align-self: stretch;
        margin: -4px 0;
        display: grid;
        place-items: center;
        color: var(--accent);
        border-right: 1px solid var(--border);
        flex-shrink: 0;
      }
      .title {
        font-weight: 600;
        letter-spacing: -0.01em;
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .ctx {
        font-family: var(--mono);
        font-size: 0.82rem;
        color: var(--muted);
        padding: 1px 8px;
        border: 1px solid var(--border-strong);
        border-radius: var(--radius-sm);
        white-space: nowrap;
      }
      .spacer {
        flex: 1 1 0;
      }
      .offline {
        font-family: var(--mono);
        font-size: 0.82rem;
        color: var(--dim);
        white-space: nowrap;
      }
      .status {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        font-family: var(--mono);
        font-size: 0.82rem;
        white-space: nowrap;
        color: var(--warn);
      }
      .status.ready {
        color: var(--ok);
      }
      .status.down {
        color: var(--fail);
      }
      .dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: currentColor;
        box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 18%, transparent);
      }
      .status:not(.ready) .dot {
        animation: pulse 1.6s ease-in-out infinite;
      }
      @keyframes pulse {
        50% {
          opacity: 0.35;
        }
      }
      .lang {
        min-height: 44px;
        min-width: 44px;
        padding: 0 10px;
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--muted);
      }
      .banner {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 4px 12px;
        border-radius: var(--radius-sm);
        font-size: 0.85rem;
        color: var(--warn);
        background: var(--warning-bg);
        border: 1px solid rgba(242, 181, 68, 0.3);
      }
      nav {
        display: flex;
        flex-direction: column;
        gap: 2px;
        padding: 8px 6px;
        background: var(--surface);
        border-right: 1px solid var(--border);
        overflow: auto;
      }
      nav a {
        position: relative;
        min-height: 60px;
        flex-shrink: 0;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 4px;
        padding: 6px 2px;
        border-radius: var(--radius);
        color: var(--muted);
        text-decoration: none;
        font-size: 0.76rem;
        font-weight: 500;
        line-height: 1.15;
        text-align: center;
        white-space: nowrap;
        transition:
          color 0.15s var(--ease),
          background-color 0.15s var(--ease);
      }
      nav a:hover {
        color: var(--text);
      }
      nav a[aria-current="page"] {
        color: var(--accent);
        background: var(--accent-wash);
      }
      nav a[aria-current="page"]::before {
        content: "";
        position: absolute;
        left: -6px;
        top: 14px;
        bottom: 14px;
        width: 2px;
        border-radius: 0 2px 2px 0;
        background: var(--accent);
      }
      main {
        overflow: auto;
        padding: 24px 32px;
        min-height: 0;
        min-width: 0;
      }
      main.fill {
        overflow: hidden;
        padding: 0;
      }
      @media (min-width: 1600px) and (min-height: 1000px) {
        :host {
          --rail: 84px;
        }
        nav a {
          min-height: 68px;
        }
      }
      @media (max-height: 800px) {
        nav {
          gap: 2px;
          padding: 6px;
        }
        nav a {
          min-height: 56px;
        }
        main {
          padding: 16px 24px;
        }
      }
      @media (max-width: 1100px) {
        .offline,
        .ctx {
          display: none;
        }
        .banner {
          order: 10;
          flex-basis: 100%;
          margin: 0 0 4px 8px;
        }
      }
      @media (max-width: 700px) {
        :host {
          grid-template-columns: minmax(0, 1fr);
          grid-template-rows: auto minmax(0, 1fr) auto;
        }
        header {
          padding: 4px 4px 4px 12px;
          padding-top: max(4px, env(safe-area-inset-top));
          min-height: 48px;
          flex-wrap: wrap;
        }
        .mark {
          display: none;
        }
        main {
          grid-row: 2;
          padding: 12px;
        }
        nav {
          grid-row: 3;
          flex-direction: row;
          gap: 2px;
          padding: 4px 4px max(4px, env(safe-area-inset-bottom));
          border-right: 0;
          border-top: 1px solid var(--border);
          overflow: hidden;
        }
        nav a {
          flex: 1 1 0;
          min-width: 0;
          min-height: 54px;
          font-size: 0.74rem;
        }
        nav a[aria-current="page"]::before {
          left: 25%;
          right: 25%;
          top: -4px;
          bottom: auto;
          width: auto;
          height: 2px;
          border-radius: 0 0 2px 2px;
        }
        nav a span {
          max-width: 100%;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    window.addEventListener("hashchange", this.onHash);
    this.onHash();
    store.refresh().then(() => {
      if (!localStorage.getItem("doc-assistant.locale")) setLocale(store.state.language);
      document.documentElement.lang = locale();
    });
    store.connect();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    window.removeEventListener("hashchange", this.onHash);
  }

  private onHash = () => {
    const { route, params } = parseHash(location.hash);
    this.route = route;
    this.params = params;
  };

  private page() {
    switch (this.route) {
      case "library":
        return html`<page-library></page-library>`;
      case "settings":
        return html`<page-settings></page-settings>`;
      case "benchmark":
        return html`<page-benchmark></page-benchmark>`;
      case "prereq":
        return html`<page-prereq></page-prereq>`;
      case "architecture":
        return html`<page-architecture></page-architecture>`;
      case "demo":
        return html`<page-demo></page-demo>`;
      default:
        return html`<page-ask .initialQuestion=${this.params.get("q") ?? ""}></page-ask>`;
    }
  }

  render() {
    const state = pipelineState(this.app);
    const routes = ROUTES.filter((r) => r !== "demo" || this.app.demoAvailable);
    const lib = this.app.library;
    return html`
      <header>
        <span class="mark">${icon("doc", 22)}</span>
        <span class="title">${t("app.title")}</span>
        ${lib ? html`<span class="ctx">${t("library.usage", { docs: lib.documents, pages: lib.pages })}</span>` : nothing}
        <span class="spacer"></span>
        ${!this.app.connected ? html`<span class="banner" role="alert">${icon("warn", 16)}${t("app.disconnected")}</span>` : nothing}
        <span class="offline">${t("app.offline")}</span>
        <span class="status ${state}" role="status"><span class="dot"></span>${t(`state.${state}`)}</span>
        <button class="lang quiet" @click=${() => setLocale(locale() === "en" ? "pl" : "en")} aria-label="Language">
          ${locale() === "en" ? "PL" : "EN"}
        </button>
      </header>
      <nav aria-label="Main">
        ${routes.map(
          (r) =>
            html` <a href="#/${r}" title=${t(`nav.${r}`)} aria-current=${this.route === r ? "page" : "false"}
              >${icon(r as IconName)}<span>${t(`nav.short.${r}`)}</span></a
            >`,
        )}
      </nav>
      <main class=${this.route === "ask" ? "fill" : ""}>${this.page()}</main>
    `;
  }
}
customElements.define("doc-app", DocApp);
