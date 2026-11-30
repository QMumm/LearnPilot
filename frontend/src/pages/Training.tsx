import { ArrowRight, Dumbbell, Plus, Sparkles } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";

import { useTrainingSessions } from "../api/queries";
import { PageHeader } from "../components/layout";
import { Badge, Button, Card, EmptyState, ProgressBar, Skeleton } from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { STATUS_LABELS, formatRelative } from "../lib/utils";

export function TrainingPage() {
  const navigate = useNavigate();
  const { subject } = useActiveSubject();
  const sessions = useTrainingSessions(subject?.id);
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

      {sessions.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, index) => (
            <Skeleton key={index} className="h-[84px]" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <Card className="p-2">
          <EmptyState
            icon={<Target />}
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
              <Card key={session.id} className="px-4 py-3.5">
                <div className="flex flex-wrap items-center gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Link
                        to={`/training/${session.id}`}
                        className="truncate font-serif-cn text-[15px] text-ink hover:text-accent"
                      >
                        {session.target_kp_names.length > 0
                          ? session.target_kp_names.join(" · ")
                          : progress.focus || "专项训练"}
                      </Link>
                      <Badge tone={tone}>{STATUS_LABELS[session.status] ?? session.status}</Badge>
                      {session.status === "completed" && session.summary.verdict ? (
                        <Badge tone="accent">{session.summary.verdict}</Badge>
                      ) : null}
                    </div>
                    <p className="mt-1 text-[11.5px] text-muted">
                      {total} 个环节 · 已完成 {answered} · {formatRelative(session.created_at)} ·{" "}
                      {session.mode === "explain_heavy"
                        ? "重讲解"
                        : session.mode === "drill_heavy"
                          ? "重刷题"
                          : "讲练结合"}
                    </p>
                    <div className="mt-2 max-w-sm">
                      <ProgressBar value={percent} tone={session.status === "completed" ? "jade" : "gold"} height={4} />
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<ArrowRight size={13} />}
                    onClick={() => navigate(`/training/${session.id}`)}
                  >
                    {session.status === "completed" ? "查看总结" : "继续训练"}
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}

function Target() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="8.5" stroke="currentColor" strokeWidth="1.6" />
      <circle cx="12" cy="12" r="4.5" stroke="currentColor" strokeWidth="1.6" />
      <circle cx="12" cy="12" r="1.4" fill="currentColor" />
    </svg>
  );
}
