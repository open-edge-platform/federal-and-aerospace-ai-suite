// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { afterEach, describe, expect, it } from "vitest";
import "../src/components/answer-view";
import type { AnswerView } from "../src/components/answer-view";
import { setLocale } from "../src/i18n";

const cite = (id: string, page: number, label: string | null = null) => ({
  id,
  doc_id: "d1",
  doc_name: "AMT_General.pdf",
  page,
  page_label: label,
  snippet: "text",
  relevance_score: 0.9,
  viewable: true,
});

async function mount(answer: unknown): Promise<AnswerView> {
  const el = document.createElement("answer-view") as AnswerView;
  el.answer = answer;
  document.body.appendChild(el);
  await el.updateComplete;
  return el;
}

afterEach(() => (document.body.innerHTML = ""));

describe("answer-view", () => {
  it("renders numbered steps with citation chips that open the cited page", async () => {
    setLocale("en");
    const el = await mount({
      grounded: true,
      summary: "",
      steps: [
        { n: 1, text: "Chock the wheels.", warning: false, citations: ["S1"] },
        { n: 2, text: "WARNING: Do not stand in the propeller arc.", warning: true, citations: ["S2"] },
      ],
      citations: [cite("S1", 29, "1-8"), cite("S2", 30)],
      metrics: {},
    });
    const root = el.shadowRoot!;
    const items = root.querySelectorAll("ol li");
    expect(items.length).toBe(2);
    expect(items[1].classList.contains("warning")).toBe(true);
    const chips = root.querySelectorAll("ol button.chip");
    expect(chips.length).toBe(2);
    expect(chips[0].textContent?.trim()).toBe("S1");
    expect(chips[0].getAttribute("aria-label")).toContain("p. 29 (1-8)");
    const sources = root.querySelectorAll("h3 + .cites button.chip");
    expect(sources.length).toBe(2);
    expect(sources[0].textContent).toContain("p. 29 (1-8)");
    let opened: any = null;
    el.addEventListener("open-citation", (e) => (opened = (e as CustomEvent).detail));
    (chips[0] as HTMLButtonElement).click();
    expect(opened.page).toBe(29);
  });

  it("renders a refusal with the closest pages", async () => {
    setLocale("en");
    const el = await mount({
      grounded: false,
      refusal_reason: "low_relevance",
      summary: "Not found",
      steps: [],
      citations: [],
      suggestions: [cite("S1", 100)],
      metrics: {},
    });
    const text = el.shadowRoot!.textContent ?? "";
    expect(text).toContain("Not found in the loaded manuals");
    expect(text).toContain("not relevant enough");
    expect(el.shadowRoot!.querySelectorAll("button.chip").length).toBe(1);
  });
});
