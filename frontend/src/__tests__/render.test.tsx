import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { ToastProvider } from "../components/ui";
import { SubjectProvider } from "../lib/subject";

const ROUTES = [
  "/",
  "/materials",
  "/material/missing",
  "/exams",
  "/exams/new",
  "/exams/missing",
  "/attempts/missing/play",
  "/attempts/missing/report",
  "/weakness",
  "/reviews",
  "/reviews/missing",
  "/training",
  "/training/missing",
  "/settings",
  "/not-a-route",
];

function renderAt(path: string): string {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <SubjectProvider>
          <ToastProvider>
            <App />
          </ToastProvider>
        </SubjectProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("app shell", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })),
    );
  });

  it.each(ROUTES)("renders %s without throwing", (path) => {
    const html = renderAt(path);
    expect(html.length).toBeGreaterThan(40);
    expect(html).not.toContain("root container missing");
  });

  it("renders navigation and brand on the dashboard", () => {
    const html = renderAt("/");
    expect(html).toContain("LearnPilot");
    expect(html).toContain("资料库");
    expect(html).toContain("薄弱点");
  });
});
