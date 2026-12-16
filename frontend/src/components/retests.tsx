import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api/client";
import { qk, useCreateTraining } from "../api/queries";
import type { PracticeCounts, RetestTopic } from "../api/types";
import { Badge, Button, Card, ErrorNote, Skeleton, useToast } from "./ui";

function ratio(counts: PracticeCounts) {
  return counts.total ? counts.full_marks + "/" + counts.total : "暂无";
}

export function Retests({ subjectId }: { subjectId: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const [expanded, setExpanded] = useState(false);
  const create = useCreateTraining();
  const topics = useQuery({
    queryKey: [...qk.trainingsRoot, "retests", subjectId],
    queryFn: () => api.retests(subjectId),
    staleTime: 0,
    refetchInterval: (query) => {
      const next = query.state.data?.find((topic) => topic.due_at && !topic.due);
      return next?.due_at ? Math.max(30000, Math.min(86400000, Date.parse(next.due_at) - Date.now() + 1000)) : false;
    },
  });
  if (topics.isLoading) return <Skeleton className="h-24" />;
  if (topics.isError) return <ErrorNote message="无法读取复测记录" onRetry={() => void topics.refetch()} />;
  const rows = topics.data ?? [];
  const due = rows.filter((row) => row.due).length;
  const start = async (topic: RetestTopic) => {
    if (topic.session_id) return navigate("/training/" + topic.session_id);
    if (!topic.baseline_id || !topic.due) return;
    try {
      const train = await create.mutateAsync({
        subject_id: subjectId, kp_ids: [topic.kp_id], retest_answer_id: topic.baseline_id,
        mode: "balanced",
      });
      navigate("/training/" + train.id);
    } catch (error) {
      toast.push((error as Error).message, "error");
      void topics.refetch();
    }
  };
  return (
    <Card as="section" className="px-4 py-4 sm:px-5">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-serif-cn text-[17px] text-ink">七天复测</h2>
        {due > 0 && <Badge tone="accent">{due} 项到期</Badge>}
      </div>
      <p className="mt-1 text-[12.5px] leading-relaxed text-ink-soft">
        自测首次独立作答满 7 天后，可用一道同难度新题检验记忆。点击开始才生成题目，提交后显示解析。
      </p>
      {rows.length > 0 && <>
        <ul className="mt-2 divide-y divide-line">
          {(expanded ? rows : rows.slice(0, 3)).map((row) => (
            <li key={row.kp_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0 space-y-1">
                <h3 className="break-words text-sm font-medium text-ink">{row.kp_name}</h3>
                <p className="num text-[12px] leading-relaxed text-ink-soft">
                  首答 {ratio(row.independent)} · 同题重做 {ratio(row.repeated)}（其中解析展示后 {row.after_solution} 次） · 人工改分 {row.manual} 题
                </p>
                {row.retested.total > 0 && <p className="num text-[12.5px] font-medium text-jade">
                  同难度配对 · 首答 {ratio(row.paired_initial)} → 新题复测 {ratio(row.retested)}
                </p>}
              </div>
              {row.due ? (
                <div className="flex items-center gap-3">
                  <span className="text-xs text-muted">难度 {row.difficulty} 级</span>
                  <Button size="sm" variant="primary" disabled={create.isPending}
                    loading={create.isPending && create.variables?.retest_answer_id === row.baseline_id}
                    onClick={() => void start(row)}>
                    {row.session_status === "failed" ? "查看失败详情" : row.session_id ? "继续复测" : "开始复测"}
                  </Button>
                </div>
              ) : row.due_at ? (
                <time className="text-xs text-muted" dateTime={row.due_at}>
                  {new Date(row.due_at).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" })} 可复测
                </time>
              ) : null}
            </li>
          ))}
        </ul>
        {rows.length > 3 && <Button variant="ghost" size="sm" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? "收起" : "查看全部 " + rows.length + " 个知识点"}
        </Button>}
        <p className="mt-1 border-t border-line pt-2 text-[11.5px] leading-relaxed text-muted">
          数字表示满分题数 / 作答题数。首答按空间内首次提交的题干识别。配对仅统计已完成的复测，人工改分单列。
        </p>
      </>}
    </Card>
  );
}
