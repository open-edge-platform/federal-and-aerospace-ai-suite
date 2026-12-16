// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";
import { SseParser } from "../src/lib/sse";

describe("SseParser", () => {
  it("parses events split across chunks", () => {
    const p = new SseParser();
    expect(p.push('event: token\ndata: {"te')).toEqual([]);
    expect(p.push('xt":"Hi"}\n\n')).toEqual([{ event: "token", data: '{"text":"Hi"}' }]);
  });

  it("defaults to message, joins multi-line data, ignores comments", () => {
    const p = new SseParser();
    const out = p.push(": keepalive\n\ndata: a\ndata: b\n\n");
    expect(out).toEqual([{ event: "message", data: "a\nb" }]);
  });

  it("handles CRLF split between chunks and a trailing event on end()", () => {
    const p = new SseParser();
    expect(p.push("event: done\r")).toEqual([]);
    expect(p.push("\ndata: {}\r\n\r\n")).toEqual([{ event: "done", data: "{}" }]);
    p.push("data: last");
    expect(p.end()).toEqual([{ event: "message", data: "last" }]);
  });

  it("keeps a leading space only once", () => {
    const p = new SseParser();
    expect(p.push("data:  two spaces\n\n")[0].data).toBe(" two spaces");
  });
});
