import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, AUTH_EXPIRED_EVENT, setConfirmedIdentity } from "../api/client";
import { answerSaveQueue, clearAnswerSaveQueues } from "../lib/answer-autosave";
import { AUTH_IDENTITY_KEY, clearPrivateBrowserState, rememberIdentity } from "../lib/auth-session";

describe("account browser isolation", () => {
  let values: Map<string, string>;
  beforeEach(() => {
    vi.useFakeTimers();
    values = new Map();
    const storage = {
      get length() { return values.size; },
      key: (index: number) => [...values.keys()][index] ?? null,
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => { values.set(key, value); },
      removeItem: (key: string) => { values.delete(key); },
    };
    const events = new EventTarget();
    vi.stubGlobal("localStorage", storage);
    vi.stubGlobal("window", {
      localStorage: storage,
      dispatchEvent: events.dispatchEvent.bind(events),
      addEventListener: events.addEventListener.bind(events),
    });
  });
  afterEach(() => { setConfirmedIdentity(null); clearAnswerSaveQueues(); vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("clears private drafts, selected space and queued debounce before another account can start", async () => {
    const save = vi.fn().mockResolvedValue(undefined);
    answerSaveQueue("private", save).change("question", { text: "private answer" });
    values.set("learnpilot.flagged.private", "{}");
    values.set("learnpilot.activeSubject", "private-space");
    values.set(AUTH_IDENTITY_KEY, "old-account");
    values.set("learnpilot.sidebarCollapsed", "1");
    values.set("unrelated", "keep");
    clearPrivateBrowserState();
    await vi.runAllTimersAsync();
    expect(save).not.toHaveBeenCalled();
    expect(Object.fromEntries(values)).toEqual({ "learnpilot.sidebarCollapsed": "1", unrelated: "keep" });
    expect(answerSaveQueue("private", save).drafts()).toEqual({});
  });

  it("preserves unsaved drafts on a normal refresh for the same account", () => {
    values.set(AUTH_IDENTITY_KEY, "same");
    values.set("learnpilot.answerDrafts.attempt", "saved draft");
    rememberIdentity("same");
    expect(values.get("learnpilot.answerDrafts.attempt")).toBe("saved draft");
  });

  it("removes drafts from a previous account before remembering a new identity", () => {
    values.set(AUTH_IDENTITY_KEY, "before");
    values.set("learnpilot.answerDrafts.attempt", "private");
    rememberIdentity("after");
    expect(values.get("learnpilot.answerDrafts.attempt")).toBeUndefined();
    expect(values.get(AUTH_IDENTITY_KEY)).toBe("after");
  });

  it("announces an expired business session but keeps a bad login on the login form", async () => {
    const listener = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, listener);
    vi.stubGlobal("fetch", vi.fn(async () => new Response('{"detail":"请先登录"}', { status: 401 })));
    await expect(api.subjects()).rejects.toThrow("请先登录");
    expect(listener).toHaveBeenCalledTimes(1);
    await expect(api.login({ username: "admin", password: "wrong" })).rejects.toThrow("请先登录");
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it("binds requests to the page's confirmed identity even when shared storage changes", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    setConfirmedIdentity("original-account");
    values.set(AUTH_IDENTITY_KEY, "other-tab-account");
    await api.updateSettings({ provider: "mock" });
    expect(new Headers(fetch.mock.calls[0][1]?.headers).get("X-LearnPilot-User")).toBe("original-account");
    await api.me();
    expect(new Headers(fetch.mock.calls[1][1]?.headers).get("X-LearnPilot-User")).toBe("original-account");
    await api.login({ username: "admin", password: "replacement" });
    expect(new Headers(fetch.mock.calls[2][1]?.headers).get("X-LearnPilot-User")).toBeNull();
    setConfirmedIdentity(null);
    await api.subjects();
    expect(new Headers(fetch.mock.calls[3][1]?.headers).get("X-LearnPilot-User")).toBeNull();
  });
});
