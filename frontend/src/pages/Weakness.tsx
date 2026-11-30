import { Check, Dumbbell, Search, Target, TrendingUp } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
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
  Input,
  Segmented,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn, formatRelative, masteryTone } from "../lib/utils";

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
      className={cn(
        "group flex items-center gap-3 px-4 py-3 transition-colors",
        selected ? "bg-accent-soft/40" : "hover:bg-paper-deep/35",
      )}
    >
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={selected}
        aria-label={`选择 ${item.kp_name}`}
        className={cn(
          "flex h-4 w-4 shrink-0 items-center justify-center rounded-[3px] border transition-colors",
          selected ? "border-accent bg-accent text-white" : "border-line-strong bg-paper-soft",
        )}
      >
        {selected ? <Check size={11} strokeWidth={3} /> : null}
      </button>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="truncate text-[13.5px] text-ink">{item.kp_name}</span>
          <Badge tone={item.level === "未测" ? "neutral" : masteryTone(item.score)}>{item.level}</Badge>
          <span className="num text-[11px] text-muted">
            {item.attempts > 0 ? `${item.correct}/${item.attempts} 题` : "未测"}
          </span>
        </div>
        <MasteryBar score={item.score} className="mt-1.5 max-w-md" height={5} />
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
  const navigate = useNavigate();
  const toast = useToast();
  const { subject } = useActiveSubject();
  const diagnostics = useDiagnostics(subject?.id);
  const createTraining = useCreateTraining();
  const [searchParams] = useSearchParams();

  const [selected, setSelected] = useState<string[]>([]);
  const [mode, setMode] = useState<"explain_heavy" | "balanced" | "drill_heavy">("balanced");
  const [itemCount, setItemCount] = useState(3);
  const [query, setQuery] = useState("");

  const data = diagnostics.data;
  const masteryRows = useMemo(() => {
    const rows = data?.mastery ?? [];
    const keyword = query.trim();
    if (!keyword) return rows;
    return rows.filter((item) => item.kp_name.includes(keyword));
  }, [data, query]);
  const focus = searchParams.get("focus");

  useEffect(() => {
    if (focus) setSelected([focus]);
  }, [focus]);

  const toggle = (kpId: string) =>
    setSelected((current) =>
      current.includes(kpId) ? current.filter((item) => item !== kpId) : [...current].concat(kpId).slice(-4),
    );

  const startTraining = async () => {
    if (!subject) return;
    try {
      const session = await createTraining.mutateAsync({
        subject_id: subject.id,
        kp_ids: selected,
        mode,
        item_count: itemCount,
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

      <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
        <Card className="p-5">
          <div className="flex flex-col items-center">
            <ScoreRing
              score={data.overall_mastery}
              max={100}
              size={150}
              label="掌握度"
              tone={data.overall_mastery >= 80 ? "jade" : data.overall_mastery >= 60 ? "gold" : "danger"}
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
              {data.weakest.map((item) => (
                <li key={item.kp_id} className="flex items-center gap-3 py-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="truncate text-[13px] text-ink">{item.kp_name}</span>
                      <span className="num text-[11.5px] text-muted">{Math.round(item.score)}</span>
                    </div>
                    <MasteryBar score={item.score} showValue={false} height={4} className="mt-1" />
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => setSelected([item.kp_id])}>
                    选中
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Card className="overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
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
                  className="h-8 w-40 pl-7 text-[12.5px]"
                />
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  setSelected(
                    (data?.mastery ?? [])
                      .filter((item) => item.score < 70)
                      .map((item) => item.kp_id)
                      .slice(0, 4),
                  )
                }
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
          {masteryRows.length === 0 ? (
            <p className="px-4 py-10 text-center text-[12.5px] text-muted">
              {query ? "没有匹配的知识点" : "还没有知识点。"}
            </p>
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
          <h3 className="flex items-center gap-1.5 font-serif-cn text-[14px] text-ink">
            <Dumbbell size={14} /> 生成专项训练
          </h3>
          <p className="mt-1 text-[12px] leading-relaxed text-muted">
            已选 {selected.length} 个知识点。不选则自动取掌握度最低的 3 个。
          </p>

          <div className="mt-3 space-y-3">
            <div>
              <p className="mb-1.5 text-[11.5px] text-muted">训练强度</p>
              <Segmented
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
              <p className="mb-1.5 text-[11.5px] text-muted">练习项数（含讲解）</p>
              <div className="flex gap-1.5">
                {[2, 3, 4, 5].map((count) => (
                  <button
                    key={count}
                    type="button"
                    onClick={() => setItemCount(count)}
                    className={cn(
                      "num h-8 flex-1 rounded-md border text-[12.5px] transition-colors",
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
