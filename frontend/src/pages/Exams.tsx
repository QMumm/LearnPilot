import { ArrowRight, FileText, Plus, RefreshCw, Search, Sparkles, Trash, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useDeleteExam, useExams, useRegenerateExam } from "../api/queries";
import type { Exam } from "../api/types";
import { PageHeader } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  IconButton,
  Input,
  Modal,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn, examStatusLabel, formatDate, formatNumber } from "../lib/utils";

type ExamFilter = "all" | "ready" | "generating" | "failed";

function statusTone(status: Exam["status"]) {
  if (status === "ready") return "jade" as const;
  if (status === "failed") return "danger" as const;
  return "gold" as const;
}

export function ExamsPage() {
  const navigate = useNavigate();
  const toast = useToast();
  const { subject, isLoading: subjectsLoading, error: subjectsError, refetch: refetchSubjects } = useActiveSubject();
  const exams = useExams(subject?.id, Boolean(subject?.id));
  const remove = useDeleteExam();
  const regenerate = useRegenerateExam();
  const [pendingDelete, setPendingDelete] = useState<Exam | null>(null);
  const [pendingRegen, setPendingRegen] = useState<Exam | null>(null);
  const [regeneratingId, setRegeneratingId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<ExamFilter>("all");

  useEffect(() => {
    setFilter("all");
    setSearch("");
  }, [subject?.id]);

  const rows = exams.data ?? [];
  const readyCount = rows.filter((row) => row.status === "ready").length;
  const generatingCount = rows.filter((row) => row.status === "generating").length;
  const failedCount = rows.filter((row) => row.status === "failed").length;
  const activeFilter: ExamFilter =
    (filter === "generating" && generatingCount === 0) ||
    (filter === "failed" && failedCount === 0)
      ? "all"
      : filter;

  const visibleRows = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return rows.filter((row) => {
      if (activeFilter !== "all" && row.status !== activeFilter) return false;
      if (keyword && !row.title.toLowerCase().includes(keyword)) return false;
      return true;
    });
  }, [rows, activeFilter, search]);

  const runRegenerate = async (exam: Exam) => {
    setRegeneratingId(exam.id);
    try {
      await regenerate.mutateAsync(exam.id);
      toast.push("已开始重新生成试卷", "success");
      setPendingRegen(null);
    } catch (error) {
      toast.push((error as Error).message, "error");
    } finally {
      setRegeneratingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="试卷"
        icon={<FileText size={12} />}
        title="自测卷"
        description="AI 根据资料命题，交卷后自动判分并生成薄弱点报告。"
        actions={
          <Button variant="primary" icon={<Plus size={15} />} onClick={() => navigate("/exams/new")}>
            生成新试卷
          </Button>
        }
      />

      {rows.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="按状态筛选试卷">
            {[
              { key: "all" as const, label: `全部 (${rows.length})` },
              { key: "ready" as const, label: `已就绪 (${readyCount})` },
              ...(generatingCount > 0 ? [{ key: "generating" as const, label: `生成中 (${generatingCount})` }] : []),
              ...(failedCount > 0 ? [{ key: "failed" as const, label: `生成失败 (${failedCount})` }] : []),
            ].map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setFilter(item.key)}
                aria-pressed={activeFilter === item.key}
                className={cn(
                  "rounded-pill border px-3 py-1 text-[12px] font-medium transition-colors",
                  activeFilter === item.key
                    ? "border-ink bg-ink text-paper-soft"
                    : "border-line bg-paper-soft text-ink-soft hover:border-line-strong hover:text-ink",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
          <div className="relative w-full sm:w-56">
            <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <Input
              aria-label="搜索试卷"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="搜索试卷标题…"
              className="h-9 pl-8 pr-7 text-[13px]"
            />
            {search ? (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => setSearch("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted hover:text-ink"
              >
                <X size={13} />
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {subjectsError ? (
        <ErrorNote message={subjectsError.message} onRetry={refetchSubjects} />
      ) : exams.isError ? (
        <ErrorNote message={(exams.error as Error).message} onRetry={() => void exams.refetch()} />
      ) : null}

      {subjectsLoading || exams.isLoading ? (
        <div className="space-y-2.5">
          {Array.from({ length: 3 }).map((_, index) => (
            <Skeleton key={index} className="h-[88px]" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <Card className="p-2">
          <EmptyState
            icon={<Sparkles size={20} />}
            title="还没有试卷"
            description="选择资料范围与题型配额，AI 会在十几秒内生成一份可直接作答的自测卷。"
            action={
              <Button variant="primary" icon={<Sparkles size={15} />} onClick={() => navigate("/exams/new")}>
                生成第一份试卷
              </Button>
            }
          />
        </Card>
      ) : visibleRows.length === 0 ? (
        <Card className="p-2">
          <EmptyState
            className="border-0 py-10"
            title="没有匹配的试卷"
            description="试试清空筛选或换个关键词。"
            action={
              <Button
                size="sm"
                onClick={() => {
                  setFilter("all");
                  setSearch("");
                }}
              >
                重置筛选
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="space-y-2.5">
          {visibleRows.map((exam) => (
            <Card key={exam.id} className="paper-card-hover group px-4 py-4">
              <div className="flex flex-wrap items-center gap-4">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to={`/exams/${exam.id}`}
                      className="truncate font-serif-cn text-[16px] text-ink transition-colors hover:text-accent"
                    >
                      {exam.title}
                    </Link>
                    <Badge tone={statusTone(exam.status)}>
                      {examStatusLabel(exam.status)}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[12px] text-muted">
                    {exam.question_count} 题 · {formatNumber(exam.total_points)} 分 ·{" "}
                    {exam.time_limit_sec > 0 ? `限时 ${Math.round(exam.time_limit_sec / 60)} 分` : "不限时"} ·{" "}
                    {formatDate(exam.created_at)}
                  </p>
                  {exam.status === "generating" ? (
                    <div className="mt-2 max-w-xs">
                      <ProgressBar value={0} indeterminate tone="gold" height={4} label="试卷生成中" />
                    </div>
                  ) : null}
                  {exam.status === "failed" && exam.error ? (
                    <p className="mt-1.5 line-clamp-1 text-[12px] text-danger">{exam.error}</p>
                  ) : null}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<ArrowRight size={13} />}
                    onClick={() => navigate(`/exams/${exam.id}`)}
                  >
                    {exam.status === "ready" ? "打开" : "查看进度"}
                  </Button>
                  <IconButton
                    label="重新生成"
                    disabled={exam.status === "generating" || regeneratingId === exam.id}
                    onClick={() => {
                      if (exam.status === "ready") {
                        setPendingRegen(exam);
                      } else {
                        void runRegenerate(exam);
                      }
                    }}
                  >
                    <RefreshCw size={14} className={cn(regeneratingId === exam.id && "animate-spin")} />
                  </IconButton>
                  <IconButton label="删除试卷" onClick={() => setPendingDelete(exam)}>
                    <Trash size={14} />
                  </IconButton>
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}

      <p className="text-[12px] text-muted">
        小提示：同一份试卷可以反复作答，每次都会生成独立的掌握度记录。
      </p>

      <Modal
        open={Boolean(pendingRegen)}
        onClose={() => setPendingRegen(null)}
        title="重新生成这份试卷？"
        width="sm"
        description="原题目将被替换并按相同配置重新命题；已有作答记录的试卷不支持覆盖。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPendingRegen(null)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={regenerate.isPending}
              onClick={() => {
                if (pendingRegen) void runRegenerate(pendingRegen);
              }}
            >
              确认重新生成
            </Button>
          </>
        }
      >
        <p className="text-[13px] text-ink-soft">{pendingRegen?.title}</p>
      </Modal>

      <Modal
        open={Boolean(pendingDelete)}
        onClose={() => setPendingDelete(null)}
        title="删除这份试卷？"
        width="sm"
        description="试卷、题目与作答记录都会被删除，知识点掌握度数据不受影响。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPendingDelete(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={async () => {
                if (!pendingDelete) return;
                try {
                  await remove.mutateAsync(pendingDelete.id);
                  toast.push("试卷已删除", "success");
                  setPendingDelete(null);
                } catch (error) {
                  toast.push((error as Error).message, "error");
                }
              }}
            >
              删除
            </Button>
          </>
        }
      >
        <p className="break-words text-[13px] text-ink-soft">{pendingDelete?.title}</p>
      </Modal>
    </div>
  );
}
