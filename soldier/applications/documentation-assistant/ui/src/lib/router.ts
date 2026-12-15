// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/** Hash router: #/ask, #/library, ... Query parameters after "?" (e.g. #/ask?q=...). */
export const ROUTES = ["ask", "library", "settings", "benchmark", "prereq", "architecture", "demo"] as const;
export type Route = (typeof ROUTES)[number];

export function parseHash(hash: string): { route: Route; params: URLSearchParams } {
  const clean = hash.replace(/^#\/?/, "");
  const [path, query = ""] = clean.split("?", 2);
  const route = (ROUTES as readonly string[]).includes(path) ? (path as Route) : "ask";
  return { route, params: new URLSearchParams(query) };
}

export function navigate(route: Route, params?: Record<string, string>): void {
  const q = params ? `?${new URLSearchParams(params)}` : "";
  location.hash = `#/${route}${q}`;
}
