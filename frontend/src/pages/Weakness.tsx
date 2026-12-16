import { Check, Dumbbell, Search, Target, TrendingUp, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { useCreateTraining, useDiagnostics } from "../api/queries";
import type { Mastery } from "../api/types";
import { CoverageMeter, MasteryBar, ScoreRing, Sparkline } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Input,
  Segmented,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn, formatRelative, masteryTone } from "../lib/utils";

type LevelFilter = "all" | "weak" | "unmeasured" | "solid";

function KpRow({
  item,
  selected,
  onToggle,
}: {
  item: Mastery;
  selected: boolean;
  onToggle: () => void;
}) {
  return (
    <div
      onClick={(event) => {
        if ((event.target as HTMLElement).closest("button")) return;
        onToggle();
      }}
      className={cn(
        "group flex cursor-pointer items-center gap-3 px-4 py-3 transition-colors",
        selected ? "bg-accent-soft/45" : "hover:bg-paper-deep/35",
      )}
    >
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={selected}
        aria-label={`选择 ${item.kp_name}`}
        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg transition-colors hover:bg-paper-deep/70"
      >
        <span
          className={cn(
            "flex h-4 w-4 items-center justify-center rounded-[4px] border transition-colors",
            selected ? "border-accent bg-accent text-white" : "border-line-strong bg-paper-soft",
          )}
        >
          {selected ? <Check size={11} strokeWidth={3} /> : null}
        </span>
      </button>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="truncate text-[13.5px] font-medium text-ink">{item.kp_name}</span>
          <Badge tone={item.level === "未测" ? "neutral" : masteryTone(item.score)}>{item.level}</Badge>
          <span className="num text-[11px] text-muted">
            {item.attempts > 0 ? `${item.correct}/${item.attempts} 题` : "未测"}
          </span>
        </div>
        <MasteryBar score={item.score} measured={item.attempts > 0} className="mt-1.5 max-w-md" height={5} />
      </div>

      <div className="hidden w-24 shrink-0 sm:block">
        <Sparkline points={item.trend} />
      </div>
      <div className="hidden w-20 shrink-0 text-right text-[11px] text-muted md:block">
        {item.last_practiced_at ? formatRelative(item.last_practiced_at) : "—"}
      </div>
    </div>
  );
}

export function WeaknessPage() {
  const { subject } = useActiveSubject();
  return <Weakness key={subject?.id ?? "missing"} subjectId={subject?.id} />;
}

function Weakness({ subjectId }: { subjectId?: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const diagnostics = useDiagnostics(subjectId);
  const createTraining = useCreateTraining();
  const [searchParams, setSearchParams] = useSearchParams();

  const [selected, setSelected] = useState<string[]>([]);
  const [mode, setMode] = useState<"explain_heavy" | "balanced" | "drill_heavy">("balanced");
  const [itemCount, setItemCount] = useState(3);
  const [adaptive, setAdaptive] = useState(true);
  const [difficulty, setDifficulty] = useState(3);
  const [query, setQuery] = useState("");
  const [levelFilter, setLevelFilter] = useState<LevelFilter>("all");
  const selectionScope = useRef<string | undefined>(undefined);

  const data = diagnostics.data;
  const allRows = data?.mastery ?? [];
  const weakCount = allRows.filter((item) => item.attempts > 0 && item.score < 70).length;
  const unmeasuredCount = allRows.filter((item) => item.attempts === 0).length;
  const solidCount = allRows.filter((item) => item.attempts > 0 && item.score >= 70).length;
  const masteryRows = useMemo(() => {
    const rows = data?.mastery ?? [];
    const keyword = query.trim().toLowerCase();
    return rows.filter((item) => {
      if (levelFilter === "weak" && !(item.attempts > 0 && item.score < 70)) return false;
      if (levelFilter === "unmeasured" && item.attempts > 0) return false;
      if (levelFilter === "solid" && !(item.attempts > 0 && item.score >= 70)) return false;
      if (keyword && !item.kp_name.toLowerCase().includes(keyword)) return false;
      return true;
    });
  }, [data, query, levelFilter]);
  const focus = searchParams.get("focus");

  useEffect(() => {
    if (!data) return;
    const scope = `${subjectId}:${focus ?? ""}`;
    const allowed = new Set(data.mastery.map((item) => item.kp_id));
    if (selectionScope.current !== scope) {
      setSelected(focus && allowed.has(focus) ? [focus] : []);
      if (focus) {
        // Match the post-cleanup URL scope so deleting ?focus does not wipe selection.
        selectionScope.current = `${subjectId}:`;
        const next = new URLSearchParams(searchParams);
        next.delete("focus");
        setSearchParams(next, { replace: true });
      } else {
        selectionScope.current = scope;
      }
    } else {
      setSelected((current) => current.filter((id) => allowed.has(id)));
    }
  }, [data, focus, subjectId, searchParams, setSearchParams]);

  const toggle = (kpId: string) => {
    if (!selected.includes(kpId) && selected.length >= 4) {
      toast.push("最多选择 4 个知识点，请先取消已有选择。", "info");
      return;
    }
    setSelected((current) =>
      current.includes(kpId) ? current.filter((item) => item !== kpId) : [...current, kpId],
    );
  };

  const startTraining = async () => {
    if (!subjectId || !data) return;
    try {
      const session = await createTraining.mutateAsync({
        subject_id: subjectId,
        kp_ids: selected.filter((id) => data.mastery.some((item) => item.kp_id === id)),
        mode,
        item_count: itemCount,
        difficulty,
        adaptive,
      });
      navigate(`/training/${session.id}`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  if (diagnostics.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-9 w-1/4" />
        <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
          <Skeleton className="h-64" />
          <Skeleton className="h-64" />
        </div>
        <Skeleton className="h-80" />
      </div>
    );
  }

  if (diagnostics.isError && !data) {
    return (
      <div className="space-y-4">
        <PageHeader eyebrow="薄弱点诊断" icon={<Target size={12} />} title="掌握度画像" />
        <ErrorNote message={(diagnostics.error as Error).message} onRetry={() => void diagnostics.refetch()} />
      </div>
    );
  }

  if (!data) {
    return (
      <Card className="p-8">
        <EmptyState
          title="还没有诊断数据"
          description="先导入资料并完成一份自测卷，系统才能计算每个知识点的掌握度。"
          action={<Button onClick={() => navigate("/exams/new")}>生成自测卷</Button>}
        />
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="薄弱点诊断"
        icon={<Target size={12} />}
        title={`${data.subject_name} · 掌握度画像`}
        description="掌握度来自每次作答的指数移动平均；勾选知识点即可生成针对性的「讲解 + 变式题」训练。"
      />

      {diagnostics.isError ? (
        <ErrorNote message={(diagnostics.error as Error).message} onRetry={() => void diagnostics.refetch()} />
      ) : null}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[300px_minmax(0,1fr)]">
        <Card className="p-5">
          <div className="flex flex-col items-center">
            <ScoreRing
              score={data.overall_mastery}
              max={100}
              size={150}
              label="掌握度"
              tone={data.overall_mastery >= 80 ? "jade" : data.overall_mastery >= 60 ? "gold" : data.measured_kp_count > 0 ? "danger" : "ink"}
            />
            <div className="mt-4 w-full">
              <CoverageMeter measured={data.measured_kp_count} total={data.total_kp_count} />
            </div>
            <p className="mt-3 text-center text-[12.5px] leading-relaxed text-ink-soft">
              {data.headline}
            </p>
          </div>
        </Card>

        <Card className="p-5">
          <SectionTitle title="优先处理" description="按掌握度与知识点权重排序的薄弱项。" />
          {data.weakest.length === 0 ? (
            <p className="py-6 text-center text-[12.5px] text-muted">
              暂无薄弱点，继续做几份试卷以建立更完整的画像。
            </p>
          ) : (
            <ul className="divide-y divide-line/70">
              {data.weakest.map((item) => {
                const isPicked = selected.includes(item.kp_id);
                return (
                  <li key={item.kp_id} className="flex items-center gap-3 py-2.5">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-3">
                        <span className="truncate text-[13px] font-medium text-ink">{item.kp_name}</span>
                        <span className="num text-[11.5px] text-muted">{Math.round(item.score)}</span>
                      </div>
                      <MasteryBar score={item.score} measured={item.attempts > 0} showValue={false} height={5} className="mt-1" />
                    </div>
                    <Button
                      size="sm"
                      variant={isPicked ? "secondary" : "ghost"}
                      aria-pressed={isPicked}
                      onClick={() => toggle(item.kp_id)}
                    >
                      {isPicked ? "已选" : "选中"}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Card className="overflow-hidden">
          <div className="space-y-3 border-b border-line px-4 py-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <SectionTitle title={`全部知识点 · ${masteryRows.length}`} description="按掌握度升序排列。" />
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search
                    size={13}
                    className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted"
                  />
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="搜索知识点"
                    aria-label="搜索知识点"
                    className="h-8 w-44 pl-7 pr-7 text-[12.5px]"
                  />
                  {query ? (
                    <button
                      type="button"
                      aria-label="清空搜索"
                      onClick={() => setQuery("")}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
                    >
                      <X size={12} />
                    </button>
                  ) : null}
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    const weakIds = (data?.mastery ?? [])
                      .filter((item) => item.attempts > 0 && item.score < 70)
                      .map((item) => item.kp_id)
                      .slice(0, 4);
                    if (weakIds.length === 0) {
                      toast.push("当前暂无得分低于 70 的已测薄弱知识点。", "info");
                      return;
                    }
                    setSelected(weakIds);
                  }}
                >
                  选中薄弱项
                </Button>
                {selected.length > 0 ? (
                  <Button size="sm" variant="ghost" onClick={() => setSelected([])}>
                    清空
                  </Button>
                ) : null}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="按掌握状态筛选">
              {[
                { key: "all" as const, label: `全部 (${allRows.length})` },
                { key: "weak" as const, label: `薄弱 (${weakCount})` },
                { key: "unmeasured" as const, label: `未测 (${unmeasuredCount})` },
                { key: "solid" as const, label: `较好/稳固 (${solidCount})` },
              ].map((item) => (
                <button
                  key={item.key}
                  type="button"
                  aria-pressed={levelFilter === item.key}
                  onClick={() => setLevelFilter(item.key)}
                  className={cn(
                    "rounded-pill border px-2.5 py-0.5 text-[11.5px] font-medium transition-colors",
                    levelFilter === item.key
                      ? "border-ink bg-ink text-paper-soft"
                      : "border-line bg-paper-soft text-ink-soft hover:border-line-strong hover:text-ink",
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>

          {masteryRows.length === 0 ? (
            <div className="px-4 py-10 text-center">
              <p className="text-[12.5px] text-muted">
                {query || levelFilter !== "all" ? "没有匹配的知识点" : "还没有知识点。"}
              </p>
              {query || levelFilter !== "all" ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="mt-2"
                  onClick={() => {
                    setQuery("");
                    setLevelFilter("all");
                  }}
                >
                  重置筛选
                </Button>
              ) : null}
            </div>
          ) : (
            <div className="divide-y divide-line/70">
              {masteryRows.map((item) => (
                <KpRow
                  key={item.kp_id}
                  item={item}
                  selected={selected.includes(item.kp_id)}
                  onToggle={() => toggle(item.kp_id)}
                />
              ))}
            </div>
          )}
        </Card>

        <Card className="h-fit p-4 lg:sticky lg:top-[84px]">
          <h3 className="flex items-center gap-1.5 font-serif-cn text-[14.5px] text-ink">
            <Dumbbell size={14} /> 生成专项训练
          </h3>
          <p className="mt-1 text-[12px] leading-relaxed text-muted">
            已选 {selected.length} 个知识点。不选则自动取掌握度最低的 3 个。
          </p>
          <p className="mt-1 text-[11px] text-muted">最多可选 4 个知识点，所选知识点均作为训练目标。</p>

          <div className="mt-3 space-y-3">
            <div>
              <p className="mb-1.5 text-[11.5px] text-muted">训练强度</p>
              <Segmented
                label="训练强度"
                size="sm"
                value={mode}
                onChange={setMode}
                options={[
                  { value: "explain_heavy", label: "重讲解" },
                  { value: "balanced", label: "讲练结合" },
                  { value: "drill_heavy", label: "重刷题" },
                ]}
                className="w-full"
              />
            </div>
            <div>
              <label className="mb-2 flex cursor-pointer items-center gap-2 text-[12px] text-ink-soft">
                <input type="checkbox" className="h-4 w-4 accent-accent" checked={adaptive}
                  onChange={(event) => setAdaptive(event.target.checked)} />
                自动调整难度
              </label>
              <label className="flex items-center justify-between gap-2 text-[12px] text-muted">
                {adaptive ? "默认难度" : "固定难度"}
                <select aria-label="训练难度" className="rounded-lg border border-line bg-paper-soft px-2 py-1.5 text-ink"
                  value={difficulty} onChange={(event) => setDifficulty(Number(event.target.value))}>
                  {["概念识别", "直接应用", "标准问题", "多步推理", "综合迁移"].map((name, index) => (
                    <option key={name} value={index + 1}>{index + 1} 级 · {name}</option>
                  ))}
                </select>
              </label>
              {adaptive && <p className="mt-2 text-[11.5px] leading-relaxed text-muted">
                同一知识点连续两道同级新题满分升一级，连续失分降一级。样本不足时使用默认难度。
              </p>}
            </div>
            <div>
              <p className="mb-1.5 text-[11.5px] text-muted">练习项数（含讲解）</p>
              <div className="flex gap-1.5" role="group" aria-label="练习项数">
                {[2, 3, 4, 5].map((count) => (
                  <button
                    key={count}
                    type="button"
                    aria-pressed={itemCount === count}
                    aria-label={`${count} 项`}
                    onClick={() => setItemCount(count)}
                    className={cn(
                      "num h-8 flex-1 rounded-lg border text-[12.5px] font-medium transition-colors",
                      itemCount === count
                        ? "border-ink bg-ink text-paper-soft"
                        : "border-line bg-paper-soft text-ink-soft hover:border-line-strong",
                    )}
                  >
                    {count}
                  </button>
                ))}
              </div>
            </div>
            <Button
              variant="primary"
              className="w-full"
              icon={<TrendingUp size={14} />}
              loading={createTraining.isPending}
              disabled={data.total_kp_count === 0}
              onClick={() => void startTraining()}
            >
              开始训练
            </Button>
            <p className="text-[11px] leading-relaxed text-muted">
              训练中每道题即时判分，结果会回写到掌握度。
            </p>
          </div>
        </Card>
      </div>
    </div>
  );
}
