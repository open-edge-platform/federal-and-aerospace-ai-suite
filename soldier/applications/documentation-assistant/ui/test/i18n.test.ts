// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";
import { en } from "../src/i18n/en";
import { pl } from "../src/i18n/pl";
import { setLocale, t } from "../src/i18n";

const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("i18n", () => {
  it("has the same keys in every locale", () => {
    expect(Object.keys(pl).sort()).toEqual(Object.keys(en).sort());
  });

  it("uses the same placeholders in every locale", () => {
    for (const key of Object.keys(en) as (keyof typeof en)[]) {
      expect(placeholders(pl[key]), key).toEqual(placeholders(en[key]));
    }
  });

  it("has a message for every backend limit code and refusal reason", () => {
    const codes = [
      "file_too_large",
      "too_many_files",
      "corpus_too_large",
      "too_many_documents",
      "too_many_pages",
      "unsupported_format",
      "type_mismatch",
      "encrypted_pdf",
      "corrupt_file",
      "no_text_layer",
      "empty_document",
      "duplicate",
    ];
    for (const c of codes) expect(en).toHaveProperty(`limit.${c}`);
    for (const r of ["no_sources", "low_relevance", "model_not_found", "no_valid_citation", "no_documents"]) {
      expect(en).toHaveProperty(`ask.reason.${r}`);
    }
  });

  it("translates with parameters and switches locale", () => {
    setLocale("en");
    expect(t("viewer.page", { page: 3, pages: 10 })).toBe("Page 3 of 10");
    setLocale("pl");
    expect(t("viewer.page", { page: 3, pages: 10 })).toBe("Strona 3 z 10");
    expect(t("unknown.key")).toBe("unknown.key");
    setLocale("en");
  });
});
