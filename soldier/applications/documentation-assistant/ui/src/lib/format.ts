// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return "–";
  const units = ["B", "KB", "MB", "GB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v >= 10 || i === 0 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return "–";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${s % 60 ? `${s % 60} s` : ""}`.trim();
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** Number with unit, or null for missing values (the caller shows "n/a" with the reason). */
export function num(value: number | null | undefined, unit = "", digits = 1): string | null {
  if (value == null || !isFinite(value)) return null;
  const text = Number.isInteger(value) ? String(value) : value.toFixed(digits);
  return unit ? `${text} ${unit}` : text;
}

/** Page reference for a citation: "p. 22 (1-1)" (1-based PDF page and printed label when different). */
export function pageRef(page: number | null | undefined, label?: string | null): string {
  if (page == null) return "";
  return label && label !== String(page) ? `p. ${page} (${label})` : `p. ${page}`;
}

/** Splits streamed answer text into text runs and [Sx] markers. */
export function splitMarkers(text: string): { text?: string; marker?: string }[] {
  const out: { text?: string; marker?: string }[] = [];
  const re = /\[(S\d+)\]/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push({ text: text.slice(last, m.index) });
    out.push({ marker: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}
