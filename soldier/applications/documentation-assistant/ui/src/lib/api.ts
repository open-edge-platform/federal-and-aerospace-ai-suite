// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { SseParser, type SseEvent } from "./sse";

/** Error returned by the backend: {code, message, ...}. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public body: any = {},
  ) {
    super(message);
  }
}

async function parse(resp: Response): Promise<any> {
  const text = await resp.text();
  let body: any = {};
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = { message: text };
  }
  if (!resp.ok) {
    const detail = typeof body.detail === "string" ? body.detail : undefined;
    throw new ApiError(
      resp.status,
      body.code ?? `http_${resp.status}`,
      body.message ?? detail ?? resp.statusText,
      body,
    );
  }
  return body;
}

export async function getJson<T = any>(path: string): Promise<T> {
  return parse(await fetch(path, { headers: { Accept: "application/json" } }));
}

export async function sendJson<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  return parse(
    await fetch(path, {
      method,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  );
}

/** POST that answers with an SSE stream; calls onEvent for each event (data parsed as JSON). */
export async function postSse(
  path: string,
  body: unknown,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) {
    await parse(resp);
    throw new ApiError(resp.status, "no_stream", "No response stream");
  }
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  const parser = new SseParser();
  const emit = (events: SseEvent[]) => {
    for (const e of events) {
      let data: any = e.data;
      try {
        data = e.data ? JSON.parse(e.data) : {};
      } catch {
        /* keep raw text */
      }
      onEvent(e.event, data);
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    emit(parser.push(value));
  }
  emit(parser.end());
}

export interface UploadResult {
  accepted: any[];
  rejected: { name: string; code: string; message: string; status: number }[];
  limits?: any;
}

/** Uploads one file with progress (XHR: fetch has no upload progress). */
export function uploadFile(file: File, onProgress: (fraction: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/v1/documents");
    xhr.responseType = "text";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Upload failed (connection)"));
    xhr.onload = () => {
      let body: any = {};
      try {
        body = JSON.parse(xhr.responseText || "{}");
      } catch {
        body = {};
      }
      if (xhr.status === 413 && !body.code) {
        // Rejected by nginx before the backend (outer size guard).
        resolve({ accepted: [], rejected: [{ name: file.name, code: "file_too_large", message: "", status: 413 }] });
      } else if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body);
      } else if (body.rejected) {
        resolve(body);
      } else {
        reject(new ApiError(xhr.status, body.code ?? `http_${xhr.status}`, body.message ?? xhr.statusText, body));
      }
    };
    const form = new FormData();
    form.append("files", file, file.name);
    xhr.send(form);
  });
}
