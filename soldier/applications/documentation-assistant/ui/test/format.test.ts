// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";
import { formatBytes, formatDuration, num, pageRef, splitMarkers } from "../src/lib/format";
import { parseHash } from "../src/lib/router";

describe("format", () => {
  it("formats sizes and durations", () => {
    expect(formatBytes(92539602)).toBe("88 MB");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatDuration(42)).toBe("42 s");
    expect(formatDuration(338)).toBe("5 min 38 s");
    expect(formatDuration(null)).toBe("–");
  });

  it("returns null for missing numbers so the UI can show n/a", () => {
    expect(num(null, "%")).toBeNull();
    expect(num(12.345, "W")).toBe("12.3 W");
    expect(num(50, "%")).toBe("50 %");
  });

  it("shows the printed page label when it differs from the PDF page", () => {
    expect(pageRef(22, "1-1")).toBe("p. 22 (1-1)");
    expect(pageRef(5, "5")).toBe("p. 5");
    expect(pageRef(null)).toBe("");
  });

  it("splits [Sx] markers out of streamed text", () => {
    expect(splitMarkers("1. Chock the wheels [S1][S2]. Done")).toEqual([
      { text: "1. Chock the wheels " },
      { marker: "S1" },
      { marker: "S2" },
      { text: ". Done" },
    ]);
  });

  it("parses hash routes with parameters", () => {
    const r = parseHash("#/ask?q=How%20to%20tie%20down");
    expect(r.route).toBe("ask");
    expect(r.params.get("q")).toBe("How to tie down");
    expect(parseHash("#/nope").route).toBe("ask");
    expect(parseHash("#/library").route).toBe("library");
  });
});
