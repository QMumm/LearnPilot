import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, CalendarDays, ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { WeeklyReport } from "../api/types";
import { MasteryBar } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import { Badge, Button, Card, ErrorNote, Skeleton } from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { formatNumber } from "../lib/utils";

export function WeeklyPage() {
  const { subject } = useActiveSubject();
  const [params, setParams] = useSearchParams();
  const offset = Number(params.get("weeks_ago"));
  const weeksAgo = Number.isInteger(offset) && offset >= 0 && offset <= 52 ? offset : 0;
  const go = (value: number) => setParams(value ? { weeks_ago: String(value) } : {});
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
  // Keep the previous page visible only while paging within the same space and week.
  return <WeeklyView key={[subject?.id, weeksAgo, zone].join("/")} weeksAgo={weeksAgo} zone={zone} go={go} />;
}

function WeeklyView({ weeksAgo, zone, go }: { weeksAgo: number; zone: string; go: (value: number) => void }) {
  const { subject, error, refetch, isLoading } = useActiveSubject();
  const [pairPage, setPairPage] = useState(1);
  const report = useQuery({
    queryKey: ["weekly", subject?.id, weeksAgo, zone, pairPage],
    enabled: !!subject,
    queryFn: () => api.weekly(subject!.id, weeksAgo, zone, pairPage),
    placeholderData: (previous) => previous,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const next = query.state.data?.refresh_at;
      return next && !query.state.error ? Math.max(60000, Date.parse(next) - Date.now() + 500) : false;
    },
  });
  const data = report.data;
  return (
    <div className="space-y-5 [overflow-wrap:anywhere]">
      <Link className="inline-flex min-h-11 items-center gap-2 text-sm text-ink-soft hover:underline" to="/">
        <ArrowLeft size={15} aria-hidden="true" /> 返回总览
      </Link>
      <PageHeader eyebrow={subject?.name} icon={<CalendarDays size={14} />} title="学习周报"
        actions={<div role="group" aria-label="选择周次" className="flex flex-wrap items-center gap-2">
          <Button size="sm" className="min-h-11" disabled={weeksAgo === 52} onClick={() => go(weeksAgo + 1)}>
            <ChevronLeft size={14} aria-hidden="true" /> 上一周
          </Button>
          <Button size="sm" className="min-h-11" disabled={!weeksAgo} onClick={() => go(0)}>本周</Button>
          <Button size="sm" className="min-h-11" disabled={!weeksAgo} onClick={() => go(weeksAgo - 1)}>
            下一周 <ChevronRight size={14} aria-hidden="true" />
          </Button>
        </div>} />
      {error ? <ErrorNote message={error.message} onRetry={refetch} /> : isLoading || report.isLoading ? (
        <div role="status"><span className="sr-only">正在读取周报</span><Skeleton className="h-52" /></div>
      ) : !subject ? <p>请先在总览选择学习空间。</p> : report.isError || !data ? (
        <ErrorNote message={report.error?.message || "无法读取学习周报"} onRetry={() => void report.refetch()} />
      ) : <>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="num break-all text-sm text-ink-soft" aria-live="polite" aria-atomic="true">
            <time>{data.week_start}</time> 至 <time>{data.week_end}</time> · {data.time_zone}
            {!weeksAgo && " · 截至目前"}
          </p>
          <Button size="sm" className="min-h-11" variant="ghost" loading={report.isFetching}
            icon={<RefreshCw size={14} />} onClick={() => void report.refetch()}>刷新周报</Button>
        </div>
        <WeekActivity data={data} />
        <div className="grid gap-5 lg:grid-cols-2">
          <PairResults data={data} busy={report.isFetching} go={setPairPage} />
          <NextSteps data={data} />
        </div>
        <p className="text-xs leading-relaxed text-muted">周报按备考计划的时区统计，未设置计划时使用设备时区。历史周报会随改分、删除记录和时区变化重新计算。</p>
      </>}
    </div>
  );
}

function WeekActivity({ data }: { data: WeeklyReport }) {
  const counts = [
    ["自测新题", data.independent.total], ["同题重做", data.repeated], ["人工评分", data.manual],
    ["专项练习", data.drills], ["错题复习", data.reviews], ["确认完成章节", data.chapters],
  ] as const;
  return (
    <Card as="section" className="paper-grid grid items-center gap-6 p-5 md:grid-cols-[1fr_1.2fr] md:p-7">
      <div>
        <h2 className="text-sm font-medium text-ink-soft">这一周独立作答覆盖的知识点</h2>
        <p className="num my-2 font-serif-cn text-4xl font-semibold text-ink">
          {data.total_kp ? <>{data.covered_kp}<span className="text-xl font-normal text-muted"> / {data.total_kp}</span></> : "暂无知识点"}
        </p>
        {!!data.total_kp && <div className="mb-3 h-2 overflow-hidden rounded-full bg-paper-deep" aria-hidden="true">
          <div className="h-full rounded-full bg-jade" style={{ width: (100 * data.covered_kp / data.total_kp) + "%" }} />
        </div>}
        <p className="text-xs leading-relaxed text-ink-soft">只统计有效自测新题和配对复测，按知识点去重。分母为当前空间的知识点总数。</p>
        {data.covered_names.length > 0 && <details className="mt-1 text-[13px] text-ink-soft">
          <summary className="cursor-pointer py-3 font-medium text-jade">查看已覆盖的知识点{data.covered_kp > data.covered_names.length && "（前 20 个）"}</summary>
          <ul className="list-inside list-disc space-y-1">
            {data.covered_names.map(name => <li key={name}>{name}</li>)}
          </ul>
        </details>}
      </div>
      <div className="space-y-3">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {counts.map(([label, value]) => <div key={label} className="border-l-2 border-line pl-3">
            <dt className="text-xs text-muted">{label}</dt>
            <dd className="num mt-1 text-xl font-medium text-ink">{value}</dd>
          </div>)}
        </dl>
        <p className="text-[13px] text-ink-soft">{data.independent.total
          ? "自测新题中有 " + data.independent.full_marks + " 题满分。" : "这一周还没有可统计的自测新题。"}</p>
        {data.incomplete_exams > 0 && <Link className="inline-block text-[13px] text-accent hover:underline" to="/exams">
          {data.incomplete_exams} 份试卷尚未完整评分，查看进度 →
        </Link>}
      </div>
    </Card>
  );
}

function PairResults({ data, busy, go }: { data: WeeklyReport; busy: boolean; go: (page: number) => void }) {
  const { pairs, pair_total: total, pair_page: page, pair_page_size: size } = data;
  const pages = Math.ceil(total / size);
  return (
    <Card as="section" className="min-w-0 p-5">
      <SectionTitle title="七天复测表现" description="对比同一知识点的首答与至少 7 天后的同难度新题，按复测日期统计。" />
      {!total ? <p className="text-sm leading-relaxed text-ink-soft">这一周没有有效配对，暂时无法判断变化。人工改分和同题重做不参与比较。</p> : <>
        <p className="text-sm font-medium text-ink">共 {total} 组 · {data.pair_improved} 组从失分到满分 · {data.pair_lost} 组从满分到失分</p>
        {page > pages ? <div className="mt-3 space-y-2">
          <p role="status" className="text-sm text-ink-soft">复测记录已变化，这一页已没有结果。</p>
          <Button size="sm" className="min-h-11" disabled={busy} onClick={() => go(1)}>返回复测首页</Button>
        </div> : pages > 1 && <nav aria-label="复测明细分页" className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <Button size="sm" className="min-h-11" disabled={busy || page === 1} onClick={() => go(page - 1)}>上一页</Button>
          <span className="num text-xs text-ink-soft" role="status">{busy ? "读取中…" : `第 ${page} / ${pages} 页`}</span>
          <Button size="sm" className="min-h-11" disabled={busy || page === pages} onClick={() => go(page + 1)}>下一页</Button>
        </nav>}
        <ul aria-label="复测明细" aria-busy={busy} className="mt-2 divide-y divide-line">
          {pairs.map((pair, index) => <li key={index} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
            <span className="min-w-0 [overflow-wrap:anywhere]">{pair.kp_name} · 难度 {pair.difficulty}</span>
            <Badge tone={pair.retest_full ? "jade" : "gold"}>{pair.initial_full ? "满分" : "失分"} → {pair.retest_full ? "满分" : "失分"}</Badge>
          </li>)}
        </ul>
        <p className="mt-2 text-xs leading-relaxed text-muted">仅展示已配对题目的结果，样本有限，不能据此预测考试成绩。</p>
      </>}
    </Card>
  );
}

function NextSteps({ data }: { data: WeeklyReport }) {
  const actions = [];
  if (data.due_reviews) actions.push(["/reviews", "复习 " + data.due_reviews + " 道到期错题"]);
  if (data.due_retests) actions.push(["/training", "查看 " + data.due_retests + " 项到期复测"]);
  if (!actions.length && !data.weakest.length) actions.push(data.total_kp
    ? ["/exams/new", "用新题检查掌握情况"] : ["/materials", "先从导入资料开始"]);
  return (
    <Card as="section" className="min-w-0 p-5">
      <SectionTitle title="现在可以做什么" description="按当前到期任务和掌握度推荐，切换周次时保持不变。" />
      {actions.map(([to, label]) => <Link key={to} to={to} className="flex min-h-11 items-center justify-between gap-2 text-sm font-medium text-accent hover:underline">
        {label} <ArrowRight size={15} aria-hidden="true" />
      </Link>)}
      {data.weakest.length > 0 && <>
        <h3 className="mt-3 text-xs text-muted">当前掌握度低于 70 分的优先训练项，最多 5 个</h3>
        <ul className="divide-y divide-line">
          {data.weakest.map((point) => <li key={point.kp_id}>
            <Link to={"/weakness?focus=" + encodeURIComponent(point.kp_id)} className="flex items-center gap-4 py-3 text-sm text-ink hover:underline">
              <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">{point.kp_name} · {formatNumber(point.score)} 分
                <MasteryBar score={point.score} measured showValue={false} className="mt-2" />
              </div>
              <span className="shrink-0 text-accent">训练 →</span>
            </Link>
          </li>)}
        </ul>
      </>}
    </Card>
  );
}
