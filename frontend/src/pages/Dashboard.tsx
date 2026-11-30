import {
  ArrowRight,
  BookOpen,
  Brain,
  FileText,
  GraduationCap,
  Sparkles,
  Target,
  TrendingUp,
  Upload,
} from "lucide-react";
import { useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useDiagnostics, useExams, useOverview, useReviews } from "../api/queries";
import type { Exam } from "../api/types";
import { BarList, CoverageMeter, MasteryBar, ScoreRing } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import { Badge, Button, Card, EmptyState, Skeleton } from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import {
  ERROR_TAG_ORDER,
  STATUS_LABELS,
  cn,
  formatDate,
  formatNumber,
  formatPercent,
  masteryTone,
} from "../lib/utils";

function StatCard({
  label,
  value,
  suffix,
  icon,
  tone = "ink",
  hint,
}: {
  label: string;
  value: string;
  suffix?: string;
  icon: React.ReactNode;
  tone?: "ink" | "jade" | "accent" | "gold";
  hint?: string;
}) {
  const tones = {
    ink: "text-ink",
    jade: "text-jade",
    accent: "text-accent",
    gold: "text-gold",
  };
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between">
        <span className="text-[12px] text-muted">{label}</span>
        <span className={cn("opacity-70", tones[tone])}>{icon}</span>
      </div>
      <p className={cn("num mt-2 font-serif-cn text-[26px] leading-none", tones[tone])}>
        {value}
        {suffix ? <span className="ml-1 text-[12px] font-normal text-muted">{suffix}</span> : null}
      </p>
      {hint ? <p className="mt-1.5 text-[11.5px] text-muted">{hint}</p> : null}
    </Card>
  );
}

function ExamRow({ exam }: { exam: Exam }) {
  const tone =
    exam.status === "ready" ? "jade" : exam.status === "failed" ? "danger" : "gold";
  return (
    <Link
      to={`/exams/${exam.id}`}
      className="group flex items-center justify-between gap-3 rounded-md px-2 py-2.5 transition-colors hover:bg-paper-deep/60"
    >
      <div className="min-w-0">
        <p className="truncate text-[13.5px] text-ink">{exam.title}</p>
        <p className="mt-0.5 text-[11.5px] text-muted">
          {exam.question_count} 题 · {formatNumber(exam.total_points)} 分 · {formatDate(exam.created_at)}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Badge tone={tone}>{STATUS_LABELS[exam.status] ?? exam.status}</Badge>
        <ArrowRight size={14} className="text-muted transition-transform group-hover:translate-x-0.5" />
      </div>
    </Link>
  );
}

export function DashboardPage() {
  const navigate = useNavigate();
  const { subject } = useActiveSubject();
  const overview = useOverview();
  const exams = useExams(subject?.id);
  const diagnostics = useDiagnostics(subject?.id);
  const reviews = useReviews(subject?.id, { status: "due", page_size: 1 });

  const weakest = diagnostics.data?.weakest ?? overview.data?.weakest ?? [];
  const tags = useMemo(() => {
    const distribution = diagnostics.data?.tag_distribution ?? overview.data?.tag_distribution ?? {};
    return ERROR_TAG_ORDER.map((tag) => ({ label: tag, value: distribution[tag] ?? 0 })).filter(
      (item) => item.value > 0,
    );
  }, [diagnostics.data, overview.data]);

  const recentExams = (exams.data ?? overview.data?.recent_exams ?? []).slice(0, 5);
  const loading = overview.isLoading;
  const noMaterials = (overview.data?.material_count ?? 0) === 0;
  const mastery = diagnostics.data?.overall_mastery ?? 0;
  const measured = diagnostics.data?.measured_kp_count ?? 0;

  return (
    <div className="space-y-7">
      <PageHeader
        eyebrow="学习驾驶舱"
        title={subject ? `${subject.name} · 今日推进` : "开始你的学习闭环"}
        description="导入资料，让 AI 依据原文出卷；作答后自动判分，定位薄弱知识点，再生成针对性的专项训练。"
        icon={<Sparkles size={12} />}
        actions={
          <>
            <Button icon={<BookOpen size={15} />} onClick={() => navigate("/reviews")}>
              错题复习{reviews.data ? ` · ${reviews.data.stats.due} 题到期` : ""}
            </Button>
            <Button
              variant="secondary"
              icon={<Upload size={15} />}
              onClick={() => navigate("/materials?import=1")}
            >
              导入资料
            </Button>
            <Button
              variant="primary"
              icon={<Sparkles size={15} />}
              onClick={() => navigate("/exams/new")}
              disabled={noMaterials}
            >
              生成自测卷
            </Button>
          </>
        }
      />

      <Card className="paper-grid relative overflow-hidden p-6 md:p-7">
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="max-w-xl">
            <p className="text-[11px] uppercase tracking-[0.2em] text-muted">Learn · Test · Fix</p>
            <h2 className="mt-2 font-serif-cn text-[22px] leading-snug text-ink md:text-[25px]">
              把资料变成题目，把错题变成路线图。
            </h2>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-soft">
              {noMaterials
                ? "第一步：导入 PDF / Word / PPT / Excel 或直接粘贴文本，系统会切分内容并抽取知识点。"
                : diagnostics.data?.headline ??
                  "还没有作答数据，先做一份自测卷，掌握度画像会自动建立。"}
            </p>
            <div className="mt-5 flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2 rounded-md border border-line bg-paper-soft px-3 py-1.5 text-[12px] text-ink-soft">
                <span className={cn("h-1.5 w-1.5 rounded-full", overview.data?.offline ? "bg-gold" : "bg-jade")} />
                {overview.data?.provider_label ?? "读取中"}
              </div>
              {measured > 0 ? (
                <div className="w-40">
                  <CoverageMeter measured={measured} total={diagnostics.data?.total_kp_count ?? 0} />
                </div>
              ) : null}
            </div>
          </div>

          <div className="flex items-center gap-6">
            <div className="text-center">
              <ScoreRing
                score={mastery}
                max={100}
                size={132}
                label="掌握度"
                tone={mastery >= 80 ? "jade" : mastery >= 60 ? "gold" : "danger"}
              />
            </div>
            <div className="hidden space-y-2 text-[12px] text-muted sm:block">
              <p className="flex items-center gap-1.5">
                <Target size={13} /> 弱点 {weakest.length} 个
              </p>
              <p className="flex items-center gap-1.5">
                <BookOpen size={13} /> 知识点 {overview.data?.kp_count ?? 0} 个
              </p>
              <p className="flex items-center gap-1.5">
                <FileText size={13} /> 试卷 {overview.data?.exam_count ?? 0} 份
              </p>
            </div>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {loading ? (
          Array.from({ length: 4 }).map((_, index) => <Skeleton key={index} className="h-[104px]" />)
        ) : (
          <>
            <StatCard
              label="学习资料"
              value={String(overview.data?.material_count ?? 0)}
              suffix="份"
              icon={<BookOpen size={16} />}
              hint={`${overview.data?.ready_material_count ?? 0} 份已解析就绪`}
            />
            <StatCard
              label="知识点"
              value={String(overview.data?.kp_count ?? 0)}
              suffix="个"
              icon={<Brain size={16} />}
              tone="jade"
              hint="由 AI 从资料中抽取"
            />
            <StatCard
              label="已完成试卷"
              value={String(overview.data?.attempt_count ?? 0)}
              suffix="次"
              icon={<GraduationCap size={16} />}
              tone="accent"
            />
            <StatCard
              label="平均正确率"
              value={formatPercent(overview.data?.average_accuracy ?? 0)}
              icon={<TrendingUp size={16} />}
              tone="gold"
              hint="所有已判分试卷"
            />
          </>
        )}
      </div>

      {noMaterials ? (
        <Card className="p-2">
          <EmptyState
            icon={<Sparkles size={20} />}
            title="还没有学习资料"
            description="支持 PDF、Word、PowerPoint、Excel、TXT / Markdown，也可以直接粘贴一段文本。导入后 AI 会自动切分并抽取知识点。"
            action={
              <Button variant="primary" icon={<Upload size={15} />} onClick={() => navigate("/materials?import=1")}>
                导入第一份资料
              </Button>
            }
          />
        </Card>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[1.35fr_1fr]">
          <Card className="p-5">
            <SectionTitle
              title="薄弱知识点"
              description={
                weakest.length > 0
                  ? "按掌握度从低到高排序，点击进入专项训练。"
                  : "完成一次自测后，这里会显示最需要补的知识点。"
              }
              action={
                <Link to="/weakness" className="text-[12px] text-ink-soft hover:text-ink">
                  查看全部 →
                </Link>
              }
            />
            {weakest.length === 0 ? (
              <EmptyState
                className="py-10"
                title="暂无掌握度数据"
                description="生成并完成一份自测卷后，系统会按知识点统计你的正确率。"
                action={
                  <Button size="sm" variant="secondary" onClick={() => navigate("/exams/new")}>
                    去生成自测卷
                  </Button>
                }
              />
            ) : (
              <ul className="mt-2 divide-y divide-line/70">
                {weakest.slice(0, 5).map((item) => (
                  <li key={item.kp_id} className="flex items-center gap-3 py-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-3">
                        <p className="truncate text-[13.5px] text-ink">{item.kp_name}</p>
                        <Badge tone={masteryTone(item.score)}>{item.level}</Badge>
                      </div>
                      <MasteryBar score={item.score} className="mt-1.5" />
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => navigate(`/weakness?focus=${item.kp_id}`)}
                    >
                      训练
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <div className="space-y-5">
            <Card className="p-5">
              <SectionTitle title="错误类型分布" description="来自已判分试卷的归因统计。" />
              {tags.length === 0 ? (
                <p className="py-6 text-center text-[12.5px] text-muted">还没有错题归因数据。</p>
              ) : (
                <BarList items={tags} tone="danger" />
              )}
            </Card>

            <Card className="p-5">
              <SectionTitle
                title="最近试卷"
                action={
                  <Link to="/exams" className="text-[12px] text-ink-soft hover:text-ink">
                    全部 →
                  </Link>
                }
              />
              {recentExams.length === 0 ? (
                <p className="py-6 text-center text-[12.5px] text-muted">还没有生成过试卷。</p>
              ) : (
                <div className="-mx-2 divide-y divide-line/70">
                  {recentExams.map((exam) => (
                    <ExamRow key={exam.id} exam={exam} />
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
