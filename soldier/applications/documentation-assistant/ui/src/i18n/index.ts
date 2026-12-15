// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { en, type MessageKey } from "./en";
import { pl } from "./pl";

export type Locale = "en" | "pl";
export const LOCALES: Record<Locale, Record<MessageKey, string>> = { en, pl };
const STORAGE_KEY = "doc-assistant.locale";

let current: Locale = (localStorage.getItem(STORAGE_KEY) as Locale) in LOCALES
  ? (localStorage.getItem(STORAGE_KEY) as Locale)
  : "en";
const listeners = new Set<() => void>();

export function locale(): Locale {
  return current;
}

export function setLocale(next: string): void {
  if (!(next in LOCALES) || next === current) return;
  current = next as Locale;
  localStorage.setItem(STORAGE_KEY, current);
  document.documentElement.lang = current;
  for (const fn of listeners) fn();
}

export function onLocaleChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Translates a key; {name} placeholders are replaced from params. Unknown keys return the key. */
export function t(key: MessageKey | string, params: Record<string, string | number | null | undefined> = {}): string {
  const table = LOCALES[current] as Record<string, string>;
  const text = table[key] ?? (en as Record<string, string>)[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => (params[name] ?? "–").toString());
}

export function has(key: string): boolean {
  return key in en;
}
