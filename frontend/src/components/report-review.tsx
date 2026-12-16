import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowUpRight, BookOpen, Flag, History } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import { useQuestionIssue } from "../api/queries";
import type { AttemptReport, IssueCategory, QuestionIssue } from "../api/types";
import { formatNumber } from "../lib/utils";
import { Button, ErrorNote, Select, Textarea, useToast } from "./ui";

const categories: Record<IssueCategory, string> = {
  unsupported: "缺少原文依据", ambiguous: "题意有歧义", answer: "参考答案有误", grading: "评分有误",
};
const origins: Record<string, string> = { auto: "自动判分", ai: "AI 判分", manual: "人工评分" };
type Target = { attemptId: string; questionId: string };
type ReportItem = AttemptReport["questions"][number];

function Sources({ attemptId, questionId }: Target) {
  const query = useQuery({
    queryKey: ["sources", attemptId, questionId],
    queryFn: () => api.questionSources(attemptId, questionId),
    gcTime: 0, staleTime: 0, retry: false,
  });
  if (query.isError) return <ErrorNote message={query.error.message} onRetry={() => void query.refetch()} />;
  if (!query.data) return <p role="status">正在读取原文…</p>;
  const { chunks, missing } = query.data;
  return (
    <div className="space-y-3">
      {missing > 0 && <p className="text-gold">有 {missing} 段原文已失效，资料可能已删除或重新解析。</p>}
      {!chunks.length && !missing && <p>本题没有记录原文来源。</p>}
      {chunks.length > 0 && !chunks.some((chunk) => chunk.quote) && (
        <p className="text-muted">仅能定位到关联段落，请对照原文核实答案。</p>
      )}
      {chunks.map(({ id, material_id, material_title, ordinal, heading, text, quote }) => {
        const start = quote ? text.indexOf(quote) : -1;
        return (
          <div key={id} className="space-y-1.5">
            <Link to={`/materials/${material_id}#chunk-${id}`} className="font-medium text-accent hover:underline">
              {material_title} · 第 {ordinal + 1} 段{heading ? ` · ${heading}` : ""}
              <ArrowUpRight className="ml-1 inline" size={13} aria-hidden="true" />
            </Link>
            <blockquote className="whitespace-pre-wrap border-l-2 border-accent/30 pl-3 leading-relaxed">
              {quote && start >= 0 ? <>{text.slice(0, start)}<mark className="rounded-sm bg-gold-soft text-ink">{quote}</mark>{text.slice(start + quote.length)}</> : text}
            </blockquote>
          </div>
        );
      })}
    </div>
  );
}

function GradeHistory({ attemptId, questionId, revision }: Target & { revision: number }) {
  const history = useInfiniteQuery({
    queryKey: ["grade-history", attemptId, questionId, revision],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) => api.gradeHistory(attemptId, questionId, pageParam),
    getNextPageParam: (rows) => {
      const last = rows.at(-1)?.revision;
      return last && last > 1 ? last : undefined;
    },
    retry: false,
  });
  if (history.isPending) return <p role="status">正在读取更正历史…</p>;
  return (
    <div className="space-y-2">
      <ol className="divide-y divide-line">
        {history.data?.pages.flat().map((row) => (
          <li key={row.revision} className="space-y-1 py-2">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <span className="font-medium text-ink">
                {row.previous_pending || row.previous_score == null ? "待评分" :
                  `${origins[row.previous_source] ?? "原评分"} ${formatNumber(row.previous_score)} 分`}
                {" → "}人工评分 {formatNumber(row.score)} 分
              </span>
              <time className="text-[12px] text-muted" dateTime={row.created_at}>{new Date(row.created_at).toLocaleString("zh-CN")}</time>
            </div>
            <p className="whitespace-pre-wrap">{row.reason || "未填写更正原因"}</p>
          </li>
        ))}
      </ol>
      {history.isError ? <ErrorNote message={history.error.message} onRetry={() => {
        if (history.isFetchNextPageError) void history.fetchNextPage();
        else void history.refetch();
      }} /> : history.hasNextPage && (
        <Button size="sm" loading={history.isFetchingNextPage} onClick={() => void history.fetchNextPage()}>查看更早记录</Button>
      )}
    </div>
  );
}

function IssueEditor({ attemptId, questionId, issue, close }: Target & { issue: QuestionIssue | null; close: () => void }) {
  const [category, setCategory] = useState<IssueCategory>(issue?.category ?? "unsupported");
  const [note, setNote] = useState(issue?.note ?? "");
  const update = useQuestionIssue(attemptId, questionId);
  const toast = useToast();
  function save(remove: boolean) {
    update.mutate(remove ? null : { category, note: note.trim() }, {
      onSuccess: () => {
        toast.push(remove ? "已撤销标记" : "已保存题目标记", "success");
        close();
      },
    });
  }
  return (
    <fieldset disabled={update.isPending} className="min-w-0 space-y-2">
      <legend className="pb-1 text-muted">标记仅保存在本次报告中，方便自己复核，不会改变分数。</legend>
      <Select aria-label="问题类型" value={category} onChange={(event) => setCategory(event.target.value as IssueCategory)}>
        {Object.entries(categories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </Select>
      <Textarea aria-label="问题说明" maxLength={500} rows={2} value={note} onChange={(event) => setNote(event.target.value)}
        placeholder="补充说明（选填，最多 500 字）" />
      {update.isError && <ErrorNote message={update.error.message} />}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="primary" loading={update.isPending} onClick={() => save(false)}>保存标记</Button>
        {issue && <Button size="sm" variant="ghost" onClick={() => save(true)}>撤销标记</Button>}
      </div>
    </fieldset>
  );
}

export function ReportReview({ attemptId, item }: { attemptId: string; item: ReportItem }) {
  const [panel, setPanel] = useState<"sources" | "history" | null>(null);
  const [editingIssue, setEditingIssue] = useState(false);
  const { question, issue, revision } = item;
  const target = { attemptId, questionId: question.id };
  return (
    <div className="mt-3 text-[13px] text-ink-soft [overflow-wrap:anywhere]">
      <div role="group" aria-label={`第 ${question.ordinal} 题复核`} className="flex flex-wrap items-center gap-x-1">
        {question.source_chunk_ids?.length ? (
          <Button variant="ghost" size="sm" className="min-h-11" icon={<BookOpen size={14} />} aria-expanded={panel === "sources"}
            onClick={() => setPanel(panel === "sources" ? null : "sources")}>查看原文</Button>
        ) : <span className="mr-2 text-[12px] text-muted">无原文记录</span>}
        <Button variant="ghost" size="sm" className={issue ? "min-h-11 text-gold" : "min-h-11"} icon={<Flag size={14} />}
          aria-expanded={editingIssue} onClick={() => setEditingIssue((open) => !open)}>
          {issue ? `已标记 · ${categories[issue.category]}` : "题目报错"}
        </Button>
        {revision > 0 && (
          <Button variant="ghost" size="sm" className="min-h-11" icon={<History size={14} />} aria-expanded={panel === "history"}
            onClick={() => setPanel(panel === "history" ? null : "history")}>更正历史 ({revision})</Button>
        )}
      </div>
      {panel && (
        <div className="mt-1 rounded-lg border border-line bg-paper-deep/35 p-3">
          {panel === "sources" && <Sources {...target} />}
          {panel === "history" && <GradeHistory {...target} revision={revision} />}
        </div>
      )}
      {editingIssue && (
        <div className="mt-2 rounded-lg border border-line bg-paper-deep/35 p-3">
          <IssueEditor {...target} issue={issue} close={() => setEditingIssue(false)} />
        </div>
      )}
    </div>
  );
}
