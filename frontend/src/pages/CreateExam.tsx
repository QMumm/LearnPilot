import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  FileText,
  Minus,
  Plus,
  SlidersHorizontal,
  Sparkles,
  Target,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { useCreateExam, useMaterials, useSubjectKnowledgePoints } from "../api/queries";
import type { QuestionSpec, QuestionType } from "../api/types";
import { PageHeader } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Field,
  Input,
  Segmented,
  Skeleton,
  Textarea,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import {
  QUESTION_TYPE_HINTS,
  QUESTION_TYPE_LABELS,
  cn,
  formatNumber,
} from "../lib/utils";

interface TypeRow {
  enabled: boolean;
  count: number;
  points: number;
}

type ExamPreset = "custom" | "gaokao_math_new";

const DEFAULT_ROWS: Record<QuestionType, TypeRow> = {
  single: { enabled: true, count: 4, points: 5 },
  multiple: { enabled: true, count: 2, points: 6 },
  truefalse: { enabled: true, count: 2, points: 3 },
  fill: { enabled: true, count: 2, points: 4 },
  short: { enabled: true, count: 1, points: 8 },
  calc: { enabled: false, count: 1, points: 10 },
};

const TYPE_ORDER: QuestionType[] = ["single", "multiple", "truefalse", "fill", "short", "calc"];

const GAOKAO_MATH_ROWS: Record<QuestionType, TypeRow> = {
  single: { enabled: true, count: 8, points: 5 },
  multiple: { enabled: true, count: 3, points: 6 },
  truefalse: { enabled: false, count: 0, points: 3 },
  fill: { enabled: true, count: 3, points: 5 },
  short: { enabled: false, count: 0, points: 8 },
  calc: { enabled: true, count: 6, points: 12.833333 },
};

function Stepper({
  value,
  min,
  max,
  onChange,
  label,
}: {
  value: number;
  min: number;
  max: number;
  onChange: (value: number) => void;
  label: string;
}) {
  return (
    <div className="inline-flex items-center rounded-md border border-line-strong bg-paper-soft">
      <button
        type="button"
        aria-label={`减少${label}`}
        disabled={value <= min}
        onClick={() => onChange(Math.max(min, value - 1))}
        className="flex h-8 w-8 items-center justify-center text-muted transition-colors hover:text-ink disabled:opacity-40"
      >
        <Minus size={13} />
      </button>
      <span className="num w-8 text-center text-[13px] text-ink">{value}</span>
      <button
        type="button"
        aria-label={`增加${label}`}
        disabled={value >= max}
        onClick={() => onChange(Math.min(max, value + 1))}
        className="flex h-8 w-8 items-center justify-center text-muted transition-colors hover:text-ink disabled:opacity-40"
      >
        <Plus size={13} />
      </button>
    </div>
  );
}

export function CreateExamPage() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams] = useSearchParams();
  const { subject, isLoading: subjectsLoading, error: subjectsError, refetch: refetchSubjects } = useActiveSubject();
  const materials = useMaterials(subject?.id, Boolean(subject?.id));
  const knowledgePoints = useSubjectKnowledgePoints(subject?.id);
  const create = useCreateExam();

  const [step, setStep] = useState(0);
  const [selectedMaterials, setSelectedMaterials] = useState<string[]>([]);
  const [selectedKps, setSelectedKps] = useState<string[]>([]);
  const [rows, setRows] = useState<Record<QuestionType, TypeRow>>(DEFAULT_ROWS);
  const [pointsDrafts, setPointsDrafts] = useState<Partial<Record<QuestionType, string>>>({});
  const [examPreset, setExamPreset] = useState<ExamPreset>("custom");
  const [difficulty, setDifficulty] = useState<"easy" | "balanced" | "hard">("balanced");
  const [timeLimit, setTimeLimit] = useState(30);
  const [timeLimitDraft, setTimeLimitDraft] = useState("30");
  const [title, setTitle] = useState("");
  const [instructions, setInstructions] = useState("");
  const selectionScope = useRef<string | undefined>(undefined);
  const presetFilledTitle = useRef(false);

  const readyMaterials = useMemo(
    () => (materials.data ?? []).filter((item) => item.status === "ready" && item.subject_id === subject?.id),
    [materials.data, subject?.id],
  );

  useEffect(() => {
    if (!subject || materials.isPending) return;
    const preset = searchParams.get("material");
    const scope = `${subject.id}:${preset ?? ""}`;
    const allowed = new Set(readyMaterials.map((item) => item.id));
    if (selectionScope.current !== scope) {
      // Wait for an in-flight refetch if the preset material was just marked ready.
      if (materials.isFetching && preset && !allowed.has(preset)) return;
      selectionScope.current = scope;
      setSelectedMaterials(preset && allowed.has(preset) ? [preset] : [...allowed]);
      setSelectedKps([]);
    } else {
      setSelectedMaterials((current) => current.filter((id) => allowed.has(id)));
    }
  }, [subject, materials.isPending, materials.isFetching, readyMaterials, searchParams]);

  const specs: QuestionSpec[] = TYPE_ORDER.filter((type) => rows[type].enabled && rows[type].count > 0).map(
    (type) => ({ type, count: rows[type].count, points: rows[type].points }),
  );
  const totalQuestions = specs.reduce((sum, spec) => sum + spec.count, 0);
  const totalPoints = specs.reduce((sum, spec) => sum + spec.count * spec.points, 0);

  const updateRow = (type: QuestionType, patch: Partial<TypeRow>) => {
    setExamPreset("custom");
    setRows((current) => ({ ...current, [type]: { ...current[type], ...patch } }));
  };

  const toggleMaterial = (id: string) =>
    setSelectedMaterials((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );

  const toggleKp = (id: string) =>
    setSelectedKps((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );

  const canGenerate = specs.length > 0 && totalQuestions <= 30 && Boolean(subject)
    && !materials.isPending && !knowledgePoints.isPending && readyMaterials.length > 0
    && selectedMaterials.every((id) => readyMaterials.some((item) => item.id === id))
    && selectedKps.every((id) => knowledgePoints.data?.some((item) => item.id === id));

  const submit = async () => {
    if (!subject || !canGenerate) return;
    try {
      const exam = await create.mutateAsync({
        subject_id: subject.id,
        title: title.trim() || null,
        material_ids: selectedMaterials,
        kp_ids: selectedKps,
        specs,
        exam_preset: examPreset,
        difficulty,
        time_limit_min: timeLimit,
        instructions: instructions.trim(),
      });
      toast.push("已开始生成试卷", "success");
      navigate(`/exams/${exam.id}`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const steps = ["选择范围", "配置题型", "确认生成"];

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-[12px] text-muted">
        <button type="button" onClick={() => navigate("/exams")} className="inline-flex items-center gap-1 hover:text-ink">
          <ArrowLeft size={13} /> 试卷
        </button>
        <span>/</span>
        <span className="text-ink-soft">生成自测卷</span>
      </div>

      <PageHeader
        eyebrow="AI 命题"
        icon={<Sparkles size={12} />}
        title="生成一份自测卷"
        description="从资料里检索与考点相关的原文，由 AI 依据原文命题，并自动给出答案、解析与评分要点。"
      />

      <nav aria-label="出卷步骤" className="flex w-full items-center gap-1 sm:w-fit sm:gap-2">
        {steps.map((label, index) => (
          <div key={label} className="flex min-w-0 flex-1 items-center gap-1 sm:flex-none sm:gap-2">
            <button
              type="button"
              disabled={index > step}
              onClick={() => index < step && setStep(index)}
              aria-current={index === step ? "step" : undefined}
              className={cn(
                "flex min-w-0 flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-pill border px-1 py-1.5 text-[11.5px] transition-colors sm:flex-none sm:justify-start sm:gap-2 sm:px-3 sm:py-1 sm:text-[12.5px]",
                index === step
                  ? "border-ink bg-ink text-paper-soft"
                  : index < step
                    ? "border-line bg-paper-soft text-ink-soft hover:border-line-strong"
                    : "cursor-not-allowed border-line/70 text-muted",
              )}
            >
              <span className="num text-[11px]">{index + 1}</span>
              {label}
            </button>
            {index < steps.length - 1 ? <span className="h-px w-1 shrink-0 bg-line sm:w-6" aria-hidden="true" /> : null}
          </div>
        ))}
      </nav>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Card className="p-5">
          {step === 0 ? (
            <div className="space-y-5 fade-in">
              <div>
                <h3 className="font-serif-cn text-[15px] text-ink">资料范围</h3>
                <p className="mt-1 text-[12.5px] text-muted">
                  不勾选表示使用该学习空间的全部就绪资料。
                </p>
              </div>

              {subjectsError ? (
                <ErrorNote message={subjectsError.message} onRetry={refetchSubjects} />
              ) : materials.isError ? (
                <ErrorNote message={(materials.error as Error).message} onRetry={() => void materials.refetch()} />
              ) : subjectsLoading || materials.isLoading ? (
                <div className="space-y-2">
                  {Array.from({ length: 3 }).map((_, index) => (
                    <Skeleton key={index} className="h-12" />
                  ))}
                </div>
              ) : readyMaterials.length === 0 ? (
                <EmptyState
                  icon={<BookOpen size={18} />}
                  title="没有已就绪的资料"
                  description="先导入资料并等待解析完成，才能据此出卷。"
                  action={<Button onClick={() => navigate("/materials?import=1")}>去导入资料</Button>}
                />
              ) : (
                <ul className="space-y-2">
                  {readyMaterials.map((material) => {
                    const active = selectedMaterials.includes(material.id);
                    return (
                      <li key={material.id}>
                        <button
                          type="button"
                          aria-pressed={active}
                          onClick={() => toggleMaterial(material.id)}
                          className={cn(
                            "flex w-full items-center gap-3 rounded-md border px-3.5 py-2.5 text-left transition-colors",
                            active
                              ? "border-ink/60 bg-ink/[0.03]"
                              : "border-line bg-paper-soft hover:border-line-strong",
                          )}
                        >
                          <span
                            className={cn(
                              "flex h-4 w-4 items-center justify-center rounded-[3px] border",
                              active ? "border-ink bg-ink text-paper-soft" : "border-line-strong",
                            )}
                          >
                            {active ? <Check size={11} strokeWidth={3} /> : null}
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[13px] text-ink">{material.title}</span>
                            <span className="mt-0.5 block text-[11px] text-muted">
                              {material.chunk_count} 段 · {material.kp_count} 个知识点
                            </span>
                          </span>
                          <Badge tone="neutral">{material.source_type.toUpperCase()}</Badge>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}

              <div>
                <div className="flex items-center justify-between">
                  <h3 className="flex items-center gap-1.5 font-serif-cn text-[15px] text-ink">
                    <Target size={14} /> 限定知识点
                    <span className="text-[11.5px] font-normal text-muted">可选</span>
                  </h3>
                  {selectedKps.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => setSelectedKps([])}
                      className="text-[11.5px] text-muted hover:text-ink"
                    >
                      清空（{selectedKps.length}）
                    </button>
                  ) : null}
                </div>
                <p className="mt-1 text-[12.5px] text-muted">
                  不选则覆盖资料中的全部知识点；选择后命题会聚焦这些知识点。
                </p>
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {knowledgePoints.isError ? (
                    <ErrorNote
                      message={(knowledgePoints.error as Error).message}
                      onRetry={() => void knowledgePoints.refetch()}
                    />
                  ) : (knowledgePoints.data ?? []).length === 0 ? (
                    <span className="text-[12px] text-muted">暂无知识点</span>
                  ) : (
                    (knowledgePoints.data ?? []).map((kp) => {
                      const active = selectedKps.includes(kp.id);
                      return (
                        <button
                          key={kp.id}
                          type="button"
                          aria-pressed={active}
                          onClick={() => toggleKp(kp.id)}
                          className={cn(
                            "rounded-pill border px-2.5 py-1 text-[12px] transition-colors",
                            active
                              ? "border-accent/40 bg-accent-soft text-accent"
                              : "border-line bg-paper-soft text-ink-soft hover:border-line-strong",
                          )}
                        >
                          {kp.name}
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            </div>
          ) : null}

          {step === 1 ? (
            <div className="space-y-5 fade-in">
              <div>
                <h3 className="font-serif-cn text-[15px] text-ink">题型与分值</h3>
                <p className="mt-1 text-[12.5px] text-muted">
                  单份试卷最多 30 题。AI 会按题型分别命题，并校验选项与答案的一致性。
                </p>
              </div>

              <Field as="div" label="考试结构" hint="按学科与地区调整">
                <Segmented
                  label="考试结构"
                  value={examPreset}
                  onChange={(value) => {
                    setExamPreset(value);
                    setPointsDrafts({});
                    if (value === "gaokao_math_new") {
                      setRows(GAOKAO_MATH_ROWS);
                      if (!title.trim()) {
                        setTitle("高考数学模拟卷");
                        presetFilledTitle.current = true;
                      }
                      setTimeLimit(120);
                      setTimeLimitDraft("120");
                    } else {
                      setRows(DEFAULT_ROWS);
                      if (presetFilledTitle.current && title === "高考数学模拟卷") {
                        setTitle("");
                        presetFilledTitle.current = false;
                      }
                      if (timeLimit === 120) {
                        setTimeLimit(30);
                        setTimeLimitDraft("30");
                      }
                    }
                  }}
                  options={[
                    { value: "custom", label: "自定义" },
                    {
                      value: "gaokao_math_new",
                      label: "高考数学（新高考）",
                      hint: "8单选 + 3多选 + 3填空 + 6解答",
                    },
                  ]}
                />
                {examPreset === "gaokao_math_new" ? (
                  <p className="mt-1.5 text-[11.5px] text-muted">
                    模拟结构共 20 题、150 分：8 道单选共 40 分，3 道多选共 18 分，3 道填空共 15 分，6 道解答均分 77 分（每题约 12.83 分）。多选全对才计分；这是练习模板，不代表官方命题或评分标准。
                  </p>
                ) : null}
              </Field>

              <div className="divide-y divide-line/70 rounded-md border border-line">
                {TYPE_ORDER.map((type) => {
                  const row = rows[type];
                  const draft = pointsDrafts[type];
                  const displayPoints =
                    draft !== undefined
                      ? draft
                      : Number.isInteger(row.points)
                        ? String(row.points)
                        : formatNumber(row.points, 2);
                  return (
                    <div key={type} className="flex flex-wrap items-center gap-3 px-3.5 py-3">
                      <button
                        type="button"
                        onClick={() => updateRow(type, { enabled: !row.enabled })}
                        aria-pressed={row.enabled}
                        aria-label={`启用${QUESTION_TYPE_LABELS[type]}`}
                        className="flex h-7 w-7 -ml-1.5 items-center justify-center rounded-md transition-colors hover:bg-paper-deep/70"
                      >
                        <span
                          className={cn(
                            "flex h-4 w-4 items-center justify-center rounded-[3px] border transition-colors",
                            row.enabled ? "border-ink bg-ink text-paper-soft" : "border-line-strong",
                          )}
                        >
                          {row.enabled ? <Check size={11} strokeWidth={3} /> : null}
                        </span>
                      </button>
                      <div className="w-28">
                        <p className={cn("text-[13px]", row.enabled ? "text-ink" : "text-muted")}>
                          {QUESTION_TYPE_LABELS[type]}
                        </p>
                        <p className="text-[11px] text-muted">{QUESTION_TYPE_HINTS[type]}</p>
                      </div>
                      <div className="ml-auto flex items-center gap-4">
                        <div className="flex items-center gap-1.5 text-[11.5px] text-muted">
                          <span>题数</span>
                          <Stepper
                            label={QUESTION_TYPE_LABELS[type]}
                            value={row.count}
                            min={0}
                            max={12}
                            onChange={(count) => updateRow(type, { count, enabled: count > 0 })}
                          />
                        </div>
                        <label className="flex items-center gap-1.5 text-[11.5px] text-muted">
                          每题
                          <input
                            type="number"
                            step="any"
                            min={1}
                            max={50}
                            aria-label={`${QUESTION_TYPE_LABELS[type]}每题分值`}
                            value={displayPoints}
                            onChange={(event) => {
                              const raw = event.target.value;
                              setPointsDrafts((current) => ({ ...current, [type]: raw }));
                              const parsed = Number(raw);
                              if (raw.trim() !== "" && Number.isFinite(parsed)) {
                                updateRow(type, { points: Math.min(50, Math.max(1, parsed)) });
                              }
                            }}
                            onBlur={() => {
                              const raw = pointsDrafts[type];
                              if (raw !== undefined) {
                                const parsed = Number(raw);
                                if (raw.trim() === "" || !Number.isFinite(parsed)) {
                                  updateRow(type, { points: Math.min(50, Math.max(1, row.points)) });
                                }
                                setPointsDrafts((current) => {
                                  const next = { ...current };
                                  delete next[type];
                                  return next;
                                });
                              }
                            }}
                            className="num h-8 w-20 rounded-md border border-line-strong bg-paper-soft px-2 text-center text-[13px] text-ink focus:border-accent/60 focus:outline-none focus:ring-2 focus:ring-accent/25"
                          />
                          分
                        </label>
                      </div>
                    </div>
                  );
                })}
              </div>

              {totalQuestions > 30 ? (
                <p role="alert" className="text-[12.5px] font-medium text-danger">
                  单份试卷最多 30 题（当前 {totalQuestions} 题），请减少题数后再继续。
                </p>
              ) : null}

              <div className="grid gap-4 sm:grid-cols-2">
                <Field as="div" label="难度倾向">
                  <Segmented
                    label="难度倾向"
                    value={difficulty}
                    onChange={setDifficulty}
                    options={[
                      { value: "easy", label: "基础" },
                      { value: "balanced", label: "均衡" },
                      { value: "hard", label: "进阶" },
                    ]}
                  />
                </Field>
                <Field label="限时（分钟）" hint="0 表示不限时，最长 600 分钟">
                  <Input
                    type="number"
                    min={0}
                    max={600}
                    value={timeLimitDraft}
                    onChange={(event) => {
                      const raw = event.target.value;
                      setTimeLimitDraft(raw);
                      const parsed = Number(raw);
                      if (raw.trim() !== "" && Number.isFinite(parsed)) {
                        setTimeLimit(Math.min(600, Math.max(0, Math.round(parsed))));
                      }
                    }}
                    onBlur={() => {
                      const parsed = Number(timeLimitDraft);
                      const clamped =
                        timeLimitDraft.trim() === "" || !Number.isFinite(parsed)
                          ? 0
                          : Math.min(600, Math.max(0, Math.round(parsed)));
                      setTimeLimit(clamped);
                      setTimeLimitDraft(String(clamped));
                    }}
                  />
                </Field>
                <Field label="试卷标题" hint="留空自动命名" className="sm:col-span-2">
                  <Input
                    value={title}
                    onChange={(event) => {
                      presetFilledTitle.current = false;
                      setTitle(event.target.value);
                    }}
                    placeholder="例如：计算机网络 · 传输层自测"
                  />
                </Field>
                <Field label="附加要求" hint="可选，会写进命题指令" className="sm:col-span-2">
                  <Textarea
                    rows={3}
                    value={instructions}
                    onChange={(event) => setInstructions(event.target.value)}
                    placeholder="例如：多考察协议对比、避免单纯记忆题、尽量结合具体数值。"
                  />
                </Field>
              </div>
            </div>
          ) : null}

          {step === 2 ? (
            <div className="space-y-5 fade-in">
              <div>
                <h3 className="font-serif-cn text-[15px] text-ink">确认配置</h3>
                <p className="mt-1 text-[12.5px] text-muted">
                  生成过程通常需要 10–60 秒，取决于题量与模型速度。
                </p>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-md border border-line bg-paper-deep/40 px-3.5 py-3">
                  <p className="text-[11.5px] text-muted">题量</p>
                  <p className="num mt-1 font-serif-cn text-[22px] text-ink">{totalQuestions}</p>
                </div>
                <div className="rounded-md border border-line bg-paper-deep/40 px-3.5 py-3">
                  <p className="text-[11.5px] text-muted">总分</p>
                  <p className="num mt-1 font-serif-cn text-[22px] text-ink">{formatNumber(totalPoints)}</p>
                </div>
                <div className="rounded-md border border-line bg-paper-deep/40 px-3.5 py-3">
                  <p className="text-[11.5px] text-muted">限时</p>
                  <p className="num mt-1 font-serif-cn text-[22px] text-ink">
                    {timeLimit > 0 ? `${timeLimit} 分` : "不限"}
                  </p>
                </div>
              </div>

              <div className="space-y-2 rounded-md border border-line bg-paper-soft px-4 py-3 text-[12.5px]">
                <div className="flex justify-between gap-4">
                  <span className="text-muted">资料范围</span>
                  <span className="text-right text-ink">
                    {selectedMaterials.length === 0
                      ? "全部就绪资料"
                      : `${selectedMaterials.length} 份资料`}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-muted">知识点</span>
                  <span className="text-right text-ink">
                    {selectedKps.length === 0 ? "全部知识点" : `${selectedKps.length} 个限定知识点`}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-muted">题型构成</span>
                  <span className="text-right text-ink">
                    {specs
                      .map((spec) => `${QUESTION_TYPE_LABELS[spec.type]} ${spec.count}`)
                      .join(" · ") || "—"}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-muted">难度</span>
                  <span className="text-right text-ink">
                    {difficulty === "easy" ? "基础" : difficulty === "balanced" ? "均衡" : "进阶"}
                  </span>
                </div>
                {instructions.trim() ? (
                  <div className="flex justify-between gap-4">
                    <span className="text-muted">附加要求</span>
                    <span className="max-w-[60%] text-right text-ink">{instructions.trim()}</span>
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}

          <div className="mt-6 flex items-center justify-between gap-3 border-t border-line pt-4">
            <Button
              variant="ghost"
              icon={<ArrowLeft size={14} />}
              onClick={() => (step === 0 ? navigate("/exams") : setStep(step - 1))}
            >
              {step === 0 ? "取消" : "上一步"}
            </Button>
            {step < 2 ? (
              <Button
                variant="primary"
                icon={<ArrowRight size={14} />}
                onClick={() => setStep(step + 1)}
                disabled={step === 0 ? readyMaterials.length === 0 : !canGenerate}
              >
                下一步
              </Button>
            ) : (
              <Button
                variant="primary"
                icon={<Sparkles size={15} />}
                loading={create.isPending}
                disabled={!canGenerate}
                onClick={() => void submit()}
              >
                开始生成
              </Button>
            )}
          </div>
        </Card>

        <div className="space-y-4">
          <Card className="p-4">
            <h3 className="flex items-center gap-1.5 font-serif-cn text-[14px] text-ink">
              <SlidersHorizontal size={13} /> 当前配置
            </h3>
            <dl className="mt-3 space-y-2 text-[12.5px]">
              <div className="flex justify-between">
                <dt className="text-muted">题量</dt>
                <dd className="num text-ink">{totalQuestions}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-muted">总分</dt>
                <dd className="num text-ink">{formatNumber(totalPoints)}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-muted">资料</dt>
                <dd className="text-ink">
                  {selectedMaterials.length === 0 ? "全部" : selectedMaterials.length}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-muted">知识点</dt>
                <dd className="text-ink">
                  {selectedKps.length === 0 ? "全部" : selectedKps.length}
                </dd>
              </div>
            </dl>
            <div className="mt-3 space-y-1.5 border-t border-line pt-3">
              {specs.length === 0 ? (
                <p className="text-[12px] text-gold">请至少开启一种题型。</p>
              ) : totalQuestions > 30 ? (
                <p className="text-[12px] text-danger">当前共 {totalQuestions} 题，已超过 30 题上限。</p>
              ) : (
                specs.map((spec) => (
                  <div key={spec.type} className="flex items-center justify-between text-[12px]">
                    <span className="flex items-center gap-1.5 text-ink-soft">
                      <FileText size={11} />
                      {QUESTION_TYPE_LABELS[spec.type]}
                    </span>
                    <span className="num text-muted">
                      {spec.count} × {formatNumber(spec.points, 2)}
                    </span>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card className="bg-paper-deep/40 p-4">
            <p className="text-[12px] leading-relaxed text-ink-soft">
              <span className="font-medium text-ink">提示：</span>
              题目只依据资料原文命制，不会引入资料之外的内容。生成后可以先试做一遍，再回到薄弱点页面做专项训练。
            </p>
          </Card>
        </div>
      </div>
    </div>
  );
}
