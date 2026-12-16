import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ReviewSchedule } from "../api/types";
import { SectionTitle } from "./layout";
import { Button, Card, ErrorNote, Field, Input, useToast } from "./ui";

function parseAndValidate(
  intervalDrafts: string[],
  failureDraft: string,
): { intervals: number[]; failureDays: number } | { error: string } {
  const parseIntStrict = (raw: string) => {
    const trimmed = raw.trim();
    if (!/^\d+$/.test(trimmed)) return NaN;
    return Number(trimmed);
  };
  const intervals = intervalDrafts.map(parseIntStrict);
  const failureDays = parseIntStrict(failureDraft);
  const validInt = (n: number) => Number.isInteger(n) && n >= 1 && n <= 365;
  if (!intervals.every(validInt) || !validInt(failureDays)) {
    return { error: "所有间隔天数为 1–365 的正整数" };
  }
  if (!(intervals[0] < intervals[1] && intervals[1] < intervals[2])) {
    return { error: "三次满分间隔须严格递增（例如 1、3、7）" };
  }
  return { intervals, failureDays };
}

export function ReviewSettingsCard() {
  const toast = useToast();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["review-schedule"], queryFn: api.reviewSchedule });
  const [intervals, setIntervals] = useState(["1", "3", "7"]);
  const [failureDays, setFailureDays] = useState("1");
  const [validationError, setValidationError] = useState<string | null>(null);
  const dirty = useRef(false);
  const draftRevision = useRef(0);

  const save = useMutation({
    mutationFn: ({ schedule }: { schedule: ReviewSchedule; revision: number }) => api.updateReviewSchedule(schedule),
    onSuccess: async (data, submitted) => {
      // A background read may still carry the schedule from before this save.
      await qc.cancelQueries({ queryKey: ["review-schedule"], exact: true });
      qc.setQueryData(["review-schedule"], data);
      // Inputs remain editable while saving. Only acknowledge the submitted
      // revision; a newer draft must survive both this callback and cache reads.
      if (draftRevision.current !== submitted.revision) {
        toast.push("复习计划已保存，新的修改尚未保存", "info");
        return;
      }
      dirty.current = false;
      setIntervals(data.intervals_days.map(String));
      setFailureDays(String(data.failure_days));
      setValidationError(null);
      toast.push("复习计划已保存，下次提交复习时生效", "success");
    },
    onError: (error: Error) => toast.push(error.message, "error"),
  });

  useEffect(() => {
    if (settings.data && !dirty.current) {
      setIntervals(settings.data.intervals_days.map(String));
      setFailureDays(String(settings.data.failure_days));
      setValidationError(null);
    }
  }, [settings.data]);

  const submit = () => {
    if (save.isPending) return;
    const result = parseAndValidate(intervals, failureDays);
    if ("error" in result) {
      setValidationError(result.error);
      return;
    }
    setValidationError(null);
    save.mutate({
      schedule: { intervals_days: result.intervals, failure_days: result.failureDays },
      revision: draftRevision.current,
    });
  };

  return (
    <Card className="p-5">
      <SectionTitle title="错题复习计划" description="连续三次满分后标记掌握；每次提交后按新的间隔安排复习。" />
      {settings.isError ? (
        <div className="mt-3">
          <ErrorNote message="无法读取复习计划，请刷新重试。" onRetry={() => void settings.refetch()} />
        </div>
      ) : null}
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        {intervals.map((value, index) => (
          <Field key={index} label={`第 ${index + 1} 次满分后间隔（天）`}>
            <Input
              type="number"
              min={1}
              max={365}
              step={1}
              value={value}
              aria-label={`第 ${index + 1} 次满分后间隔（天）`}
              onChange={(event) => {
                dirty.current = true;
                draftRevision.current += 1;
                setValidationError(null);
                setIntervals(intervals.map((old, i) => (i === index ? event.target.value : old)));
              }}
            />
          </Field>
        ))}
      </div>
      <div className="mt-3 max-w-xs">
        <Field label="失分后再练间隔（天）">
          <Input
            type="number"
            min={1}
            max={365}
            step={1}
            value={failureDays}
            aria-label="失分后再练间隔（天）"
            onChange={(event) => {
              dirty.current = true;
              draftRevision.current += 1;
              setValidationError(null);
              setFailureDays(event.target.value);
            }}
          />
        </Field>
      </div>
      {validationError ? (
        <p role="alert" className="mt-2.5 text-[12.5px] text-danger">{validationError}</p>
      ) : null}
      <p className="mt-3 text-[12px] leading-relaxed text-muted">
        间隔须为 1–365 的整数并严格递增。已安排的日期保持不变；一天按 24 小时计算，页面按设备本地时间显示。
        第三次满分即完成计划；再次考试失分会重新激活。到期题目可在错题本查看。
      </p>
      <Button className="mt-4" loading={save.isPending} disabled={!settings.data} onClick={submit}>
        保存复习计划
      </Button>
    </Card>
  );
}
