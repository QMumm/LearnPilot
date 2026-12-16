import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { clearPendingGenerations, createOnce } from "../lib/generation-request";

const training = { subject_id: "s", item_count: 4 };
const idOf = async (value: { request_id: string }) => value.request_id;

afterEach(() => {
  clearPendingGenerations();
  vi.unstubAllGlobals();
});

describe("生成任务防重", () => {
  it("未确认是否成功时复用原标识，改参数和明确完成后用新标识", async () => {
    let previous = "";
    await expect(createOnce("training", training, async (value) => {
      previous = value.request_id;
      throw new ApiError(503, "暂时不可用");
    })).rejects.toThrow();
    expect(await createOnce("training", { ...training, item_count: 5 }, idOf)).not.toBe(previous);
    expect(await createOnce("training", training, idOf)).toBe(previous);
    expect(await createOnce("training", training, idOf)).not.toBe(previous);
  });
  it("登出后清理临时标识，保留无关内容", async () => {
    const stored = new Map([["other", "unrelated"]]);
    vi.stubGlobal("sessionStorage", {
      get length() { return stored.size; }, key: (i: number) => [...stored.keys()][i],
      getItem: (key: string) => stored.get(key), setItem: (key: string, value: string) => stored.set(key, value),
      removeItem: (key: string) => stored.delete(key),
    });
    await expect(createOnce("exam", { ...training, instructions: "私人要求" }, async () => {
      throw new ApiError(0, "已断开");
    })).rejects.toThrow();
    expect(stored.size).toBe(2);
    expect(JSON.stringify([...stored])).not.toContain("私人要求");
    clearPendingGenerations();
    expect([...stored]).toEqual([["other", "unrelated"]]);
  });
});
