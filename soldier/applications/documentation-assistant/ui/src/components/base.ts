// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { LitElement, css } from "lit";
import { onLocaleChange } from "../i18n";
import { store, type AppState } from "../lib/store";

/** Base element: re-renders on locale change and keeps `app` in sync with the store. */
export class BaseElement extends LitElement {
  static properties = { app: { state: true } };
  app: AppState = store.state;
  private unsubs: (() => void)[] = [];

  connectedCallback(): void {
    super.connectedCallback();
    this.unsubs.push(onLocaleChange(() => this.requestUpdate()));
    this.unsubs.push(
      store.subscribe((s) => {
        const prev = this.app;
        this.app = s;
        this.appChanged(prev, s);
      }),
    );
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.unsubs.forEach((u) => u());
    this.unsubs = [];
  }

  /** Hook for subclasses. */
  protected appChanged(_prev: AppState, _next: AppState): void {}
}

/** Shared styles: touch-sized controls (≥ 44 px), no hover-only affordances. */
export const shared = css`
  :host {
    display: block;
    box-sizing: border-box;
  }
  *,
  *::before,
  *::after {
    box-sizing: inherit;
  }
  h1 {
    font-size: 1.45rem;
    font-weight: 600;
    letter-spacing: -0.015em;
    line-height: 1.25;
    margin: 0 0 16px;
  }
  h2 {
    font-size: 1rem;
    font-weight: 600;
    letter-spacing: -0.005em;
    margin: 28px 0 10px;
  }
  p {
    margin: 6px 0;
  }
  svg.icon {
    flex-shrink: 0;
  }
  button,
  .btn {
    min-height: var(--touch);
    min-width: var(--touch);
    padding: 6px 16px;
    font: inherit;
    font-size: 0.93rem;
    font-weight: 500;
    line-height: 1.25;
    max-width: 100%;
    overflow-wrap: anywhere;
    border-radius: var(--radius-sm);
    border: 1px solid var(--border-strong);
    background: var(--surface);
    color: var(--text);
    cursor: pointer;
    touch-action: manipulation;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    transition:
      border-color 0.15s var(--ease),
      background-color 0.15s var(--ease);
  }
  button:hover:not(:disabled),
  .btn:hover {
    border-color: var(--muted);
  }
  button.primary,
  .btn.primary {
    background: var(--accent);
    color: var(--accent-text);
    border-color: var(--accent);
    font-weight: 600;
  }
  button.primary:hover:not(:disabled),
  .btn.primary:hover {
    background: #6dd5ff;
    border-color: #6dd5ff;
  }
  button.danger {
    color: var(--fail);
    border-color: rgba(255, 107, 107, 0.4);
  }
  button.danger:hover:not(:disabled) {
    border-color: var(--fail);
    background: rgba(255, 107, 107, 0.08);
  }
  button.quiet {
    border-color: transparent;
    background: none;
    color: var(--muted);
  }
  button.quiet:hover:not(:disabled) {
    color: var(--text);
    border-color: var(--border-strong);
  }
  button:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  button:focus-visible,
  .btn:focus-within,
  a:focus-visible,
  select:focus-visible,
  input:focus-visible,
  textarea:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  select,
  input[type="number"],
  input[type="text"] {
    min-height: var(--touch);
    font: inherit;
    font-size: 0.93rem;
    padding: 0 12px;
    border-radius: var(--radius-sm);
    border: 1px solid var(--border-strong);
    background: var(--surface);
    color: var(--text);
  }
  input[type="number"] {
    font-family: var(--mono);
  }
  select {
    appearance: none;
    padding-right: 36px;
    cursor: pointer;
    background: var(--surface)
      url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%238291A5' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E")
      no-repeat right 12px center;
  }
  select:disabled,
  input:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  option {
    background: var(--surface);
    color: var(--text);
  }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
  }
  .muted {
    color: var(--muted);
  }
  .small {
    font-size: 0.85rem;
  }
  .mono {
    font-family: var(--mono);
  }
  .row {
    display: flex;
    gap: 12px;
    align-items: center;
    flex-wrap: wrap;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 1px 8px;
    border-radius: var(--radius-sm);
    font-family: var(--mono);
    font-size: 0.82rem;
    font-weight: 500;
    line-height: 1.6;
    border: 1px solid var(--border-strong);
    color: var(--muted);
    white-space: nowrap;
  }
  .badge.ok {
    color: var(--ok);
    border-color: rgba(61, 220, 151, 0.35);
  }
  .badge.warn {
    color: var(--warn);
    border-color: rgba(242, 181, 68, 0.35);
  }
  .badge.fail {
    color: var(--fail);
    border-color: rgba(255, 107, 107, 0.4);
  }
  .badge.info {
    color: var(--accent);
    border-color: rgba(60, 198, 255, 0.35);
  }
  .error {
    color: var(--fail);
  }
  table {
    width: 100%;
    border-collapse: collapse;
  }
  th,
  td {
    text-align: left;
    padding: 12px 10px;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
  }
  th {
    font-family: var(--mono);
    font-size: 0.82rem;
    color: var(--muted);
    font-weight: 500;
    padding-top: 8px;
    padding-bottom: 8px;
    border-bottom-color: var(--border-strong);
  }
  .table-scroll {
    overflow-x: auto;
    max-width: 100%;
  }
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 40;
    background: rgba(3, 6, 11, 0.72);
    display: flex;
    padding: 16px;
  }
  .dialog {
    margin: auto;
    width: min(560px, 100%);
    max-height: 100%;
    overflow: auto;
    overflow-wrap: anywhere;
    background: var(--surface);
    border: 1px solid var(--border-strong);
    border-radius: var(--radius);
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.5);
    padding: 20px;
  }
  .dialog .row {
    margin-top: 16px;
  }
  code {
    overflow-wrap: anywhere;
    font-family: var(--mono);
    font-size: 0.88em;
    background: var(--surface-2);
    padding: 1px 6px;
    border-radius: var(--radius-sm);
  }
  @media (prefers-reduced-motion: reduce) {
    *,
    *::before,
    *::after {
      transition-duration: 0s !important;
      animation-duration: 0s !important;
    }
  }
`;
