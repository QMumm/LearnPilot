import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { invalidateRetryQueries, qk, updateReviewAnswerCache, updateTrainingAnswerCache } from "../api/queries";
import type { ReviewAnswerResult, TrainingSession } from "../api/types";

describe("query invalidation roots", () => {
  it.each([
    [qk.overview, qk.overviewScoped("space-1")],
    [qk.materialsRoot, qk.materials("space-1")],
    [qk.examsRoot, qk.exams("space-1")],
    [qk.trainingsRoot, qk.trainings("space-1")],
  ])("invalidates every subject-scoped %s query", (root, scoped) => {
    const client = new QueryClient();
    client.setQueryData(scoped, { stale: true });

    expect(client.getQueryState(scoped)?.isInvalidated).toBe(false);
    void client.invalidateQueries({ queryKey: root });

    expect(client.getQueryState(scoped)?.isInvalidated).toBe(true);
    client.clear();
  });
});

describe("retry query invalidation", () => {
  it.each([
    {
      kind: "grade_attempt",
      refId: "attempt-1",
      affected: [
        qk.attempt("attempt-1"),
        qk.report("attempt-1"),
        qk.overview,
        ["reviews"],
        ["review"],
        ["diagnostics"],
      ],
      unrelated: [qk.settings, qk.subjects],
    },
    {
      kind: "training_plan",
      refId: "training-1",
      affected: [qk.training("training-1"), qk.trainingsRoot, qk.overview],
      unrelated: [qk.settings, qk.subjects, qk.materialsRoot],
    },
  ])("$kind invalidates affected queries only", ({ kind, refId, affected, unrelated }) => {
    const client = new QueryClient();
    for (const key of [...affected, ...unrelated]) client.setQueryData(key, { cached: true });

    invalidateRetryQueries(client, kind, refId);

    for (const key of affected) expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    for (const key of unrelated) expect(client.getQueryState(key)?.isInvalidated).toBe(false);
    client.clear();
  });

  it("keeps full invalidation as a fallback for unmapped job kinds", () => {
    const client = new QueryClient();
    client.setQueryData(qk.settings, { cached: true });
    client.setQueryData(qk.materials("space-1"), { cached: true });

    invalidateRetryQueries(client, "future_job", "job-ref");

    expect(client.getQueryState(qk.settings)?.isInvalidated).toBe(true);
    expect(client.getQueryState(qk.materials("space-1"))?.isInvalidated).toBe(true);
    client.clear();
  });
});

describe("answer cache reconciliation", () => {
  it.each(["training", "review"] as const)(
    "keeps a successful %s answer when an older detail read arrives late",
    async (kind) => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const key = kind === "training" ? qk.training("record-1") : qk.review("record-1");
      const oldData = { id: "record-1", progress: { answered: 0 }, review_count: 0 };
      const newData = { ...oldData, subject_id: "space-1", status: "completed", progress: { answered: 1 }, review_count: 1 };
      client.setQueryData(key, oldData);
      client.setQueryData(qk.trainings("space-1"), [oldData]);
      client.setQueryData(qk.reviews("space-1"), { items: [oldData] });
      client.setQueryData(qk.diagnostics("space-1"), { cached: true });
      client.setQueryData(qk.overview, { cached: true });
      client.setQueryData(qk.settings, { cached: true });

      let release!: (value: typeof oldData) => void;
      const reading = client.fetchQuery({
        queryKey: key,
        queryFn: () => new Promise<typeof oldData>((resolve) => { release = resolve; }),
      }).catch(() => undefined);

      // The mutation finishes while the older GET is still in flight.
      if (kind === "training") {
        await updateTrainingAnswerCache(client, newData as unknown as TrainingSession);
      } else {
        await updateReviewAnswerCache(client, { card: newData } as unknown as ReviewAnswerResult);
      }
      release(oldData);
      await reading;
      expect(client.getQueryData(key)).toEqual(newData);
      expect(client.getQueryState(kind === "training" ? qk.trainings("space-1") : qk.reviews("space-1"))?.isInvalidated).toBe(true);
      expect(client.getQueryState(qk.diagnostics("space-1"))?.isInvalidated).toBe(true);
      expect(client.getQueryState(qk.overview)?.isInvalidated).toBe(true);
      expect(client.getQueryState(qk.settings)?.isInvalidated).toBe(false);
      client.clear();
    },
  );
});
