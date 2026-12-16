import {
  ArrowRight,
  BookOpen,
  Brain,
  Check,
  Dumbbell,
  FileText,
  GraduationCap,
  Sparkles,
  Target,
  TrendingUp,
  Upload,
} from "lucide-react";
import { useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useOverview } from "../api/queries";
import { studyPlan } from "../lib/study-plan";
import type { Exam } from "../api/types";
import { BarList, CoverageMeter, MasteryBar, ScoreRing } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import { StudyCalendarPanel } from "../components/study-calendar";
import { Badge, Button, Card, EmptyState, ErrorNote, Skeleton } from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import {
  ERROR_TAG_ORDER,
  cn,
  examStatusLabel,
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
  to,
}: {
  label: string;
  value: string;
  suffix?: string;
  icon: React.ReactNode;
  tone?: "ink" | "jade" | "accent" | "gold";
  hint?: string;
  to: string;
}) {
  const tones = {
    ink: "text-ink",
    jade: "text-jade",
    accent: "text-accent",
    gold: "text-gold",
  };
  const iconBg = {
    ink: "bg-paper-deep text-ink-soft",
    jade: "bg-jade-soft/80 text-jade",
    accent: "bg-accent-soft/80 text-accent",
    gold: "bg-gold-soft/80 text-gold",
  };
  return (
    <Link to={to} className="group block">
      <Card className="paper-card-hover h-full p-4">
        <div className="flex items-start justify-between gap-2">
          <span className="text-[12px] font-medium text-muted">{label}</span>
          <span className={cn("flex h-7 w-7 items-center justify-center rounded-lg transition-transform duration-150 group-hover:scale-105", iconBg[tone])}>
            {icon}
          </span>
        </div>
        <p className={cn("num mt-2.5 font-serif-cn text-[27px] font-semibold leading-none", tones[tone])}>
          {value}
          {suffix ? <span className="ml-1 font-sans-cn text-[12px] font-normal text-muted">{suffix}</span> : null}
        </p>
        {hint ? <p className="mt-2 truncate text-[11.5px] text-muted">{hint}</p> : null}
      </Card>
    </Link>
  );
}

function ExamRow({ exam }: { exam: Exam }) {
  const tone =
    exam.status === "ready" ? "jade" : exam.status === "failed" ? "danger" : "gold";
  return (
    <Link
      to={`/exams/${exam.id}`}
      className="group flex items-center justify-between gap-3 rounded-lg px-2.5 py-2.5 transition-colors hover:bg-paper-deep/65"
    >
      <div className="min-w-0">
        <p className="truncate text-[13.5px] font-medium text-ink group-hover:text-accent">{exam.title}</p>
        <p className="mt-0.5 text-[11.5px] text-muted">
          {exam.question_count} 题 · {formatNumber(exam.total_points)} 分 · {formatDate(exam.created_at)}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Badge tone={tone}>{examStatusLabel(exam.status)}</Badge>
        <ArrowRight size={14} className="text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-ink" />
      </div>
    </Link>
  );
}

export function DashboardPage() {
  const navigate = useNavigate();
  const { subject, isLoading: subjectsLoading, error: subjectsError, refetch: refetchSubjects } = useActiveSubject();
  const readySubject = Boolean(subject?.id);
  const overview = useOverview(subject?.id, readySubject, true);
  const [nextStep, ...laterSteps] = overview.data && !overview.isError ? studyPlan(overview.data) : [];

  const weakest = overview.data?.weakest ?? [];
  const weakCount = overview.data?.weak_kp_count ?? weakest.length;
  const tags = useMemo(() => {
    const distribution = overview.data?.tag_distribution ?? {};
    return ERROR_TAG_ORDER.map((tag) => ({ label: tag, value: distribution[tag] ?? 0 })).filter(
      (item) => item.value > 0,
    );
  }, [overview.data]);

  const recentExams = overview.data?.recent_exams ?? [];
  const loading = subjectsLoading || overview.isLoading;
  const readyMaterialCount = overview.data?.ready_material_count ?? 0;
  const materialCount = overview.data?.material_count ?? 0;
  const noMaterials = materialCount === 0;
  const noReadyMaterials = readyMaterialCount === 0;
  const mastery = overview.data?.overall_mastery ?? 0;
  const measured = overview.data?.measured_kp_count ?? 0;
  const totalKps = overview.data?.kp_count ?? 0;
  const attemptCount = overview.data?.attempt_count ?? 0;
  const dueReviews = overview.data?.due_review_count ?? 0;

  const loopSteps = [
    {
      label: "导入资料",
      done: readyMaterialCount > 0,
      meta: readyMaterialCount > 0 ? `${readyMaterialCount} 份就绪` : "第一步",
      to: "/materials?import=1",
    },
    {
      label: "生成自测卷",
      done: (overview.data?.exam_count ?? 0) > 0,
      meta: (overview.data?.exam_count ?? 0) > 0 ? `${overview.data?.exam_count} 份试卷` : "AI 命题",
      to: noReadyMaterials ? "/materials?import=1" : "/exams/new",
    },
    {
      label: "判分诊断",
      done: attemptCount > 0,
      meta: attemptCount > 0 ? `${attemptCount} 次作答` : "建立画像",
      to: "/weakness",
    },
    {
      label: "错题复习",
      done: attemptCount > 0 && dueReviews === 0,
      meta: dueReviews > 0 ? `${dueReviews} 题到期` : "间隔巩固",
      to: "/reviews",
      highlight: dueReviews > 0,
    },
    {
      label: "专项训练",
      done: measured > 0 && weakCount === 0,
      meta: weakCount > 0 ? `${weakCount} 个待补` : "变式练习",
      to: "/training",
    },
  ];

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
              错题复习{overview.data ? ` · ${dueReviews} 题到期` : ""}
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
              disabled={noReadyMaterials}
            >
              生成自测卷
            </Button>
          </>
        }
      />

      {subjectsError ? (
        <ErrorNote message={subjectsError.message} onRetry={refetchSubjects} />
      ) : overview.isError ? (
        <ErrorNote message={(overview.error as Error).message} onRetry={() => void overview.refetch()} />
      ) : null}

      <Card className="paper-grid relative overflow-hidden p-6 md:p-7">
        <div className="flex flex-wrap items-center justify-between gap-6">
          <div className="min-w-0 max-w-xl flex-1 basis-80 [overflow-wrap:anywhere]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-pill border border-line bg-paper-soft/90 px-2.5 py-0.5 text-[11px] font-medium text-ink-soft">
                <span className={cn("h-1.5 w-1.5 rounded-full", overview.data?.offline ? "bg-gold" : "bg-jade")} />
                {overview.data?.provider_label ?? "读取中"}
              </span>
              {dueReviews > 0 ? (
                <Link
                  to="/reviews"
                  className="inline-flex items-center gap-1 rounded-pill border border-accent/25 bg-accent-soft/80 px-2.5 py-0.5 text-[11px] font-medium text-accent transition-colors hover:bg-accent-soft"
                >
                  {dueReviews} 道错题今日到期 →
                </Link>
              ) : null}
            </div>
            {nextStep ? (
              <section aria-label="今日学习建议" className="mt-3">
                <h2 className="line-clamp-3 font-serif-cn text-[23px] leading-snug text-ink md:text-[26px]" title={nextStep.title}>{nextStep.title}</h2>
                <p className="mt-2 text-[13.5px] leading-relaxed text-ink-soft">{nextStep.reason}</p>
                <Link to={nextStep.to} className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-lg bg-ink px-4 text-[13px] font-medium text-white hover:underline">
                  {nextStep.action} <ArrowRight size={15} />
                </Link>
                {laterSteps.length > 0 && (
                  <ol className="mt-2 text-[13px] text-ink-soft">
                    {laterSteps.map((step, index) => (
                      <li key={step.to}>
                        <Link className="inline-flex min-h-11 max-w-full items-center gap-2 hover:underline" to={step.to}>
                          <span className="num text-muted">{index + 2}.</span> <span className="truncate">{step.title}</span>
                        </Link>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            ) : loading ? <Skeleton className="mt-3 h-24" /> : null}
            {measured > 0 ? (
              <div className="mt-4 max-w-xs">
                <CoverageMeter measured={measured} total={totalKps} />
              </div>
            ) : null}
          </div>

          <div className="flex items-center gap-5">
            <div className="text-center">
              <ScoreRing
                score={mastery}
                max={100}
                size={136}
                label="掌握度"
                tone={mastery >= 80 ? "jade" : mastery >= 60 ? "gold" : measured > 0 ? "danger" : "ink"}
              />
              {subject && <Link to="/weekly" className="inline-flex min-h-11 items-center gap-1.5 text-[13px] font-medium text-accent hover:underline">
                学习周报 <ArrowRight size={14} aria-hidden="true" />
              </Link>}
            </div>
            <div className="hidden space-y-2.5 border-l border-line/80 pl-5 text-[12.5px] text-muted sm:block">
              <p className="flex items-center gap-2">
                <Target size={13} className="text-accent" />
                <span>弱点 <strong className="num font-medium text-ink">{weakCount}</strong> 个</span>
              </p>
              <p className="flex items-center gap-2">
                <Brain size={13} className="text-jade" />
                <span>知识点 <strong className="num font-medium text-ink">{totalKps}</strong> 个</span>
              </p>
              <p className="flex items-center gap-2">
                <FileText size={13} className="text-ink-soft" />
                <span>试卷 <strong className="num font-medium text-ink">{overview.data?.exam_count ?? 0}</strong> 份</span>
              </p>
            </div>
          </div>
        </div>

        <div className="mt-6 grid grid-cols-2 gap-2 border-t border-line/80 pt-4 sm:grid-cols-5">
          {loopSteps.map((step, index) => (
            <Link
              key={step.label}
              to={step.to}
              className={cn(
                "group flex items-center gap-2.5 rounded-lg border px-3 py-2 transition-colors",
                step.highlight
                  ? "border-accent/35 bg-accent-soft/45 hover:bg-accent-soft/70"
                  : step.done
                    ? "border-jade/25 bg-jade-soft/35 hover:bg-jade-soft/55"
                    : "border-line/80 bg-paper-soft/80 hover:border-line-strong hover:bg-paper-soft",
              )}
            >
              <span
                className={cn(
                  "num flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10.5px] font-medium",
                  step.done
                    ? "bg-jade text-white"
                    : step.highlight
                      ? "bg-accent text-white"
                      : "bg-paper-deep text-muted",
                )}
              >
                {step.done ? <Check size={11} strokeWidth={3} /> : index + 1}
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[12px] font-medium text-ink">{step.label}</span>
                <span className={cn("block truncate text-[10.5px]", step.highlight ? "text-accent" : "text-muted")}>
                  {step.meta}
                </span>
              </span>
            </Link>
          ))}
        </div>
      </Card>

      {subject && overview.data && !overview.isError && (
        <StudyCalendarPanel key={subject.id} subjectId={subject.id} plan={overview.data.study_plan} />
      )}

      <div className="stagger grid grid-cols-2 gap-3 md:grid-cols-4">
        {loading ? (
          Array.from({ length: 4 }).map((_, index) => <Skeleton key={index} className="h-[108px]" />)
        ) : (
          <>
            <StatCard
              to="/materials"
              label="学习资料"
              value={String(materialCount)}
              suffix="份"
              icon={<BookOpen size={15} />}
              hint={`${readyMaterialCount} 份已解析就绪`}
            />
            <StatCard
              to="/weakness"
              label="知识点"
              value={String(overview.data?.kp_count ?? 0)}
              suffix="个"
              icon={<Brain size={15} />}
              tone="jade"
              hint={measured > 0 ? `已评测 ${measured} 个` : "由 AI 从资料中抽取"}
            />
            <StatCard
              to="/exams"
              label="已完成试卷"
              value={String(attemptCount)}
              suffix="次"
              icon={<GraduationCap size={15} />}
              tone="accent"
              hint={`共 ${overview.data?.exam_count ?? 0} 份试卷`}
            />
            <StatCard
              to="/weakness"
              label="平均正确率"
              value={attemptCount > 0 ? formatPercent(overview.data?.average_accuracy ?? 0) : "—"}
              icon={<TrendingUp size={15} />}
              tone="gold"
              hint={attemptCount > 0 ? "当前空间已判分试卷" : "完成首次作答后显示"}
            />
          </>
        )}
      </div>

      {loading ? (
        <Skeleton className="h-44" />
      ) : noMaterials ? (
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
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
          <Card className="p-5">
            <SectionTitle
              title="薄弱知识点"
              description={
                weakest.length > 0
                  ? "按掌握度与权重排序，点击即可定向进入专项训练。"
                  : "仅展示已测且掌握度低于 70 分的知识点。"
              }
              action={
                <Link to="/weakness" className="text-[12px] font-medium text-ink-soft hover:text-accent">
                  查看全部 →
                </Link>
              }
            />
            {weakest.length === 0 ? (
              <EmptyState
                className="py-10"
                title={measured ? "已测知识点暂无薄弱项" : "暂无掌握度数据"}
                description={measured ? "可以换一组题目，检验能否独立解答。" : "完成一份自测卷后，系统会按知识点统计掌握度。"}
                action={
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={noReadyMaterials}
                    onClick={() => navigate("/exams/new")}
                  >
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
                        <p className="truncate text-[13.5px] font-medium text-ink">{item.kp_name}</p>
                        <Badge tone={masteryTone(item.score)}>{item.level}</Badge>
                      </div>
                      <MasteryBar score={item.score} measured={item.attempts > 0} className="mt-1.5" />
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Dumbbell size={13} />}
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
                  <Link to="/exams" className="text-[12px] font-medium text-ink-soft hover:text-accent">
                    全部 →
                  </Link>
                }
              />
              {recentExams.length === 0 ? (
                <p className="py-6 text-center text-[12.5px] text-muted">还没有生成过试卷。</p>
              ) : (
                <div className="-mx-2.5 divide-y divide-line/70">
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
