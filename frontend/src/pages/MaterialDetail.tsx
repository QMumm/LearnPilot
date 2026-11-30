import { ArrowLeft, ArrowUpRight, Brain, RefreshCw, ScrollText, Sparkles, Trash } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useDeleteMaterial, useMaterial, useReparseMaterial } from "../api/queries";
import { MasteryBar } from "../components/charts";
import { PageHeader, SectionTitle } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Modal,
  ProgressBar,
  Skeleton,
  useToast,
} from "../components/ui";
import { cn, formatFileSize, formatRelative, formatPercent, truncate } from "../lib/utils";

export function MaterialDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const toast = useToast();
  const material = useMaterial(id);
  const reparse = useReparseMaterial();
  const remove = useDeleteMaterial();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [confirming, setConfirming] = useState(false);

  if (material.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-4 w-1/2" />
        <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
          <Skeleton className="h-80" />
          <Skeleton className="h-80" />
        </div>
      </div>
    );
  }

  if (material.isError || !material.data) {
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

  const data = material.data;
  const processing = !["ready", "failed"].includes(data.status);
  const job = data.job;
  const progress = job?.progress ?? (processing ? 35 : 100);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-[12px] text-muted">
        <Link to="/materials" className="inline-flex items-center gap-1 hover:text-ink">
          <ArrowLeft size={13} /> 资料库
        </Link>
        <span>/</span>
        <span className="text-ink-soft">{data.title}</span>
      </div>

      <PageHeader
        eyebrow={data.source_type.toUpperCase()}
        title={data.title}
        description={`${formatFileSize(data.size_bytes)} · ${data.chunk_count} 段文本 · ${formatInt(data.char_count)} 字 · 导入于 ${formatRelative(data.created_at)}`}
        actions={
          <>
            <Button
              variant="secondary"
              icon={<RefreshCw size={14} />}
              loading={reparse.isPending}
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
              onClick={() => navigate(`/exams/new?material=${data.id}`)}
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
            <span className="flex items-center gap-2 text-ink">
              <RefreshCw size={14} className="animate-spin text-gold" />
              {job?.stage || "处理中"}
            </span>
            <span className="num text-[12px] text-muted">{job?.progress ?? 30}%</span>
          </div>
          <ProgressBar value={progress} tone="gold" />
          <p className="mt-2 text-[12px] text-muted">
            {job?.message || "正在解析文档、切分文本并用 AI 抽取知识点，请稍候…"}
          </p>
        </Card>
      ) : null}

      {data.status === "failed" ? (
        <ErrorNote
          message={data.error || "解析失败，请检查文件内容后重试。"}
          onRetry={() => void reparse.mutateAsync(data.id)}
        />
      ) : null}

      <div className="grid gap-5 lg:grid-cols-[330px_1fr]">
        <Card className="h-fit p-4">
          <SectionTitle
            title={`知识点 · ${data.knowledge_points.length}`}
            description="AI 从资料中抽取，可用于定向出卷与训练。"
          />
          {data.knowledge_points.length === 0 ? (
            <p className="py-8 text-center text-[12.5px] text-muted">
              {processing ? "抽取中…" : "未抽取到知识点，可尝试重新解析。"}
            </p>
          ) : (
            <ul className="space-y-2.5">
              {data.knowledge_points.map((kp) => (
                <li key={kp.id} className="rounded-md border border-line bg-paper-soft px-3 py-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-[13px] font-medium text-ink">{kp.name}</p>
                    <Badge tone={kp.importance >= 0.7 ? "accent" : "neutral"}>
                      权重 {formatPercent(kp.importance, 0)}
                    </Badge>
                  </div>
                  {kp.summary ? (
                    <p className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-muted">{kp.summary}</p>
                  ) : null}
                  {kp.mastery_score !== null && kp.mastery_score !== undefined ? (
                    <MasteryBar score={kp.mastery_score} className="mt-2" height={4} />
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-4">
          <SectionTitle
            title="解析后的原文"
            description={`共 ${data.chunk_count} 段，已按标题与长度切分，用于检索与出题。`}
            action={
              <span className="flex items-center gap-1 text-[11.5px] text-muted">
                <ScrollText size={12} /> 只读
              </span>
            }
          />
          <div className="max-h-[70vh] space-y-2 overflow-y-auto pr-1">
            {data.chunks.length === 0 ? (
              <p className="py-8 text-center text-[12.5px] text-muted">暂无文本内容。</p>
            ) : (
              data.chunks.map((chunk) => {
                const isOpen = expanded[chunk.id] ?? false;
                const long = chunk.text.length > 260;
                return (
                  <div key={chunk.id} className="rounded-md border border-line/80 bg-paper-soft px-3.5 py-3">
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <span className="num text-[11px] text-muted">#{chunk.ordinal + 1}</span>
                      {chunk.heading ? (
                        <span className="truncate text-[11.5px] text-ink-soft">{chunk.heading}</span>
                      ) : null}
                    </div>
                    <p
                      className={cn(
                        "whitespace-pre-wrap text-[13px] leading-[1.8] text-ink-soft",
                        !isOpen && long && "line-clamp-4",
                      )}
                    >
                      {chunk.text}
                    </p>
                    {long ? (
                      <button
                        type="button"
                        onClick={() =>
                          setExpanded((current) => ({ ...current, [chunk.id]: !isOpen }))
                        }
                        className="mt-1 text-[11.5px] text-accent hover:underline"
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
        <Link to={`/exams/new?material=${data.id}`} className="inline-flex items-center gap-0.5 text-accent hover:underline">
          基于这份资料生成自测卷 <ArrowUpRight size={12} />
        </Link>
      </p>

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
