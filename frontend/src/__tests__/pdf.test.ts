import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../api/client";

afterEach(() => { vi.unstubAllGlobals(); });

describe("exam PDF download", () => {
  it("returns the PDF with the server's Chinese filename", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("%PDF-1.7\nfixture", {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": "attachment; filename*=UTF-8''%E6%95%B0%E5%AD%A6%E8%AF%95%E5%8D%B7.pdf",
      },
    })));
    const file = await api.examPdf("exam-1");
    expect(file.filename).toBe("数学试卷.pdf");
    expect(await file.blob.text()).toBe("%PDF-1.7\nfixture");
  });

  it("preserves the backend's actionable formula error without saving its JSON as PDF", async () => {
    const response = new Response(JSON.stringify({ detail: "第 2 题的公式无法排版，请检查公式写法" }), {
      status: 409, headers: { "Content-Type": "application/json" },
    });
    const blob = vi.spyOn(response, "blob");
    vi.stubGlobal("fetch", vi.fn(async () => response));
    await expect(api.examPdf("exam-1")).rejects.toMatchObject({ status: 409, message: "第 2 题的公式无法排版，请检查公式写法" });
    expect(blob).not.toHaveBeenCalled();
  });

  it("rejects a successful HTML response instead of downloading a corrupt PDF", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>proxy error</html>", {
      headers: { "Content-Type": "text/html" },
    })));
    await expect(api.examPdf("exam-1")).rejects.toThrow("服务器未返回 PDF 文件，请稍后重试");
  });
});
