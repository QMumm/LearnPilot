import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToReadableStream } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { ToastProvider } from "../components/ui";
import { SubjectProvider } from "../lib/subject";

const ROUTES = [
  "/",
  "/materials",
  "/materials/missing",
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

async function renderAt(path: string): Promise<string> {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const errors: unknown[] = [];
  const stream = await renderToReadableStream(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <SubjectProvider>
          <ToastProvider>
            <App />
          </ToastProvider>
        </SubjectProvider>
      </MemoryRouter>
    </QueryClientProvider>,
    { onError: (error) => { errors.push(error); } },
  );
  await stream.allReady;
  if (errors.length) throw errors[0];
  return new Response(stream).text();
}

describe("app shell", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })),
    );
  });

  it.each(ROUTES)("renders %s without throwing", async (path) => {
    const html = await renderAt(path);
    expect(html.length).toBeGreaterThan(40);
    expect(html).not.toContain("root container missing");
  });

  it("renders navigation and brand on the dashboard", async () => {
    const html = await renderAt("/");
    expect(html).toContain("LearnPilot");
    expect(html).toContain("资料库");
    expect(html).toContain("薄弱点");
  });
});
