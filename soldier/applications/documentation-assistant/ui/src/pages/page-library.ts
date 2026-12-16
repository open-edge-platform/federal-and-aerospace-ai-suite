// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { html, css, nothing } from "lit";
import { BaseElement, shared } from "../components/base";
import "../components/pdf-viewer";
import { t } from "../i18n";
import { ApiError, getJson, sendJson, uploadFile } from "../lib/api";
import { formatBytes, formatDuration } from "../lib/format";
import { icon } from "../lib/icons";
import { store } from "../lib/store";

interface Upload {
  key: string;
  name: string;
  progress: number;
  state: "uploading" | "rejected" | "done";
  code?: string;
  message?: string;
}

/** Library: multi-upload with per-file progress, limit notices, delete, purge, indexing state. */
export class PageLibrary extends BaseElement {
  static properties = {
    ...BaseElement.properties,
    docs: { state: true },
    uploads: { state: true },
    confirm: { state: true },
    viewer: { state: true },
    errorText: { state: true },
    now: { state: true },
    dragging: { state: true },
  };
  docs: any[] = [];
  uploads: Upload[] = [];
  confirm: { kind: "delete" | "purge"; doc?: any } | null = null;
  viewer: any = null;
  errorText = "";
  now = Date.now() / 1000;
  dragging = false;
  private unsubDoc: (() => void) | null = null;
  private timer = 0;

  static styles = [
    shared,
    css`
      .drop {
        border: 1px dashed var(--border-strong);
        border-radius: var(--radius);
        padding: 20px;
        display: flex;
        gap: 16px;
        align-items: center;
        flex-wrap: wrap;
        background: var(--surface);
        transition:
          border-color 0.15s var(--ease),
          background-color 0.15s var(--ease);
      }
      .drop.dragging {
        border-color: var(--accent);
        background: var(--accent-wash);
      }
      .drop > .icon {
        color: var(--accent);
      }
      label.btn {
        position: relative;
      }
      input[type="file"] {
        position: absolute;
        width: 1px;
        height: 1px;
        opacity: 0;
        overflow: hidden;
        clip-path: inset(50%);
        pointer-events: none;
      }
      .meta {
        font-family: var(--mono);
        font-size: 0.82rem;
        color: var(--muted);
        margin: 10px 0 0;
      }
      .status {
        white-space: nowrap;
      }
      .progress {
        height: 3px;
        background: var(--border-strong);
        border-radius: 2px;
        overflow: hidden;
        margin: 8px 0 4px;
        min-width: 120px;
      }
      .progress > div {
        height: 100%;
        background: var(--accent);
        transition: width 0.3s var(--ease);
      }
      .progress.late > div {
        width: 30% !important;
        animation: slide 1.4s var(--ease) infinite;
      }
      @keyframes slide {
        from {
          transform: translateX(-100%);
        }
        to {
          transform: translateX(340%);
        }
      }
      td.num {
        font-family: var(--mono);
        font-size: 0.85rem;
        white-space: nowrap;
      }
      td.actions {
        white-space: nowrap;
        text-align: right;
      }
      td.actions button {
        margin: 2px;
      }
      td {
        vertical-align: middle;
      }
      .name {
        word-break: break-word;
        font-weight: 500;
      }
      .name .badge {
        margin-left: 6px;
      }
      .toolbar {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        flex-wrap: wrap;
        margin: 24px 0 4px;
      }
      .toolbar .usage {
        font-family: var(--mono);
        font-size: 0.82rem;
        color: var(--muted);
      }
      .note {
        font-size: 0.82rem;
        color: var(--dim);
        margin-top: 16px;
      }
      @media (max-width: 700px) {
        .toolbar {
          flex-direction: column;
          align-items: stretch;
        }
        table.docs thead {
          display: none;
        }
        table.docs,
        table.docs tbody,
        table.docs tr {
          display: block;
          width: 100%;
        }
        table.docs tr {
          border: 1px solid var(--border);
          border-radius: var(--radius);
          background: var(--surface);
          padding: 8px 12px;
          margin-bottom: 10px;
        }
        table.docs td {
          display: flex;
          gap: 12px;
          justify-content: space-between;
          align-items: baseline;
          border: 0;
          padding: 4px 0;
        }
        table.docs td::before {
          content: attr(data-label);
          color: var(--muted);
          font-family: var(--mono);
          font-size: 0.82rem;
          flex-shrink: 0;
        }
        table.docs td:empty {
          display: none;
        }
        table.docs td.name {
          display: block;
        }
        table.docs td.status {
          display: block;
          white-space: normal;
        }
        table.docs td.status::before {
          display: block;
          margin-bottom: 2px;
        }
        table.docs td.name::before,
        table.docs td.actions::before {
          content: none;
        }
        table.docs td.actions {
          white-space: normal;
          flex-wrap: wrap;
          justify-content: flex-start;
          gap: 8px;
          padding-top: 8px;
        }
        table.docs td.actions button {
          margin: 0;
          flex: 1 1 auto;
        }
        .progress {
          min-width: 0;
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this.load();
    this.unsubDoc = store.onDocument((doc) => {
      if (doc.status === "deleted") this.docs = this.docs.filter((d) => d.id !== doc.id);
      else if (this.docs.some((d) => d.id === doc.id)) this.docs = this.docs.map((d) => (d.id === doc.id ? doc : d));
      else this.docs = [...this.docs, doc];
    });
    this.timer = window.setInterval(() => (this.now = Date.now() / 1000), 1000);
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this.unsubDoc?.();
    clearInterval(this.timer);
  }

  private async load() {
    try {
      const body = await getJson("/api/v1/documents");
      this.docs = body.documents;
      store.set({ library: body.summary });
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private limitText(code: string, fallback?: string): string {
    const key = `limit.${code}`;
    const text = t(key, { mb: this.app.library?.limits?.max_file_mb });
    return text === key ? fallback || code : text;
  }

  private async addFiles(files: FileList | File[]) {
    const list = Array.from(files);
    const fresh: Upload[] = list.map((f, i) => ({
      key: `${Date.now()}-${i}`,
      name: f.name,
      progress: 0,
      state: "uploading",
    }));
    this.uploads = [...this.uploads.filter((u) => u.state !== "done"), ...fresh];
    // One file per request keeps nginx's body limit per file and gives per-file progress.
    for (const [i, file] of list.entries()) {
      const key = fresh[i].key;
      const patch = (p: Partial<Upload>) =>
        (this.uploads = this.uploads.map((u) => (u.key === key ? { ...u, ...p } : u)));
      try {
        const result = await uploadFile(file, (p) => patch({ progress: p }));
        if (result.rejected?.length) {
          const r = result.rejected[0];
          patch({ state: "rejected", code: r.code, message: r.message });
        } else {
          patch({ state: "done" });
          for (const doc of result.accepted)
            if (!this.docs.some((d) => d.id === doc.id)) this.docs = [...this.docs, doc];
        }
      } catch (e) {
        patch({
          state: "rejected",
          code: e instanceof ApiError ? e.code : "network_error",
          message: (e as Error).message,
        });
      }
    }
    this.uploads = this.uploads.filter((u) => u.state !== "done");
  }

  private async doConfirm() {
    const c = this.confirm;
    this.confirm = null;
    try {
      if (c?.kind === "delete") {
        await sendJson("DELETE", `/api/v1/documents/${encodeURIComponent(c.doc.id)}`);
        this.docs = this.docs.filter((d) => d.id !== c.doc.id);
      } else if (c?.kind === "purge") {
        await sendJson("DELETE", "/api/v1/documents?confirm=true");
        this.docs = [];
      }
    } catch (e) {
      this.errorText = (e as Error).message;
    }
    this.load();
  }

  private async retry(doc: any) {
    try {
      await sendJson("POST", `/api/v1/documents/${encodeURIComponent(doc.id)}/retry`);
    } catch (e) {
      this.errorText = (e as Error).message;
    }
  }

  private statusCell(doc: any) {
    const cls =
      { indexed: "ok", failed: "fail", indexing: "info", queued: "", validating: "" }[doc.status as string] ?? "";
    const indexing = this.app.library?.indexing;
    let progress = null;
    if (doc.status === "indexing" && indexing?.id === doc.id && indexing.eta_s) {
      const elapsed = this.now - indexing.started_at;
      const left = indexing.eta_s - elapsed;
      progress = { pct: Math.min(99, (elapsed / indexing.eta_s) * 100), left, late: left < 1 };
    }
    return html`<span class="badge ${cls}">${t(`library.status.${doc.status}`)}</span> ${
        progress
          ? html`<div class="progress ${progress.late ? "late" : ""}"><div style="width:${progress.pct}%"></div></div>
              <span class="small muted mono"
                >${progress.late ? t("library.finishing") : t("library.eta", { eta: formatDuration(progress.left) })}</span
              >`
          : nothing
      }
      ${doc.status === "failed" && doc.error ? html`<div class="small error">${this.limitText(doc.error, doc.error)}</div>` : nothing}`;
  }

  render() {
    const lib = this.app.library;
    const limits = lib?.limits;
    return html`
      <h1>${t("library.title")}</h1>
      <div
        class="drop ${this.dragging ? "dragging" : ""}"
        @dragover=${(e: DragEvent) => {
          e.preventDefault();
          this.dragging = true;
        }}
        @dragleave=${() => (this.dragging = false)}
        @drop=${(e: DragEvent) => {
          e.preventDefault();
          this.dragging = false;
          if (e.dataTransfer?.files.length) this.addFiles(e.dataTransfer.files);
        }}
      >
        ${icon("upload", 24)}
        <label class="btn primary">
          ${t("library.add")}
          <input
            type="file"
            multiple
            accept=".pdf,.docx,.txt,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            @change=${(e: Event) => {
              const input = e.target as HTMLInputElement;
              if (input.files?.length) this.addFiles(input.files);
              input.value = "";
            }}
          />
        </label>
        <span class="muted">${t("library.drop")}</span>
      </div>
      ${
        limits
          ? html`<p class="meta">
              ${t("library.limits", {
                mb: limits.max_file_mb,
                pages: limits.max_pages_per_document,
                docs: limits.max_documents,
                total: limits.max_total_pages,
              })}
            </p>`
          : nothing
      }
      ${this.app.ephemeral ? html`<p class="small" style="color:var(--warn)">${t("app.ephemeral")}</p>` : nothing}
      ${this.errorText ? html`<p class="error" role="alert">${t("common.error", { message: this.errorText })}</p>` : nothing}

      <div class="toolbar">
        <span class="usage">${lib ? t("library.usage", { docs: lib.documents, pages: lib.pages }) : ""}</span>
        <button class="danger" ?disabled=${!this.docs.length} @click=${() => (this.confirm = { kind: "purge" })}>
          ${t("library.purge")}
        </button>
      </div>
      <table class="docs">
        <thead>
          <tr>
            <th>${t("library.col.name")}</th>
            <th>${t("library.col.pages")}</th>
            <th>${t("library.col.size")}</th>
            <th>${t("library.col.status")}</th>
            <th>${t("library.col.actions")}</th>
          </tr>
        </thead>
        <tbody>
          ${this.uploads.map(
            (u) =>
              html`<tr>
                <td class="name">${u.name}</td>
                <td></td>
                <td></td>
                <td class="status" data-label=${t("library.col.status")}>
                  ${
                    u.state === "uploading"
                      ? html`<span class="badge"
                            >${t("library.status.uploading", { pct: Math.round(u.progress * 100) })}</span
                          >
                          <div class="progress"><div style="width:${u.progress * 100}%"></div></div>`
                      : html`<span class="badge fail">${t("library.status.rejected")}</span>
                          <div class="small error">${this.limitText(u.code ?? "", u.message)}</div>`
                  }
                </td>
                <td class="actions">
                  ${
                    u.state === "rejected"
                      ? html`<button
                          class="quiet"
                          aria-label=${t("settings.dismiss")}
                          @click=${() => (this.uploads = this.uploads.filter((x) => x.key !== u.key))}
                        >
                          ${icon("close", 16)}
                        </button>`
                      : nothing
                  }
                </td>
              </tr>`,
          )}
          ${this.docs.map(
            (d) =>
              html`<tr>
                <td class="name">
                  ${d.name}${d.demo ? html`<span class="badge info">${t("library.demo")}</span>` : nothing}
                </td>
                <td class="num" data-label=${t("library.col.pages")}>
                  ${d.pages}${d.pages_estimated ? html` <span class="small muted">(${t("library.estimated")})</span>` : nothing}
                </td>
                <td class="num" data-label=${t("library.col.size")}>${formatBytes(d.bytes)}</td>
                <td class="status" data-label=${t("library.col.status")}>${this.statusCell(d)}</td>
                <td class="actions">
                  ${d.kind === "pdf" ? html`<button @click=${() => (this.viewer = d)}>${t("library.view")}</button>` : nothing}
                  ${d.status === "failed" ? html`<button @click=${() => this.retry(d)}>${t("library.retry")}</button>` : nothing}
                  <button class="danger" @click=${() => (this.confirm = { kind: "delete", doc: d })}>
                    ${t("library.delete")}
                  </button>
                </td>
              </tr>`,
          )}
        </tbody>
      </table>
      ${!this.docs.length && !this.uploads.length ? html`<p class="muted">${t("library.empty")}</p>` : nothing}
      <p class="note">${t("library.reindex_note")}</p>

      ${
        this.confirm
          ? html`<div
              class="backdrop"
              @click=${(e: Event) => {
                if (e.target === e.currentTarget) this.confirm = null;
              }}
            >
              <div class="dialog" role="dialog" aria-modal="true">
                <p>
                  ${this.confirm.kind === "purge" ? t("library.purge_confirm") : t("library.delete_confirm", { name: this.confirm.doc.name })}
                </p>
                <div class="row">
                  <button class="danger" @click=${this.doConfirm}>${t("library.confirm")}</button>
                  <button @click=${() => (this.confirm = null)}>${t("library.cancel")}</button>
                </div>
              </div>
            </div>`
          : nothing
      }
      ${
        this.viewer
          ? html`<pdf-viewer
              docId=${this.viewer.id}
              docName=${this.viewer.name}
              page="1"
              @close=${() => (this.viewer = null)}
            ></pdf-viewer>`
          : nothing
      }
    `;
  }
}
customElements.define("page-library", PageLibrary);
