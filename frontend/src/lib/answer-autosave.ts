type Response = Record<string, unknown>;
type SaveAnswer = (questionId: string, response: Response) => Promise<unknown>;

interface PendingAnswer {
  response: Response;
  timer?: ReturnType<typeof setTimeout>;
  saving?: Promise<void>;
  error?: string;
}

export interface SaveSnapshot {
  pendingIds: string[];
  errors: Record<string, string>;
  localBackupFailed: boolean;
}

// One queue per attempt also serializes requests across route unmounts/remounts.
const queues = new Map<string, AnswerSaveQueue>();

// An account transition must stop debounce timers before unmounting a player.
export function clearAnswerSaveQueues() {
  for (const queue of queues.values()) queue.discard();
  queues.clear();
}

export function answerSaveQueue(attemptId: string, save: SaveAnswer): AnswerSaveQueue {
  let queue = queues.get(attemptId);
  if (!queue) {
    queue = new AnswerSaveQueue(attemptId, save);
    queues.set(attemptId, queue);
  }
  return queue;
}

export class AnswerSaveQueue {
  private entries = new Map<string, PendingAnswer>();
  private listeners = new Set<() => void>();
  private localBackupFailed = false;
  private snapshot: SaveSnapshot = { pendingIds: [], errors: {}, localBackupFailed: false };
  private readonly storageKey: string;

  constructor(attemptId: string, private save: SaveAnswer) {
    this.storageKey = `learnpilot.answerDrafts.${attemptId}`;
    try {
      const drafts: unknown = JSON.parse(localStorage.getItem(this.storageKey) ?? "{}");
      if (drafts && typeof drafts === "object" && !Array.isArray(drafts)) {
        for (const [id, response] of Object.entries(drafts)) {
          if (response && typeof response === "object" && !Array.isArray(response)) {
            this.entries.set(id, { response });
          }
        }
      }
    } catch {
      // Saving to the server still works when browser storage is unavailable.
      this.localBackupFailed = true;
    }
    this.emit();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  getSnapshot = () => this.snapshot;

  drafts(): Record<string, Response> {
    return Object.fromEntries([...this.entries].map(([id, entry]) => [id, entry.response]));
  }

  retain(questionIds: string[]) {
    const allowed = new Set(questionIds);
    for (const [id, entry] of this.entries) {
      if (!allowed.has(id)) {
        clearTimeout(entry.timer);
        this.entries.delete(id);
      }
    }
    this.backup();
    this.emit();
  }

  change(questionId: string, response: Response) {
    const entry = this.entries.get(questionId) ?? { response };
    clearTimeout(entry.timer);
    entry.response = response;
    entry.error = undefined;
    this.entries.set(questionId, entry);
    // Write before starting the debounce, so even a refresh preserves the edit.
    this.backup();
    this.emit();
    if (!entry.saving) {
      entry.timer = setTimeout(() => { void this.flushQuestion(questionId).catch(() => {}); }, 450);
    }
  }

  async flush(): Promise<void> {
    const results = await Promise.allSettled([...this.entries.keys()].map((id) => this.flushQuestion(id)));
    const failure = results.find((result) => result.status === "rejected");
    if (failure?.status === "rejected") throw failure.reason;
  }

  discard() {
    for (const entry of this.entries.values()) clearTimeout(entry.timer);
    this.entries.clear();
    this.backup();
    this.emit();
  }

  private flushQuestion(questionId: string): Promise<void> {
    const entry = this.entries.get(questionId);
    if (!entry) return Promise.resolve();
    clearTimeout(entry.timer);
    if (entry.saving) return entry.saving;

    const work = async () => {
      while (this.entries.get(questionId) === entry) {
        const payload = entry.response;
        entry.error = undefined;
        this.emit();
        try {
          await this.save(questionId, payload);
        } catch (error) {
          // A newer edit still needs its own save, even if the older one failed.
          if (entry.response !== payload) continue;
          entry.error = error instanceof Error ? error.message : "无法保存答案，请重试";
          this.emit();
          throw error;
        }
        if (entry.response === payload && this.entries.get(questionId) === entry) {
          this.entries.delete(questionId);
          this.backup();
          this.emit();
          return;
        }
      }
    };
    entry.saving = work().finally(() => { entry.saving = undefined; });
    return entry.saving;
  }

  private backup() {
    try {
      if (this.entries.size) localStorage.setItem(this.storageKey, JSON.stringify(this.drafts()));
      else localStorage.removeItem(this.storageKey);
      this.localBackupFailed = false;
    } catch {
      this.localBackupFailed = true;
    }
  }

  private emit() {
    this.snapshot = {
      pendingIds: [...this.entries.keys()],
      errors: Object.fromEntries([...this.entries].filter(([, entry]) => entry.error).map(([id, entry]) => [id, entry.error!])),
      localBackupFailed: this.localBackupFailed && this.entries.size > 0,
    };
    for (const listener of this.listeners) listener();
  }
}
