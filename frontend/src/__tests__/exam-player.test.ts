import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AnswerSaveQueue } from "../lib/answer-autosave";
import { shouldOpenAttemptReport } from "../pages/ExamPlayer";

describe("exam answer autosave", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    const values = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => { values.set(key, value); },
      removeItem: (key: string) => { values.delete(key); },
    });
  });

  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("still saves to the server when browser storage refuses a draft", async () => {
    vi.spyOn(localStorage, "setItem").mockImplementation(() => { throw new Error("quota exceeded"); });
    const save = vi.fn().mockResolvedValue(undefined);
    const queue = new AnswerSaveQueue("storage-denied", save);
    queue.change("question", { text: "my answer" });

    expect(queue.getSnapshot().localBackupFailed).toBe(true);
    await queue.flush();
    expect(save).toHaveBeenCalledWith("question", { text: "my answer" });
    expect(queue.getSnapshot().pendingIds).toEqual([]);
    expect(queue.getSnapshot().localBackupFailed).toBe(false);
  });

  it("saves a newer edit even if the in-flight older edit fails", async () => {
    let rejectFirst!: (reason: Error) => void;
    const save = vi.fn()
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject; }))
      .mockResolvedValue(undefined);
    const queue = new AnswerSaveQueue("newer-edit", save);
    queue.change("question", { value: "A" });
    const saving = queue.flush();
    queue.change("question", { value: "B" });
    rejectFirst(new Error("first request failed"));

    await saving;
    expect(save).toHaveBeenCalledTimes(2);
    expect(save).toHaveBeenLastCalledWith("question", { value: "B" });
    expect(queue.getSnapshot().pendingIds).toEqual([]);
  });

  it("keeps a failed draft available to a fresh page until retry succeeds", async () => {
    const failed = new AnswerSaveQueue("recovery", async () => { throw new Error("offline"); });
    failed.change("question", { text: "unsaved draft" });
    await expect(failed.flush()).rejects.toThrow("offline");
    expect(failed.getSnapshot().errors.question).toBe("offline");

    const save = vi.fn().mockResolvedValue(undefined);
    const recovered = new AnswerSaveQueue("recovery", save);
    expect(recovered.drafts()).toEqual({ question: { text: "unsaved draft" } });
    expect(new AnswerSaveQueue("another-attempt", save).drafts()).toEqual({});

    await recovered.flush();
    expect(save).toHaveBeenCalledWith("question", { text: "unsaved draft" });
    expect(new AnswerSaveQueue("recovery", save).drafts()).toEqual({});
  });
});

describe("exam player recovery", () => {
  it.each(["submitted", "grading", "grading_failed", "graded"])(
    "opens the report for a %s attempt instead of allowing edits",
    (status) => {
      expect(shouldOpenAttemptReport(status)).toBe(true);
    },
  );

  it("keeps an in-progress attempt in the player", () => {
    expect(shouldOpenAttemptReport("in_progress")).toBe(false);
  });
});
