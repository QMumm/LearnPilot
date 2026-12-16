import {
  BookOpen,
  CircleAlert,
  CircleCheck,
  FileText,
  Library,
  Pencil,
  RefreshCw,
  ScrollText,
  Search,
  Trash,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  useDeleteMaterial,
  useMaterials,
  usePasteMaterial,
  useReparseMaterial,
  useUpdateMaterial,
  useUploadMaterials,
} from "../api/queries";
import type { Material } from "../api/types";
import { PageHeader } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorNote,
  Field,
  IconButton,
  Input,
  Modal,
  ProgressBar,
  Segmented,
  Skeleton,
  Textarea,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn, formatFileSize, formatRelative, truncate } from "../lib/utils";

const ACCEPT = ".pdf,.docx,.pptx,.txt,.md,.markdown,.xlsx";
const MAX_MB = 25;

type MaterialFilter = "all" | "ready" | "partial" | "failed" | "processing" | "scan";

function needsOcr(material: Material) {
  return Boolean(material.status === "failed" && material.ocr_status && material.ocr_status !== "confirmed");
}

const TYPE_ICON: Record<string, typeof FileText> = {
  pdf: ScrollText,
  docx: FileText,
  pptx: Library,
  xlsx: Library,
  txt: ScrollText,
  md: ScrollText,
  paste: ScrollText,
};

function StatusChip({ material }: { material: Material }) {
  if (material.status === "ready") {
    if (material.extraction_report?.status === "partial" || material.extraction_report?.status === "fallback") {
      return (
        <Badge tone="gold">
          <CircleAlert size={12} /> {material.extraction_report.status === "partial" ? "知识点待补全" : "本地关键词"}
        </Badge>
      );
    }
    return (
      <Badge tone="jade">
        <CircleCheck size={12} /> 已就绪
      </Badge>
    );
  }
  if (material.status === "failed") {
    if (material.ocr_status && material.ocr_status !== "confirmed") {
      return <Badge tone="gold">{{ available: "可识别扫描件", queued: "等待识别", running: "识别中",
        draft: "待校对", failed: "识别失败" }[material.ocr_status]}</Badge>;
    }
    return (
      <Badge tone="danger">
        <CircleAlert size={12} /> 解析失败
      </Badge>
    );
  }
  const label =
    material.status === "pending"
      ? "排队中"
      : material.status === "parsing"
        ? "解析中"
        : "抽取知识点";
  return <Badge tone="gold">{label}</Badge>;
}

function MaterialRow({
  material,
  onRename,
  onDelete,
  onReparse,
  reparsing,
}: {
  material: Material;
  onRename: (material: Material) => void;
  onDelete: (material: Material) => void;
  onReparse: (material: Material) => void;
  reparsing: boolean;
}) {
  const Icon = TYPE_ICON[material.source_type] ?? FileText;
  const processing = !["ready", "failed"].includes(material.status);

  return (
    <div className="group flex flex-wrap items-center gap-4 px-4 py-4 transition-colors hover:bg-paper-deep/35">
      <span
        className={cn(
          "flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border",
          processing ? "border-gold/30 bg-gold-soft/50 text-gold" : "border-line bg-paper-deep/70 text-ink-soft",
        )}
      >
        <Icon size={17} strokeWidth={1.7} />
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to={`/materials/${material.id}`}
            className="truncate text-[14.5px] font-medium text-ink transition-colors hover:text-accent"
          >
            {material.title}
          </Link>
          <StatusChip material={material} />
        </div>
        <p className="mt-1 text-[11.5px] text-muted">
          {material.source_type.toUpperCase()} · {formatFileSize(material.size_bytes)} ·{" "}
          {material.chunk_count} 段 · {material.kp_count} 个知识点 · {formatRelative(material.created_at)}
        </p>
        {processing ? (
          <div className="mt-2 max-w-xs">
            <ProgressBar value={0} indeterminate tone="gold" height={4} label="资料解析中" />
          </div>
        ) : null}
        {needsOcr(material) ? (
          <Link className="mt-1 inline-block text-[13px] text-accent hover:underline" to={"/materials/" + material.id}>
            查看扫描件与校对稿
          </Link>
        ) : material.status === "failed" && material.error ? (
          <p className="mt-1.5 line-clamp-2 text-[12px] text-danger">{truncate(material.error, 160)}</p>
        ) : null}
        {material.status === "ready" && material.extraction_report && material.extraction_report.status !== "complete" ? (
          <p className="mt-1.5 text-[12px] text-gold">AI 抽取未全部完成，查看详情可重新解析。</p>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center gap-1 opacity-100 transition-opacity md:opacity-70 md:group-hover:opacity-100 md:group-focus-within:opacity-100">
        <IconButton label="重命名资料" onClick={() => onRename(material)}>
          <Pencil size={14} />
        </IconButton>
        <IconButton label="重新解析" onClick={() => onReparse(material)} disabled={reparsing || processing ||
          ["queued", "running", "draft"].includes(material.ocr_status ?? "")}>
          <RefreshCw size={14} className={reparsing ? "animate-spin" : undefined} />
        </IconButton>
        <IconButton label="删除资料" onClick={() => onDelete(material)}>
          <Trash size={14} />
        </IconButton>
      </div>
    </div>
  );
}

export function MaterialsPage() {
  const importModeId = useId();
  const { subject, isLoading: subjectsLoading, error: subjectsError, refetch: refetchSubjects } = useActiveSubject();
  const materials = useMaterials(subject?.id, Boolean(subject?.id));
  const upload = useUploadMaterials();
  const paste = usePasteMaterial();
  const update = useUpdateMaterial();
  const remove = useDeleteMaterial();
  const reparse = useReparseMaterial();
  const toast = useToast();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const [importOpen, setImportOpen] = useState(false);
  const [mode, setMode] = useState<"upload" | "paste">("upload");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");
  const [pendingDelete, setPendingDelete] = useState<Material | null>(null);
  const [renaming, setRenaming] = useState<Material | null>(null);
  const [renameTitle, setRenameTitle] = useState("");
  const [reparsingId, setReparsingId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<MaterialFilter>("all");
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setFilter("all");
    setSearch("");
  }, [subject?.id]);

  useEffect(() => {
    if (searchParams.get("import") === "1") {
      setImportOpen(true);
      const next = new URLSearchParams(searchParams);
      next.delete("import");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  const addFiles = (incoming: FileList | null) => {
    if (!incoming) return;
    const allowedExts = new Set(ACCEPT.split(",").map((ext) => ext.trim().toLowerCase()));
    const accepted: File[] = [];
    const rejected: string[] = [];
    for (const file of Array.from(incoming)) {
      const dot = file.name.lastIndexOf(".");
      const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
      if (!allowedExts.has(ext)) {
        rejected.push(`${file.name}（不支持的格式）`);
        continue;
      }
      if (file.size === 0) {
        rejected.push(`${file.name}（文件为空）`);
        continue;
      }
      if (file.size > MAX_MB * 1024 * 1024) {
        rejected.push(`${file.name}（超过 ${MAX_MB}MB 上限）`);
        continue;
      }
      accepted.push(file);
    }
    if (rejected.length > 0) {
      toast.push(`已跳过无效文件：${rejected.slice(0, 2).join("、")}${rejected.length > 2 ? ` 等 ${rejected.length} 个` : ""}`, "error");
    }
    if (accepted.length === 0) return;
    setFiles((current) => {
      const seen = new Set(current.map((file) => `${file.name}:${file.size}`));
      return [...current, ...accepted.filter((file) => !seen.has(`${file.name}:${file.size}`))];
    });
  };

  const submitUpload = async () => {
    if (!subject || files.length === 0) return;
    try {
      const created = await upload.mutateAsync({ subjectId: subject.id, files });
      toast.push(`已导入 ${created.length} 份资料，正在后台解析`, "success");
      setFiles([]);
      setImportOpen(false);
      if (created.length === 1) navigate(`/materials/${created[0].id}`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const submitPaste = async () => {
    if (!subject) return;
    if (pasteText.trim().length < 20) {
      toast.push("文本太短，至少需要 20 个字符", "error");
      return;
    }
    try {
      const created = await paste.mutateAsync({
        subject_id: subject.id,
        title: pasteTitle.trim() || "粘贴的学习资料",
        text: pasteText,
      });
      toast.push("已创建资料，正在解析并抽取知识点", "success");
      setPasteTitle("");
      setPasteText("");
      setImportOpen(false);
      navigate(`/materials/${created.id}`);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const submitRename = async () => {
    if (!renaming || !renameTitle.trim()) return;
    try {
      await update.mutateAsync({ id: renaming.id, title: renameTitle.trim() });
      toast.push("资料标题已更新", "success");
      setRenaming(null);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    try {
      await remove.mutateAsync(pendingDelete.id);
      toast.push("资料已删除", "success");
      setPendingDelete(null);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const rows = materials.data ?? [];
  const readyCount = rows.filter((row) => row.status === "ready").length;
  const partialCount = rows.filter(
    (row) => row.status === "ready" && row.extraction_report && row.extraction_report.status !== "complete",
  ).length;
  const scanCount = rows.filter(needsOcr).length;
  const failedCount = rows.filter((row) => row.status === "failed").length - scanCount;
  const processingCount = rows.filter((row) => !["ready", "failed"].includes(row.status)).length;

  const activeFilter: MaterialFilter =
    (filter === "partial" && partialCount === 0) ||
    (filter === "scan" && scanCount === 0) ||
    (filter === "processing" && processingCount === 0) ||
    (filter === "failed" && failedCount === 0)
      ? "all"
      : filter;

  const visibleRows = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return rows.filter((row) => {
      if (activeFilter === "ready" && row.status !== "ready") return false;
      if (
        activeFilter === "partial" &&
        !(row.status === "ready" && row.extraction_report && row.extraction_report.status !== "complete")
      ) {
        return false;
      }
      if (activeFilter === "scan" && !needsOcr(row)) return false;
      if (activeFilter === "failed" && (row.status !== "failed" || needsOcr(row))) return false;
      if (activeFilter === "processing" && ["ready", "failed"].includes(row.status)) return false;
      if (keyword && !row.title.toLowerCase().includes(keyword) && !row.filename.toLowerCase().includes(keyword)) {
        return false;
      }
      return true;
    });
  }, [rows, activeFilter, search]);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="资料库"
        icon={<Library size={12} />}
        title="学习资料"
        description="支持 PDF、Word、PowerPoint、Excel、TXT / Markdown，也可以直接粘贴文本。导入后会自动切分并抽取知识点。"
        actions={
          <Button variant="primary" icon={<Upload size={15} />} onClick={() => setImportOpen(true)}>
            导入资料
          </Button>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line/80 bg-paper-soft/80 px-4 py-3">
        <div className="flex flex-wrap items-center gap-5">
          <div>
            <p className="text-[11px] text-muted">资料总数</p>
            <p className="num mt-0.5 font-serif-cn text-[20px] leading-none text-ink">
              {rows.length}<span className="ml-1 font-sans-cn text-[11px] text-muted">份</span>
            </p>
          </div>
          <span className="h-8 w-px bg-line" aria-hidden="true" />
          <div>
            <p className="text-[11px] text-muted">解析就绪</p>
            <p className="num mt-0.5 font-serif-cn text-[20px] leading-none text-jade">
              {readyCount}<span className="ml-1 font-sans-cn text-[11px] text-muted">份</span>
            </p>
          </div>
          {partialCount > 0 ? (
            <>
              <span className="h-8 w-px bg-line" aria-hidden="true" />
              <div>
                <p className="text-[11px] text-muted">待补全</p>
                <p className="num mt-0.5 font-serif-cn text-[20px] leading-none text-gold">
                  {partialCount}<span className="ml-1 font-sans-cn text-[11px] text-muted">份</span>
                </p>
              </div>
            </>
          ) : null}
        </div>
        <div className="flex items-center gap-2 text-[11.5px] text-muted">
          <span className="h-1.5 w-1.5 rounded-full bg-line-strong" aria-hidden="true" />
          <span>单个文件不超过 {MAX_MB}MB</span>
          {materials.isFetching ? <span className="text-gold">· 刷新中…</span> : null}
        </div>
      </div>

      {rows.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="按状态筛选资料">
            {[
              { key: "all" as const, label: `全部 (${rows.length})` },
              { key: "ready" as const, label: `就绪 (${readyCount})` },
              ...(scanCount > 0 ? [{ key: "scan" as const, label: "扫描件 (" + scanCount + ")" }] : []),
              ...(partialCount > 0 ? [{ key: "partial" as const, label: `待补全 (${partialCount})` }] : []),
              ...(processingCount > 0 ? [{ key: "processing" as const, label: `处理中 (${processingCount})` }] : []),
              ...(failedCount > 0 ? [{ key: "failed" as const, label: `失败 (${failedCount})` }] : []),
            ].map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setFilter(item.key)}
                aria-pressed={activeFilter === item.key}
                className={cn(
                  "rounded-pill border px-3 py-1 text-[12px] font-medium transition-colors",
                  activeFilter === item.key
                    ? "border-ink bg-ink text-paper-soft"
                    : "border-line bg-paper-soft text-ink-soft hover:border-line-strong hover:text-ink",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
          <div className="relative w-full sm:w-56">
            <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <Input
              aria-label="搜索资料"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="搜索资料标题…"
              className="h-9 pl-8 pr-7 text-[13px]"
            />
            {search ? (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => setSearch("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted hover:text-ink"
              >
                <X size={13} />
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {subjectsError ? (
        <ErrorNote message={subjectsError.message} onRetry={refetchSubjects} />
      ) : materials.isError ? (
        <ErrorNote message={(materials.error as Error).message} onRetry={() => void materials.refetch()} />
      ) : null}

      <Card className="overflow-hidden">
        {subjectsLoading || materials.isLoading ? (
          <div className="divide-y divide-line/70">
            {Array.from({ length: 3 }).map((_, index) => (
              <div key={index} className="flex items-center gap-4 px-4 py-4">
                <Skeleton className="h-10 w-10 rounded-lg" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="h-3.5 w-1/3" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={<BookOpen size={20} />}
            title="资料库还是空的"
            description="上传课件、教材、讲义或题库，AI 会读取内容并建立知识点索引，之后就能据此出卷。"
            action={
              <Button variant="primary" icon={<Upload size={15} />} onClick={() => setImportOpen(true)}>
                选择文件
              </Button>
            }
          />
        ) : visibleRows.length === 0 ? (
          <EmptyState
            className="border-0 py-10"
            title="没有匹配的资料"
            description="试试清空筛选或换个关键词。"
            action={
              <Button
                size="sm"
                onClick={() => {
                  setFilter("all");
                  setSearch("");
                }}
              >
                重置筛选
              </Button>
            }
          />
        ) : (
          <div className="divide-y divide-line/70">
            {visibleRows.map((material) => (
              <MaterialRow
                key={material.id}
                material={material}
                onRename={(target) => {
                  setRenaming(target);
                  setRenameTitle(target.title);
                }}
                onDelete={setPendingDelete}
                onReparse={async (target) => {
                  setReparsingId(target.id);
                  try {
                    await reparse.mutateAsync(target.id);
                    toast.push("已重新入队解析", "success");
                  } catch (error) {
                    toast.push((error as Error).message, "error");
                  } finally {
                    setReparsingId(null);
                  }
                }}
                reparsing={reparsingId === material.id}
              />
            ))}
          </div>
        )}
      </Card>

      <Modal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="导入学习资料"
        description="文档会在后台解析、切分并抽取知识点，通常几十秒内完成。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setImportOpen(false)}>
              取消
            </Button>
            {mode === "upload" ? (
              <Button
                variant="primary"
                loading={upload.isPending}
                disabled={files.length === 0}
                onClick={() => void submitUpload()}
              >
                开始导入{files.length > 0 ? `（${files.length}）` : ""}
              </Button>
            ) : (
              <Button
                variant="primary"
                loading={paste.isPending}
                disabled={pasteText.trim().length < 20}
                onClick={() => void submitPaste()}
              >
                生成资料并解析
              </Button>
            )}
          </>
        }
      >
        <Segmented
          id={importModeId}
          label="导入方式"
          panelId={`${importModeId}-panel`}
          value={mode}
          onChange={setMode}
          options={[
            { value: "upload", label: "上传文件" },
            { value: "paste", label: "粘贴文本" },
          ]}
          className="mb-4"
        />

        <div id={`${importModeId}-panel`} role="tabpanel" aria-labelledby={`${importModeId}-${mode}`}>
        {mode === "upload" ? (
          <div className="space-y-3">
            <div
              role="button"
              tabIndex={0}
              aria-label="选择或拖拽学习资料文件"
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                  setDragging(false);
                }
              }}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                addFiles(event.dataTransfer.files);
              }}
              onClick={() => fileInput.current?.click()}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  fileInput.current?.click();
                }
              }}
              className={cn(
                "flex cursor-pointer flex-col items-center justify-center rounded-card border border-dashed px-6 py-10 text-center transition-colors",
                dragging ? "border-ink bg-paper-deep/70" : "border-line-strong bg-paper-deep/30 hover:border-ink/40",
              )}
            >
              <Upload size={22} className="mb-2.5 text-ink-soft" />
              <p className="text-[13.5px] font-medium text-ink">拖拽文件到这里，或点击选择</p>
              <p className="mt-1 text-[12px] text-muted">PDF / DOCX / PPTX / XLSX / TXT / MD，单个不超过 {MAX_MB}MB</p>
              <input
                ref={fileInput}
                type="file"
                multiple
                accept={ACCEPT}
                className="hidden"
                onChange={(event) => {
                  addFiles(event.target.files);
                  event.target.value = "";
                }}
              />
            </div>

            {files.length > 0 ? (
              <ul className="space-y-1.5">
                {files.map((file, index) => (
                  <li
                    key={`${file.name}-${index}`}
                    className="flex items-center justify-between gap-3 rounded-lg border border-line bg-paper-soft px-3 py-2"
                  >
                    <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink-soft">{file.name}</span>
                    <span className="num text-[11.5px] text-muted">{formatFileSize(file.size)}</span>
                    <button
                      type="button"
                      onClick={() => setFiles((current) => current.filter((_, i) => i !== index))}
                      className="text-[12px] text-muted hover:text-danger"
                    >
                      移除
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : (
          <div className="space-y-3">
            <Field label="标题" hint="用于在资料库中识别">
              <Input
                value={pasteTitle}
                onChange={(event) => setPasteTitle(event.target.value)}
                placeholder="例如：计算机网络 · 传输层笔记"
              />
            </Field>
            <Field
              label="正文"
              hint={
                pasteText.trim().length < 20
                  ? `${pasteText.trim().length} / 至少 20 字`
                  : `${pasteText.trim().length} 字符`
              }
            >
              <Textarea
                value={pasteText}
                onChange={(event) => setPasteText(event.target.value)}
                rows={10}
                placeholder="把讲义、笔记或错题解析粘贴到这里，建议 300 字以上以获得更准确的知识点。"
              />
            </Field>
          </div>
        )}
        </div>
      </Modal>

      <Modal
        open={Boolean(renaming)}
        onClose={() => setRenaming(null)}
        title="重命名资料"
        width="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRenaming(null)}>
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
              if (event.key === "Enter" && !event.nativeEvent.isComposing && !update.isPending && renameTitle.trim()) {
                void submitRename();
              }
            }}
          />
        </Field>
      </Modal>

      <Modal
        open={Boolean(pendingDelete)}
        onClose={() => setPendingDelete(null)}
        title="删除这份资料？"
        width="sm"
        description="资料、切分文本与关联的知识点索引会被一并删除，已生成的试卷不受影响。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPendingDelete(null)}>
              取消
            </Button>
            <Button variant="danger" loading={remove.isPending} onClick={() => void confirmDelete()}>
              删除
            </Button>
          </>
        }
      >
        <p className="break-words text-[13px] text-ink-soft">{pendingDelete?.title}</p>
      </Modal>
    </div>
  );
}
