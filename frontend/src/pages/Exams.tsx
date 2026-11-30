import { ArrowRight, FileText, Plus, RefreshCw, Sparkles, Trash } from "lucide-react";
import { useState } from "react";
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
  Modal,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { STATUS_LABELS, formatDate, formatNumber, cn } from "../lib/utils";

function statusTone(status: Exam["status"]) {
  if (status === "ready") return "jade" as const;
  if (status === "failed") return "danger" as const;
  return "gold" as const;
}

export function ExamsPage() {
  const navigate = useNavigate();
  const toast = useToast();
  const { subject } = useActiveSubject();
  const exams = useExams(subject?.id);
  const remove = useDeleteExam();
  const regenerate = useRegenerateExam();
  const [pendingDelete, setPendingDelete] = useState<Exam | null>(null);

  const rows = exams.data ?? [];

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

      {exams.isError ? (
        <ErrorNote message={(exams.error as Error).message} onRetry={() => void exams.refetch()} />
      ) : null}

      {exams.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, index) => (
            <Skeleton key={index} className="h-[86px]" />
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
      ) : (
        <div className="space-y-2.5">
          {rows.map((exam) => (
            <Card key={exam.id} className="group px-4 py-3.5 transition-shadow hover:shadow-[0_0_0_1px_rgba(27,42,65,0.12)]">
              <div className="flex flex-wrap items-center gap-4">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      to={`/exams/${exam.id}`}
                      className="truncate font-serif-cn text-[15.5px] text-ink hover:text-accent"
                    >
                      {exam.title}
                    </Link>
                    <Badge tone={statusTone(exam.status)}>
                      {STATUS_LABELS[exam.status] ?? exam.status}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[11.5px] text-muted">
                    {exam.question_count} 题 · {formatNumber(exam.total_points)} 分 ·{" "}
                    {exam.time_limit_sec > 0 ? `限时 ${Math.round(exam.time_limit_sec / 60)} 分` : "不限时"} ·{" "}
                    {formatDate(exam.created_at)}
                  </p>
                  {exam.status === "failed" && exam.error ? (
                    <p className="mt-1 line-clamp-1 text-[12px] text-danger">{exam.error}</p>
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
                    onClick={async () => {
                      try {
                        await regenerate.mutateAsync(exam.id);
                        toast.push("已重新生成", "success");
                      } catch (error) {
                        toast.push((error as Error).message, "error");
                      }
                    }}
                  >
                    <RefreshCw size={14} className={cn(regenerate.isPending && "animate-spin")} />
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
        <p className="text-[13px] text-ink-soft">{pendingDelete?.title}</p>
      </Modal>
    </div>
  );
}
