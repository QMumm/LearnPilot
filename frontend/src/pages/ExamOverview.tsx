import {
  ArrowLeft,
  ArrowRight,
  Brain,
  CircleAlert,
  Clock,
  Play,
  RefreshCw,
  Sparkles,
  Target,
} from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useExam, useRegenerateExam, useStartAttempt } from "../api/queries";
import { ScoreRing } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import {
  DIFFICULTY_LABELS,
  QUESTION_TYPE_LABELS,
  STATUS_LABELS,
  cn,
  formatDate,
  formatDuration,
  formatNumber,
  formatPercent,
} from "../lib/utils";

export function ExamOverviewPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const toast = useToast();
  const exam = useExam(id);
  const start = useStartAttempt();
  const regenerate = useRegenerateExam();

  if (exam.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-52" />
      </div>
    );
  }

  if (exam.isError || !exam.data) {
    return (
      <Card className="p-8">
        <EmptyState
          title="试卷不存在"
          description="它可能已被删除，或链接有误。"
          action={<Button onClick={() => navigate("/exams")}>返回试卷列表</Button>}
        />
      </Card>
    );
  }

  const data = exam.data;
  const latest = data.latest_attempt;
  const typeCounts = data.questions.reduce<Record<string, number>>((acc, question) => {
    acc[question.type] = (acc[question.type] ?? 0) + 1;
    return acc;
  }, {});

  const begin = async () => {
    try {
      const detail = await start.mutateAsync(data.id);
      navigate(`/attempts/${detail.attempt.id}/play`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  if (data.status === "generating") {
    return (
      <div className="space-y-6">
        <Breadcrumb id={data.id} title={data.title} />
        <Card className="p-8">
          <div className="mx-auto max-w-lg text-center">
            <span className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-gold-soft text-gold">
              <Sparkles size={20} className="animate-pulse" />
            </span>
            <h2 className="font-serif-cn text-[20px] text-ink">AI 正在命题</h2>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-soft">
              正在检索资料原文、按题型生成题目，并校验选项与答案的一致性。页面会自动刷新。
            </p>
            <div className="mt-5">
              <ProgressBar value={62} tone="gold" />
            </div>
            <p className="mt-2 text-[12px] text-muted">题量 {data.question_count || "生成中"} · 请稍候</p>
          </div>
        </Card>
      </div>
    );
  }

  if (data.status === "failed") {
    return (
      <div className="space-y-6">
        <Breadcrumb id={data.id} title={data.title} />
        <ErrorNote message={data.error || "生成失败，请重试。"} />
        <Card className="p-8">
          <EmptyState
            icon={<CircleAlert size={20} />}
            title="这份试卷没有生成成功"
            description="可能原因：资料解析未完成、知识点不足，或模型调用失败。可以调整题型后重新生成。"
            action={
              <div className="flex gap-2">
                <Button
                  variant="primary"
                  icon={<RefreshCw size={14} />}
                  loading={regenerate.isPending}
                  onClick={() => void regenerate.mutateAsync(data.id)}
                >
                  重新生成
                </Button>
                <Button onClick={() => navigate("/exams/new")}>调整配置</Button>
              </div>
            }
          />
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <Breadcrumb id={data.id} title={data.title} />

      <PageHeader
        eyebrow="试卷详情"
        title={data.title}
        description={`${data.question_count} 题 · 满分 ${formatNumber(data.total_points)} · ${
          data.time_limit_sec > 0 ? `限时 ${Math.round(data.time_limit_sec / 60)} 分钟` : "不限时"
        } · 生成于 ${formatDate(data.created_at)}`}
        actions={
          <>
            <Button
              variant="ghost"
              icon={<RefreshCw size={14} />}
              loading={regenerate.isPending}
              onClick={async () => {
                try {
                  await regenerate.mutateAsync(data.id);
                  toast.push("已重新生成", "success");
                } catch (error) {
                  toast.push((error as Error).message, "error");
                }
              }}
            >
              重新生成
            </Button>
            {latest && latest.status === "graded" ? (
              <Button
                variant="secondary"
                icon={<Target size={14} />}
                onClick={() => navigate(`/attempts/${latest.id}/report`)}
              >
                查看上次报告
              </Button>
            ) : null}
            <Button
              variant="primary"
              icon={<Play size={14} />}
              loading={start.isPending}
              onClick={() => void begin()}
            >
              {latest?.status === "in_progress" ? "继续作答" : "开始作答"}
            </Button>
          </>
        }
      />

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card className="p-5">
          <SectionTitle title="试卷结构" description="题目由资料原文支撑，答案与解析在交卷后可见。" />
          <div className="grid gap-2.5 sm:grid-cols-2">
            {Object.entries(typeCounts).map(([type, count]) => (
              <div
                key={type}
                className="flex items-center justify-between rounded-md border border-line bg-paper-soft px-3.5 py-2.5"
              >
                <span className="text-[13px] text-ink-soft">
                  {QUESTION_TYPE_LABELS[type as keyof typeof QUESTION_TYPE_LABELS] ?? type}
                </span>
                <span className="num text-[13px] text-ink">{count} 题</span>
              </div>
            ))}
          </div>

          <div className="mt-5">
            <p className="mb-2 flex items-center gap-1.5 text-[11px] uppercase tracking-[0.14em] text-muted">
              <Brain size={12} /> 覆盖知识点
            </p>
            <div className="flex flex-wrap gap-1.5">
              {data.kp_names.length === 0 ? (
                <span className="text-[12px] text-muted">未标注</span>
              ) : (
                data.kp_names.map((name) => (
                  <Badge key={name} tone="neutral">
                    {name}
                  </Badge>
                ))
              )}
            </div>
          </div>

          <div className="mt-5 space-y-1.5">
            {data.questions.slice(0, 8).map((question) => (
              <div key={question.id} className="flex items-center gap-3 rounded px-1 py-1.5">
                <span className="num w-6 text-[12px] text-muted">{question.ordinal}</span>
                <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink-soft">
                  {question.stem.replace(/\n/g, " ")}
                </span>
                <Badge tone="neutral">{QUESTION_TYPE_LABELS[question.type]}</Badge>
                <span className="text-[11.5px] text-muted">{DIFFICULTY_LABELS[question.difficulty] ?? ""}</span>
              </div>
            ))}
            {data.questions.length > 8 ? (
              <p className="px-1 pt-1 text-[11.5px] text-muted">
                还有 {data.questions.length - 8} 道题，开始作答后查看。
              </p>
            ) : null}
          </div>
        </Card>

        <div className="space-y-4">
          <Card className="p-5">
            <SectionTitle title="作答记录" />
            {!latest ? (
              <p className="py-4 text-[12.5px] text-muted">还没有作答记录，开始你的第一次自测。</p>
            ) : (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <Badge
                    tone={latest.status === "graded" ? "jade" : latest.status === "grading" ? "gold" : "neutral"}
                  >
                    {STATUS_LABELS[latest.status] ?? latest.status}
                  </Badge>
                  <span className="flex items-center gap-1 text-[11.5px] text-muted">
                    <Clock size={12} /> {formatDuration(latest.duration_sec)}
                  </span>
                </div>
                {latest.status === "graded" ? (
                  <div className="flex items-center gap-4">
                    <ScoreRing score={latest.score} max={latest.max_score} size={104} label="分" />
                    <div className="space-y-1 text-[12px] text-muted">
                      <p>
                        正确率 <span className="num text-ink">{formatPercent(latest.accuracy)}</span>
                      </p>
                      <p>交卷 {formatDate(latest.submitted_at)}</p>
                      <Link
                        to={`/attempts/${latest.id}/report`}
                        className="inline-flex items-center gap-1 text-accent hover:underline"
                      >
                        查看逐题解析 <ArrowRight size={12} />
                      </Link>
                    </div>
                  </div>
                ) : (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => navigate(`/attempts/${latest.id}/play`)}
                  >
                    继续作答
                  </Button>
                )}
              </div>
            )}
          </Card>

          <Card className="bg-paper-deep/40 p-4">
            <p className="text-[12px] leading-relaxed text-ink-soft">
              <span className="font-medium text-ink">判分说明：</span>
              客观题即时自动判分；简答与计算题由 AI 按评分要点给分，若调用失败可手动补分。
            </p>
          </Card>
        </div>
      </div>
    </div>
  );
}

function Breadcrumb({ title }: { id: string; title: string }) {
  return (
    <div className="flex items-center gap-2 text-[12px] text-muted">
      <Link to="/exams" className="inline-flex items-center gap-1 hover:text-ink">
        <ArrowLeft size={13} /> 试卷
      </Link>
      <span>/</span>
      <span className={cn("truncate text-ink-soft")}>{title}</span>
    </div>
  );
}
