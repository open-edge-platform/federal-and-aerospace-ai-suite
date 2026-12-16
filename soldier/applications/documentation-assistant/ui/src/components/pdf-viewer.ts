// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "./base";
import { t } from "../i18n";
import { icon } from "../lib/icons";
import type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFWorker, RenderTask } from "pdfjs-dist";

/**
 * Read-only continuous-scroll viewer (pdf.js core API only: no viewer UI, no scripting, no XFA; pdf.js 6 does not use eval).
 * Data is fetched lazily with HTTP range requests; only pages near the viewport are rendered.
 */
const GAP = 12;
// Same cap as the pdf.js viewer: bigger canvases are slow and fail on mobile browsers.
const MAX_CANVAS_PIXELS = 16_777_216;
const CHUNK = 65536;

type Size = { width: number; height: number };

let pdfjsPromise: Promise<{ pdfjs: typeof import("pdfjs-dist/legacy/build/pdf.mjs"); worker: PDFWorker }> | null = null;
/** One worker shared by every viewer; getDocument() leaves a passed-in worker running on destroy. */
async function loadPdfjs() {
  if (!pdfjsPromise) {
    // Legacy build: the modern one needs Map.getOrInsertComputed / Math.sumPrecise, missing in most browsers.
    pdfjsPromise = Promise.all([
      import("pdfjs-dist/legacy/build/pdf.mjs"),
      import("pdfjs-dist/legacy/build/pdf.worker.min.mjs?url"),
    ]).then(
      ([pdfjs, worker]) => {
        pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
        return { pdfjs, worker: new pdfjs.PDFWorker() };
      },
      (err) => {
        pdfjsPromise = null;
        throw err;
      },
    );
  }
  return pdfjsPromise;
}
// Warm up while idle so opening a citation doesn't wait for the pdf.js download and worker start.
(window.requestIdleCallback ?? ((cb: () => void) => setTimeout(cb, 2000)))(() => void loadPdfjs().catch(() => {}));

export class PdfViewer extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    docId: { type: String },
    docName: { type: String },
    page: { type: Number },
    snippet: { type: String },
    pages: { state: true },
    current: { state: true },
    loading: { state: true },
    failed: { state: true },
    scale: { state: true },
  };
  docId = "";
  docName = "";
  page = 1;
  snippet = "";
  pages = 0;
  current = 1;
  loading = true;
  failed = false;
  scale = 1;
  private pdf: PDFDocumentProxy | null = null;
  private loadingTask: PDFDocumentLoadingTask | null = null;
  private loadedId = "";
  /** Page size at scale 1; page 1's size stands in for pages not fetched yet. */
  private base: Size = { width: 612, height: 792 };
  private sizes = new Map<number, Size>();
  private avail = 0;
  private width = 0;
  private tasks = new Map<number, RenderTask>();
  private rendered = new Map<number, number>();
  private near = new Set<number>();
  private io: IntersectionObserver | null = null;
  private ro: ResizeObserver | null = null;
  private frame = 0;
  private pumping = false;

  static styles = [
    shared,
    css`
      :host {
        position: fixed;
        inset: 0;
        z-index: 50;
        background: rgba(3, 6, 11, 0.78);
        display: flex;
      }
      .panel {
        margin: auto;
        width: min(1100px, 96vw);
        height: 94vh;
        height: 94dvh;
        background: var(--surface);
        border: 1px solid var(--border-strong);
        border-radius: var(--radius);
        box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
        display: flex;
        flex-direction: column;
        overflow: hidden;
      }
      header {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        align-items: center;
        padding: 6px 6px 6px 16px;
        border-bottom: 1px solid var(--border);
      }
      header .title {
        flex: 1 1 200px;
        min-width: 0;
        font-weight: 600;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      header .controls {
        display: flex;
        gap: 4px;
        align-items: center;
        flex-wrap: wrap;
      }
      header .controls button {
        padding: 0;
      }
      header .pos {
        white-space: nowrap;
        font-family: var(--mono);
        color: var(--muted);
        padding: 0 8px;
      }
      header .sep {
        width: 1px;
        height: 24px;
        background: var(--border-strong);
        margin: 0 4px;
      }
      .body {
        position: relative;
        flex: 1;
        min-height: 0;
        overflow: auto;
        background: #060a10;
        padding: 12px;
      }
      .pages {
        width: max-content;
        min-width: 100%;
      }
      .page {
        margin: 0 auto 12px;
        background: white;
        box-shadow: 0 2px 16px rgba(0, 0, 0, 0.6);
      }
      .page canvas {
        display: block;
        width: 100%;
        height: 100%;
      }
      .status {
        margin: auto;
        text-align: center;
        font-family: var(--mono);
        font-size: 0.85rem;
      }
      .snippet {
        padding: 10px 16px;
        border-top: 1px solid var(--border);
        font-size: 0.9rem;
        max-height: 22vh;
        overflow: auto;
        box-shadow: inset 2px 0 0 var(--accent);
      }
      .snippet strong {
        font: 500 0.82rem var(--mono);
        color: var(--accent);
        margin-right: 6px;
      }
      @media (max-width: 700px) {
        .panel {
          width: 100vw;
          height: 100vh;
          height: 100dvh;
          border-radius: 0;
          border: 0;
        }
        header {
          padding: max(6px, env(safe-area-inset-top)) 6px 6px 12px;
        }
        header .title {
          flex: 1 1 0;
        }
        header .controls {
          order: 1;
          width: 100%;
          justify-content: space-between;
          gap: 4px;
        }
        header .sep {
          display: none;
        }
        .body {
          padding: 6px;
        }
        .snippet {
          max-height: 18vh;
          padding-bottom: max(8px, env(safe-area-inset-bottom));
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.addEventListener("keydown", this.onKey);
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.removeEventListener("keydown", this.onKey);
    this.ro?.disconnect();
    cancelAnimationFrame(this.frame);
    this.teardown();
    this.loadingTask?.destroy();
  }

  protected firstUpdated() {
    this.ro = new ResizeObserver(() => {
      const body = this.body();
      if (this.pdf && body && body.clientWidth !== this.width) this.relayout();
    });
    this.ro.observe(this.body()!);
  }

  private onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape") this.close();
    if (e.key === "ArrowRight") this.go(1);
    if (e.key === "ArrowLeft") this.go(-1);
  };

  protected async updated(changed: Map<string, unknown>) {
    if (changed.has("docId") && this.docId && this.docId !== this.loadedId) {
      await this.open();
    } else if (changed.has("page") && this.pdf) {
      this.scrollToPage(this.page);
    } else if (changed.has("scale") && this.pdf) {
      this.relayout();
    }
  }

  private body() {
    return this.renderRoot.querySelector(".body") as HTMLElement | null;
  }

  private pageEls() {
    return [...this.renderRoot.querySelectorAll<HTMLElement>(".page")];
  }

  private pageEl(n: number) {
    return this.renderRoot.querySelector<HTMLElement>(`.page[data-page="${n}"]`);
  }

  private async open() {
    this.teardown();
    this.pdf = null;
    this.pages = 0;
    this.loading = true;
    this.failed = false;
    const id = (this.loadedId = this.docId);
    try {
      const { pdfjs, worker } = await loadPdfjs();
      await this.loadingTask?.destroy();
      this.loadingTask = pdfjs.getDocument({
        ...(await this.source(pdfjs, `/api/v1/documents/${encodeURIComponent(id)}/file`, id)),
        worker,
        enableXfa: false,
        disableAutoFetch: true,
        rangeChunkSize: CHUNK,
        wasmUrl: "/pdfjs/wasm/",
        standardFontDataUrl: "/pdfjs/standard_fonts/",
        cMapUrl: "/pdfjs/cmaps/",
        iccUrl: "/pdfjs/iccs/",
      });
      const pdf = await this.loadingTask.promise;
      const target = Math.min(Math.max(1, this.page), pdf.numPages);
      const first = (await pdf.getPage(target)).getViewport({ scale: 1 });
      if (id !== this.loadedId) return;
      this.pdf = pdf;
      this.base = { width: first.width, height: first.height };
      this.sizes = new Map([[target, this.base]]);
      this.pages = pdf.numPages;
      this.current = target;
      this.loading = false;
      await this.updateComplete;
      this.layout();
      this.scrollToPage(this.current);
      this.observe();
    } catch (err) {
      console.error("pdf-viewer: cannot open document", err);
      if (id === this.loadedId) this.failed = true;
    } finally {
      if (id === this.loadedId) this.loading = false;
    }
    (this.renderRoot.querySelector("button.close") as HTMLElement | null)?.focus();
  }

  /**
   * Range requests only. pdf.js's own loader starts with a full GET and cancels it after the headers,
   * but over a tunnel the megabytes already in flight delay every following request by seconds.
   */
  private async source(pdfjs: typeof import("pdfjs-dist/legacy/build/pdf.mjs"), url: string, id: string) {
    const ctrl = new AbortController();
    const get = async (range: string) => {
      const res = await fetch(url, { headers: { Range: `bytes=${range}` }, signal: ctrl.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res;
    };
    // pdf.js reads the trailer at the end of the file next, so fetch it in parallel.
    const tailReq = get(`-${2 * CHUNK}`)
      .then(async (r) => (r.status === 206 ? new Uint8Array(await r.arrayBuffer()) : null))
      .catch(() => null);
    const head = await get(`0-${CHUNK - 1}`);
    const initial = new Uint8Array(await head.arrayBuffer());
    const total = Number(head.headers.get("Content-Range")?.split("/")[1]);
    if (head.status !== 206 || !total) return { data: initial };
    const tail = await tailReq;
    const tailStart = total - (tail?.length ?? 0);
    const range = new pdfjs.PDFDataRangeTransport(total, initial);
    range.requestDataRange = (begin, end) => {
      if (tail && begin >= tailStart) {
        range.onDataRange(begin, tail.slice(begin - tailStart, end - tailStart));
        return;
      }
      get(`${begin}-${end - 1}`)
        .then((r) => r.arrayBuffer())
        .then(
          (buf) => range.onDataRange(begin, new Uint8Array(buf)),
          (err) => {
            if (ctrl.signal.aborted) return;
            console.error("pdf-viewer: range request failed", err);
            if (id === this.loadedId) this.failed = true;
          },
        );
    };
    range.abort = () => ctrl.abort();
    return { range };
  }

  private teardown() {
    this.io?.disconnect();
    this.io = null;
    for (const task of this.tasks.values()) task.cancel();
    this.tasks.clear();
    this.rendered.clear();
    this.near.clear();
  }

  /** Changes whenever page CSS sizes change, so renders at an older key are stale. */
  private get layoutKey() {
    return this.avail * this.scale;
  }

  /** CSS px per PDF unit: every page fits the panel width, times the zoom. */
  private cssScale(size: Size) {
    return Math.max(0.3, this.avail / size.width) * this.scale;
  }

  private sizePage(el: HTMLElement, size: Size) {
    const s = this.cssScale(size);
    el.style.width = `${Math.floor(size.width * s)}px`;
    el.style.height = `${Math.floor(size.height * s)}px`;
  }

  private layout() {
    const body = this.body();
    if (!body) return;
    this.width = body.clientWidth;
    this.avail = body.clientWidth - 2 * GAP;
    for (const el of this.pageEls()) this.sizePage(el, this.sizes.get(Number(el.dataset.page)) ?? this.base);
  }

  /** Re-fits after zoom / resize, keeping the current page at the same relative position. */
  private relayout() {
    const body = this.body();
    const anchor = this.pageEl(this.current);
    if (!body || !anchor) return;
    const frac = (body.scrollTop - anchor.offsetTop) / Math.max(1, anchor.offsetHeight);
    this.layout();
    body.scrollTop = anchor.offsetTop + frac * anchor.offsetHeight;
    void this.pump();
  }

  private observe() {
    const body = this.body();
    if (!body) return;
    this.io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          const n = Number((e.target as HTMLElement).dataset.page);
          if (e.isIntersecting) {
            this.near.add(n);
          } else {
            this.near.delete(n);
            this.release(n);
          }
        }
        void this.pump();
      },
      { root: body, rootMargin: "100% 0px" },
    );
    for (const el of this.pageEls()) this.io.observe(el);
  }

  /** Renders one page at a time, nearest to the current page first: the pdf.js worker is single-threaded. */
  private async pump() {
    if (this.pumping) return;
    this.pumping = true;
    try {
      for (;;) {
        const key = this.layoutKey;
        const next = [...this.near]
          .filter((n) => this.rendered.get(n) !== key)
          .sort((a, b) => Math.abs(a - this.current) - Math.abs(b - this.current))[0];
        if (next === undefined) return;
        await this.renderPage(next);
        if (!this.rendered.has(next) && this.near.has(next)) return;
      }
    } finally {
      this.pumping = false;
    }
  }

  private async renderPage(n: number) {
    const pdf = this.pdf;
    const key = this.layoutKey;
    if (!pdf || this.rendered.get(n) === key) return;
    const page = await pdf.getPage(n);
    const el = this.pageEl(n);
    if (pdf !== this.pdf || !el || !this.near.has(n) || this.rendered.get(n) === this.layoutKey) return;
    const unit = page.getViewport({ scale: 1 });
    const known = this.sizes.get(n) ?? this.base;
    if (known.width !== unit.width || known.height !== unit.height) {
      this.sizes.set(n, { width: unit.width, height: unit.height });
      this.sizePage(el, unit);
    }
    const out = Math.min(
      this.cssScale(unit) * (window.devicePixelRatio || 1),
      Math.sqrt(MAX_CANVAS_PIXELS / (unit.width * unit.height)),
    );
    const viewport = page.getViewport({ scale: out });
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width);
    canvas.height = Math.floor(viewport.height);
    this.tasks.get(n)?.cancel();
    const task = page.render({ canvas, viewport });
    this.tasks.set(n, task);
    this.rendered.set(n, this.layoutKey);
    try {
      await task.promise;
      // Swap only when done so the previous (stretched) render stays visible while zooming;
      // reuse the attached canvas so references to it stay valid.
      const shown = el.querySelector("canvas");
      if (shown) {
        shown.width = canvas.width;
        shown.height = canvas.height;
        shown.getContext("2d")!.drawImage(canvas, 0, 0);
      } else {
        el.replaceChildren(canvas);
      }
    } catch {
      if (this.tasks.get(n) === task) this.rendered.delete(n);
    } finally {
      if (this.tasks.get(n) === task) this.tasks.delete(n);
    }
  }

  private release(n: number) {
    this.tasks.get(n)?.cancel();
    this.tasks.delete(n);
    this.rendered.delete(n);
    this.pageEl(n)?.replaceChildren();
    void this.pdf?.getPage(n).then((p) => p.cleanup());
  }

  private onScroll = () => {
    cancelAnimationFrame(this.frame);
    this.frame = requestAnimationFrame(() => {
      const body = this.body();
      const els = this.pageEls();
      if (!body || !els.length) return;
      if (body.scrollTop + body.clientHeight >= body.scrollHeight - 1) {
        this.current = els.length;
        return;
      }
      const mid = body.scrollTop + body.clientHeight / 2;
      let lo = 0;
      let hi = els.length - 1;
      while (lo < hi) {
        const m = (lo + hi + 1) >> 1;
        if (els[m].offsetTop <= mid) lo = m;
        else hi = m - 1;
      }
      this.current = lo + 1;
    });
  };

  private scrollToPage(n: number) {
    const body = this.body();
    const el = this.pageEl(n);
    if (!body || !el) return;
    this.current = n;
    body.scrollTop = el.offsetTop - GAP;
  }

  private go(delta: number) {
    const next = this.current + delta;
    if (next >= 1 && next <= this.pages) this.scrollToPage(next);
  }

  private close() {
    this.dispatchEvent(new CustomEvent("close", { bubbles: true, composed: true }));
  }

  render() {
    return html`
      <div class="panel" role="dialog" aria-modal="true" aria-label=${this.docName}>
        <header>
          <span class="title">${this.docName}</span>
          <div class="controls">
            <button
              class="quiet"
              @click=${() => this.go(-1)}
              ?disabled=${this.current <= 1}
              aria-label=${t("viewer.prev")}
            >
              ${icon("prev")}
            </button>
            <span class="small pos">${t("viewer.page", { page: this.current, pages: this.pages || "…" })}</span>
            <button
              class="quiet"
              @click=${() => this.go(1)}
              ?disabled=${this.current >= this.pages}
              aria-label=${t("viewer.next")}
            >
              ${icon("next")}
            </button>
            <span class="sep"></span>
            <button
              class="quiet"
              @click=${() => (this.scale = Math.max(0.5, this.scale - 0.25))}
              aria-label=${t("viewer.zoom_out")}
            >
              ${icon("minus")}
            </button>
            <button
              class="quiet"
              @click=${() => (this.scale = Math.min(3, this.scale + 0.25))}
              aria-label=${t("viewer.zoom_in")}
            >
              ${icon("plus")}
            </button>
          </div>
          <button class="close" @click=${this.close}>${icon("close", 16)}${t("viewer.close")}</button>
        </header>
        <div class="body" @scroll=${this.onScroll}>
          ${
            this.failed
              ? html`<p class="status error">${t("viewer.error")}</p>`
              : this.loading
                ? html`<p class="status muted">${t("viewer.loading")}</p>`
                : html`<div class="pages">
                    ${Array.from({ length: this.pages }, (_, i) => html`<div class="page" data-page=${i + 1}></div>`)}
                  </div>`
          }
        </div>
        ${this.snippet ? html`<div class="snippet"><strong>${t("ask.snippet")}:</strong> ${this.snippet}</div>` : nothing}
      </div>
    `;
  }
}
customElements.define("pdf-viewer", PdfViewer);
