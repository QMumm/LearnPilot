import {
  ArrowLeft,
  ArrowUpRight,
  Brain,
  ChevronDown,
  ChevronUp,
  Pencil,
  RefreshCw,
  ScrollText,
  Search,
  Sparkles,
  Trash,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { useDeleteMaterial, useMaterial, useReparseMaterial, useUpdateMaterial } from "../api/queries";
import { MasteryBar } from "../components/charts";
import { ExtractionSummary } from "../components/extraction-summary";
import { PageHeader, SectionTitle } from "../components/layout";
import { MathText } from "../components/math-text";
import { OcrPanel } from "../components/ocr-panel";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Field,
  Input,
  Modal,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn, formatFileSize, formatPercent, formatRelative, truncate } from "../lib/utils";

export function MaterialDetailPage() {
  const { id } = useParams<{ id: string }>();
  return <MaterialDetail key={id ?? "missing"} id={id} />;
}

function MaterialDetail({ id }: { id?: string }) {
  const navigate = useNavigate();
  const toast = useToast();
  const { subject, setSubjectId } = useActiveSubject();
  const material = useMaterial(id);
  const reparse = useReparseMaterial();
  const update = useUpdateMaterial();
  const remove = useDeleteMaterial();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [expandAll, setExpandAll] = useState(false);
  const [selectedKpId, setSelectedKpId] = useState<string | null>(null);
  const [chunkQuery, setChunkQuery] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameTitle, setRenameTitle] = useState("");

  const data = material.data;
  const { hash } = useLocation();
  const targetId = hash.startsWith("#chunk-") ? hash.slice(7) : "";
  const target = data?.chunks.find((chunk) => chunk.id === targetId);
  useEffect(() => {
    if (!target) return;
    const element = document.getElementById(`chunk-${target.id}`);
    element?.focus({ preventScroll: true });
    element?.scrollIntoView({ block: "center" });
  }, [target]);
  const activeKp = useMemo(
    () => (data?.knowledge_points ?? []).find((kp) => kp.id === selectedKpId) ?? null,
    [data?.knowledge_points, selectedKpId],
  );

  const visibleChunks = useMemo(() => {
    const chunks = data?.chunks ?? [];
    const keyword = chunkQuery.trim().toLowerCase();
    return chunks.filter((chunk) => {
      if (selectedKpId && !chunk.kp_ids.includes(selectedKpId)) return false;
      if (
        keyword &&
        !chunk.text.toLowerCase().includes(keyword) &&
        !chunk.heading.toLowerCase().includes(keyword)
      ) {
        return false;
      }
      return true;
    });
  }, [data?.chunks, selectedKpId, chunkQuery]);

  if (material.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-4 w-1/2" />
        <div className="grid gap-4 lg:grid-cols-[330px_1fr]">
          <Skeleton className="h-80" />
          <Skeleton className="h-80" />
        </div>
      </div>
    );
  }

  if (material.isError || !data) {
    return (
      <Card className="p-8">
        <EmptyState
          title="资料不存在或已被删除"
          description="请返回资料库查看现有资料。"
          action={<Button onClick={() => navigate("/materials")}>返回资料库</Button>}
        />
      </Card>
    );
  }

  const processing = !["ready", "failed"].includes(data.status);
  const showOcr = data.status === "failed" && data.ocr_status && data.ocr_status !== "confirmed";
  const job = data.job;
  const hasRealProgress = typeof job?.progress === "number" && job.progress > 0;
  const progress = job?.progress ?? 0;

  const openCreateExam = () => {
    if (subject?.id !== data.subject_id) {
      setSubjectId(data.subject_id);
    }
    navigate(`/exams/new?material=${data.id}`);
  };

  const submitRename = async () => {
    if (!renameTitle.trim() || update.isPending) return;
    try {
      await update.mutateAsync({ id: data.id, title: renameTitle.trim() });
      toast.push("资料标题已更新", "success");
      setRenaming(false);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-[12px] text-muted">
        <Link to="/materials" className="inline-flex items-center gap-1 hover:text-ink">
          <ArrowLeft size={13} /> 资料库
        </Link>
        <span>/</span>
        <span className="truncate text-ink-soft">{data.title}</span>
      </div>

      <PageHeader
        eyebrow={data.source_type.toUpperCase()}
        title={data.title}
        description={`${formatFileSize(data.size_bytes)} · ${data.chunk_count} 段文本 · ${formatInt(data.char_count)} 字 · 导入于 ${formatRelative(data.created_at)}`}
        actions={
          <>
            <Button
              variant="ghost"
              icon={<Pencil size={14} />}
              onClick={() => {
                setRenameTitle(data.title);
                setRenaming(true);
              }}
            >
              重命名
            </Button>
            <Button
              variant="secondary"
              icon={<RefreshCw size={14} />}
              loading={reparse.isPending}
              disabled={processing || Boolean(showOcr)}
              onClick={async () => {
                try {
                  await reparse.mutateAsync(data.id);
                  toast.push("已重新入队解析", "success");
                } catch (error) {
                  toast.push((error as Error).message, "error");
                }
              }}
            >
              重新解析
            </Button>
            <Button
              variant="primary"
              icon={<Sparkles size={15} />}
              disabled={data.status !== "ready"}
              onClick={openCreateExam}
            >
              用它出卷
            </Button>
            <Button variant="ghost" icon={<Trash size={14} />} onClick={() => setConfirming(true)}>
              删除
            </Button>
          </>
        }
      />

      {processing ? (
        <Card className="p-5">
          <div className="mb-2 flex items-center justify-between text-[13px]">
            <span className="flex items-center gap-2 font-medium text-ink">
              <RefreshCw size={14} className="animate-spin text-gold" />
              {job?.stage || "处理中"}
            </span>
            {hasRealProgress ? (
              <span className="num text-[12px] text-muted">{progress}%</span>
            ) : null}
          </div>
          <ProgressBar value={progress} indeterminate={!hasRealProgress} tone="gold" label="资料解析进度" />
          <p className="mt-2 text-[12px] text-muted">
            {job?.message || "正在解析文档、切分文本并用 AI 抽取知识点，请稍候…"}
          </p>
        </Card>
      ) : null}

      {showOcr ? <OcrPanel id={data.id} /> : data.status === "failed" ? (
        <ErrorNote
          message={data.error || "解析失败，请检查文件内容后重试。"}
          onRetry={() => void reparse.mutateAsync(data.id).catch((error: Error) => toast.push(error.message, "error"))}
        />
      ) : null}

      {data.status === "ready" && data.extraction_report ? (
        <ExtractionSummary report={data.extraction_report} />
      ) : null}

      {!showOcr && <><div className="grid gap-5 lg:grid-cols-[340px_1fr]">
        <Card className="h-fit p-4">
          <SectionTitle
            title={`知识点 · ${data.knowledge_points.length}`}
            description="点击知识点可筛选对应的原文片段。"
            action={
              selectedKpId ? (
                <button
                  type="button"
                  onClick={() => setSelectedKpId(null)}
                  className="text-[11.5px] font-medium text-accent hover:underline"
                >
                  查看全部
                </button>
              ) : null
            }
          />
          {data.knowledge_points.length === 0 ? (
            <p className="py-8 text-center text-[12.5px] text-muted">
              {processing ? "抽取中…" : "未抽取到知识点，可尝试重新解析。"}
            </p>
          ) : (
            <ul className="max-h-[68vh] space-y-2 overflow-y-auto pr-1">
              {data.knowledge_points.map((kp) => {
                const active = selectedKpId === kp.id;
                return (
                  <li key={kp.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedKpId(active ? null : kp.id)}
                      aria-pressed={active}
                      className={cn(
                        "w-full rounded-lg border px-3 py-2.5 text-left transition-colors",
                        active
                          ? "border-accent/50 bg-accent-soft/45"
                          : "border-line bg-paper-soft hover:border-line-strong hover:bg-paper-deep/35",
                      )}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="text-[13px] font-medium text-ink">{kp.name}</p>
                        <div className="flex shrink-0 items-center gap-1">
                          {kp.chunk_count > 0 ? (
                            <span className="num text-[11px] text-muted">{kp.chunk_count} 段</span>
                          ) : null}
                          <Badge tone={kp.importance >= 0.7 ? "accent" : "neutral"}>
                            权重 {formatPercent(kp.importance, 0)}
                          </Badge>
                        </div>
                      </div>
                      {kp.summary ? (
                        <p className="mt-1 line-clamp-2 break-words text-[12px] leading-relaxed text-muted">
                          <MathText text={kp.summary} />
                        </p>
                      ) : null}
                      {kp.mastery_score !== null && kp.mastery_score !== undefined ? (
                        <MasteryBar score={kp.mastery_score} measured className="mt-2" height={4} />
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <Card className="p-4">
          <SectionTitle
            title={activeKp ? `关联原文 · ${visibleChunks.length} 段` : "解析后的原文"}
            description={
              activeKp
                ? `已筛选「${activeKp.name}」关联的原文片段。`
                : `共 ${data.chunk_count} 段，已按标题与长度切分，用于检索与出题。`
            }
            action={
              <div className="flex items-center gap-2">
                {data.chunks.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setExpandAll((value) => !value)}
                    className="inline-flex items-center gap-1 text-[11.5px] text-ink-soft hover:text-ink"
                  >
                    {expandAll ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                    {expandAll ? "全部收起" : "全部展开"}
                  </button>
                ) : null}
                <span className="flex items-center gap-1 text-[11.5px] text-muted">
                  <ScrollText size={12} /> 只读
                </span>
              </div>
            }
          />

          {data.chunks.length > 1 ? (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <div className="relative flex-1">
                <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
                <Input
                  aria-label="搜索原文片段"
                  value={chunkQuery}
                  onChange={(event) => setChunkQuery(event.target.value)}
                  placeholder="在原文片段中搜索关键词…"
                  className="h-9 pl-8 pr-7 text-[13px]"
                />
                {chunkQuery ? (
                  <button
                    type="button"
                    aria-label="清空原文搜索"
                    onClick={() => setChunkQuery("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted hover:text-ink"
                  >
                    <X size={13} />
                  </button>
                ) : null}
              </div>
              {activeKp ? (
                <Button size="sm" variant="ghost" onClick={() => setSelectedKpId(null)}>
                  清除知识点筛选
                </Button>
              ) : null}
            </div>
          ) : null}

          {targetId && !target && <p role="status" className="mb-3 text-[13px] text-gold">原文定位已失效，请在当前资料中重新查找。</p>}
          <div className="max-h-[70vh] space-y-2.5 overflow-y-auto pr-1">
            {visibleChunks.length === 0 ? (
              <p className="py-8 text-center text-[12.5px] text-muted">
                {data.chunks.length === 0 ? "暂无文本内容。" : "当前筛选条件下没有匹配的原文片段。"}
              </p>
            ) : (
              visibleChunks.map((chunk) => {
                const isTarget = chunk.id === targetId;
                const isOpen = expandAll || (expanded[chunk.id] ?? isTarget);
                const long = chunk.text.length > 260;
                const linkedToActive = Boolean(selectedKpId && chunk.kp_ids.includes(selectedKpId));
                return (
                  <div
                    key={chunk.id}
                    id={`chunk-${chunk.id}`}
                    tabIndex={isTarget ? -1 : undefined}
                    className={cn(
                      "rounded-lg border px-3.5 py-3 transition-colors",
                      linkedToActive || isTarget
                        ? "border-accent/35 bg-accent-soft/20"
                        : "border-line/80 bg-paper-soft",
                    )}
                  >
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <span className="num text-[11px] font-medium text-muted">#{chunk.ordinal + 1}</span>
                      {chunk.heading ? (
                        <span className="truncate text-[11.5px] font-medium text-ink-soft">{chunk.heading}</span>
                      ) : null}
                    </div>
                    <p
                      className={cn(
                        "whitespace-pre-wrap break-words text-[13px] leading-[1.8] text-ink-soft [overflow-wrap:anywhere]",
                        !isOpen && long && "line-clamp-4",
                      )}
                    >
                      <MathText text={chunk.text} />
                    </p>
                    {long && !expandAll ? (
                      <button
                        type="button"
                        onClick={() =>
                          setExpanded((current) => ({ ...current, [chunk.id]: !isOpen }))
                        }
                        className="mt-1 text-[11.5px] font-medium text-accent hover:underline"
                      >
                        {isOpen ? "收起" : "展开全文"}
                      </button>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>
        </Card>
      </div>

      <p className="flex items-center gap-1.5 text-[12px] text-muted">
        <Brain size={13} /> 想直接检验掌握程度？
        <button
          type="button"
          onClick={openCreateExam}
          disabled={data.status !== "ready"}
          className="inline-flex items-center gap-0.5 font-medium text-accent hover:underline disabled:opacity-50"
        >
          基于这份资料生成自测卷 <ArrowUpRight size={12} />
        </button>
      </p></>}

      <Modal
        open={renaming}
        onClose={() => setRenaming(false)}
        title="重命名资料"
        width="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRenaming(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={update.isPending}
              disabled={!renameTitle.trim()}
              onClick={() => void submitRename()}
            >
              保存
            </Button>
          </>
        }
      >
        <Field label="资料标题">
          <Input
            value={renameTitle}
            onChange={(event) => setRenameTitle(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.nativeEvent.isComposing && renameTitle.trim()) {
                void submitRename();
              }
            }}
          />
        </Field>
      </Modal>

      <Modal
        open={confirming}
        onClose={() => setConfirming(false)}
        title="删除这份资料？"
        width="sm"
        description="资料文本与知识点索引会被删除，已生成的试卷不受影响。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={async () => {
                try {
                  await remove.mutateAsync(data.id);
                  toast.push("资料已删除", "success");
                  navigate("/materials");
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
        <p className="text-[13px] text-ink-soft">{truncate(data.title, 80)}</p>
      </Modal>
    </div>
  );
}

function formatInt(value: number): string {
  return new Intl.NumberFormat("zh-CN").format(value ?? 0);
}
