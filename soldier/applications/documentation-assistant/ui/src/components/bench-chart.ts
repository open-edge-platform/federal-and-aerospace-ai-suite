// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "./base";
import { t } from "../i18n";
import { chartRows, METRICS, type Job } from "../lib/bench";

/** Horizontal bar chart of one metric across the completed jobs of a stage; the best bar is green. */
export class BenchChart extends BaseElement {
  static properties = { ...BaseElement.properties, jobs: { attribute: false }, metric: {} };
  jobs: Job[] = [];
  metric = "";

  static styles = [
    shared,
    css`
      figure {
        margin: 0;
        min-width: 0;
      }
      figcaption {
        display: flex;
        flex-wrap: wrap;
        gap: 4px 10px;
        align-items: baseline;
        margin-bottom: 10px;
      }
      .name {
        font-weight: 600;
      }
      .dir {
        font-family: var(--mono);
        font-size: 0.78rem;
        color: var(--dim);
      }
      ol {
        list-style: none;
        margin: 0;
        padding: 0;
        display: grid;
        grid-template-columns: minmax(0, max-content) minmax(80px, 1fr);
        gap: 6px 14px;
        align-items: center;
      }
      li {
        display: contents;
      }
      .label {
        display: flex;
        gap: 8px;
        font-family: var(--mono);
        font-size: 0.8rem;
        color: var(--muted);
        min-width: 0;
        max-width: 32ch;
      }
      .label .m {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        min-width: 0;
      }
      .label .d {
        color: var(--dim);
        flex-shrink: 0;
      }
      .track {
        display: flex;
        align-items: center;
        gap: 8px;
        min-width: 0;
      }
      .bar {
        height: 14px;
        border-radius: 2px;
        background: color-mix(in srgb, var(--accent) 70%, var(--surface));
        flex: 0 0 auto;
        width: calc(var(--w) * (100% - 7ch));
        min-width: 2px;
        transform-origin: left;
        animation: grow 0.5s var(--ease) both;
      }
      .best .bar {
        background: var(--ok);
      }
      .v {
        font-family: var(--mono);
        font-size: 0.82rem;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
      }
      .best .v,
      .best .label,
      .best .label .d {
        color: var(--ok);
      }
      @keyframes grow {
        from {
          transform: scaleX(0);
        }
      }
    `,
  ];

  render() {
    const rows = chartRows(this.jobs, this.metric);
    if (!rows.length) return nothing;
    const def = METRICS[this.metric];
    return html`<figure>
      <figcaption>
        <span class="name"
          >${t(`bench.metric.${this.metric}`)}${def.unit ? html` <span class="muted small">(${def.unit})</span>` : nothing}</span
        >
        <span class="dir">${t(def.higher ? "bench.higher" : "bench.lower")}</span>
      </figcaption>
      <ol>
        ${rows.map(
          (r) =>
            html`<li class=${r.best ? "best" : ""}>
              <span class="label" title=${r.label}
                ><span class="m">${r.model}</span><span class="d">${r.device}</span></span
              >
              <span class="track"
                ><span class="bar" style=${`--w:${r.fraction.toFixed(4)}`}></span><span class="v">${r.text}</span></span
              >
            </li>`,
        )}
      </ol>
    </figure>`;
  }
}
customElements.define("bench-chart", BenchChart);
