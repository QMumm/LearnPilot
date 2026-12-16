import { ArrowRight, Dumbbell, Plus, Sparkles, Target, Trash } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useDeleteTraining, useTrainingSessions } from "../api/queries";
import type { TrainingSession } from "../api/types";
import { PageHeader } from "../components/layout";
import { Retests } from "../components/retests";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  IconButton,
  Modal,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { formatRelative, trainingStatusLabel } from "../lib/utils";

export function TrainingPage() {
  const navigate = useNavigate();
  const toast = useToast();
  const { subject, isLoading: subjectsLoading, error: subjectsError, refetch: refetchSubjects } = useActiveSubject();
  const sessions = useTrainingSessions(subject?.id, Boolean(subject?.id));
  const remove = useDeleteTraining();
  const [pendingDelete, setPendingDelete] = useState<TrainingSession | null>(null);
  const rows = sessions.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="专项训练"
        icon={<Dumbbell size={12} />}
        title="针对性训练"
        description="围绕薄弱知识点生成「概念讲解 → 变式题 → 即时反馈」，每答一题都会更新掌握度。"
        actions={
          <Button variant="primary" icon={<Plus size={15} />} onClick={() => navigate("/weakness")}>
            新建训练
          </Button>
        }
      />

      {subject && <Retests key={subject.id} subjectId={subject.id} />}

      {subjectsError ? (
        <ErrorNote message={subjectsError.message} onRetry={refetchSubjects} />
      ) : sessions.isError ? (
        <ErrorNote message={sessions.error.message} onRetry={() => void sessions.refetch()} />
      ) : null}

      {subjectsLoading || sessions.isLoading ? (
        <div className="space-y-2.5">
          {Array.from({ length: 3 }).map((_, index) => (
            <Skeleton key={index} className="h-[88px]" />
          ))}
        </div>
      ) : sessions.isError && !sessions.data ? null : rows.length === 0 ? (
        <Card className="p-2">
          <EmptyState
            icon={<Target size={20} />}
            title="还没有训练记录"
            description="在薄弱点页面勾选知识点即可生成一轮专项训练，也可以从成绩报告页直接发起。"
            action={
              <Button variant="primary" icon={<Sparkles size={14} />} onClick={() => navigate("/weakness")}>
                选择薄弱点
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="space-y-2.5">
          {rows.map((session) => {
            const progress = session.progress ?? {};
            const total = progress.total ?? session.items.length;
            const answered = progress.answered ?? 0;
            const percent = total > 0 ? Math.round((answered / total) * 100) : 0;
            const tone =
              session.status === "completed" ? "jade" : session.status === "failed" ? "danger" : "gold";
            return (
              <Card key={session.id} className="paper-card-hover px-4 py-4">
                <div className="flex flex-wrap items-center gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Link
                        to={`/training/${session.id}`}
                        className="truncate font-serif-cn text-[15.5px] text-ink transition-colors hover:text-accent"
                      >
                        {session.target_kp_names.length > 0
                          ? session.target_kp_names.join(" · ")
                          : progress.focus || "专项训练"}
                      </Link>
                      <Badge tone={tone}>{trainingStatusLabel(session.status)}</Badge>
                      {session.status === "completed" && session.summary.verdict ? (
                        <Badge tone="accent">{session.summary.verdict}</Badge>
                      ) : null}
                    </div>
                    <p className="mt-1 text-[11.5px] text-muted">
                      {total} 个环节 · 已完成 {answered} · {formatRelative(session.created_at)} ·{" "}
                      {session.reason?.retest ? "七天复测" : session.mode === "explain_heavy"
                        ? "重讲解"
                        : session.mode === "drill_heavy"
                          ? "重刷题"
                          : "讲练结合"}
                    </p>
                    {session.status === "failed" && session.error ? (
                      <p className="mt-1 line-clamp-1 text-[12px] text-danger">{session.error}</p>
                    ) : (
                      <div className="mt-2 max-w-sm">
                        <ProgressBar
                          value={percent}
                          indeterminate={session.status === "generating"}
                          tone={session.status === "completed" ? "jade" : "gold"}
                          label="训练进度"
                          height={4}
                        />
                      </div>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="secondary"
                      icon={<ArrowRight size={13} />}
                      onClick={() => navigate(`/training/${session.id}`)}
                    >
                      {session.status === "completed"
                        ? "查看总结"
                        : session.status === "generating"
                          ? "查看进度"
                          : session.status === "failed"
                            ? "查看详情"
                            : "继续训练"}
                    </Button>
                    <IconButton label="删除训练记录" onClick={() => setPendingDelete(session)}>
                      <Trash size={14} />
                    </IconButton>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Modal
        open={Boolean(pendingDelete)}
        onClose={() => setPendingDelete(null)}
        title="删除这条训练记录？"
        width="sm"
        description="训练会话及练习记录会被删除，已更新的知识点掌握度不受影响。"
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
                  toast.push("训练记录已删除", "success");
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
        <p className="text-[13px] text-ink-soft">
          {pendingDelete?.target_kp_names.join(" · ") || pendingDelete?.progress?.focus || "专项训练"}
        </p>
      </Modal>
    </div>
  );
}
