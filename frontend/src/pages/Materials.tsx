import {
  BookOpen,
  CircleAlert,
  CircleCheck,
  FileText,
  Library,
  RefreshCw,
  ScrollText,
  Trash,
  Upload,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  useDeleteMaterial,
  useMaterials,
  usePasteMaterial,
  useReparseMaterial,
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
    return (
      <Badge tone="jade">
        <CircleCheck size={12} /> 已就绪
      </Badge>
    );
  }
  if (material.status === "failed") {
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
  onDelete,
  onReparse,
  reparsing,
}: {
  material: Material;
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
          "flex h-10 w-10 shrink-0 items-center justify-center rounded-md border",
          processing ? "border-line bg-paper-deep text-muted" : "border-line bg-paper-deep text-ink-soft",
        )}
      >
        <Icon size={17} strokeWidth={1.7} />
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to={`/materials/${material.id}`}
            className="truncate text-[14px] font-medium text-ink hover:text-accent"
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
            <ProgressBar value={42} tone="gold" height={4} />
          </div>
        ) : null}
        {material.status === "failed" && material.error ? (
          <p className="mt-1.5 line-clamp-2 text-[12px] text-danger">{truncate(material.error, 160)}</p>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center gap-1 opacity-70 transition-opacity group-hover:opacity-100">
        <IconButton label="重新解析" onClick={() => onReparse(material)} disabled={reparsing}>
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
  const { subject } = useActiveSubject();
  const materials = useMaterials(subject?.id);
  const upload = useUploadMaterials();
  const paste = usePasteMaterial();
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
  const fileInput = useRef<HTMLInputElement>(null);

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
    const list = Array.from(incoming);
    const tooBig = list.find((file) => file.size > MAX_MB * 1024 * 1024);
    if (tooBig) {
      toast.push(`${tooBig.name} 超过 ${MAX_MB}MB 上限`, "error");
      return;
    }
    setFiles((current) => {
      const seen = new Set(current.map((file) => `${file.name}:${file.size}`));
      return [...current, ...list.filter((file) => !seen.has(`${file.name}:${file.size}`))];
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

      <div className="flex flex-wrap items-center gap-3 text-[12.5px] text-muted">
        <span>共 {rows.length} 份</span>
        <span className="h-3 w-px bg-line" />
        <span>已就绪 {readyCount} 份</span>
        <span className="h-3 w-px bg-line" />
        <span>上限 {MAX_MB}MB / 文件</span>
        {materials.isFetching ? <span className="text-gold">刷新中…</span> : null}
      </div>

      {materials.isError ? (
        <ErrorNote message={(materials.error as Error).message} onRetry={() => void materials.refetch()} />
      ) : null}

      <Card className="overflow-hidden">
        {materials.isLoading ? (
          <div className="divide-y divide-line/70">
            {Array.from({ length: 3 }).map((_, index) => (
              <div key={index} className="flex items-center gap-4 px-4 py-4">
                <Skeleton className="h-10 w-10 rounded-md" />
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
        ) : (
          <div className="divide-y divide-line/70">
            {rows.map((material) => (
              <MaterialRow
                key={material.id}
                material={material}
                onDelete={setPendingDelete}
                onReparse={async (target) => {
                  try {
                    await reparse.mutateAsync(target.id);
                    toast.push("已重新入队解析", "success");
                  } catch (error) {
                    toast.push((error as Error).message, "error");
                  }
                }}
                reparsing={reparse.isPending}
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
          value={mode}
          onChange={setMode}
          options={[
            { value: "upload", label: "上传文件" },
            { value: "paste", label: "粘贴文本" },
          ]}
          className="mb-4"
        />

        {mode === "upload" ? (
          <div className="space-y-3">
            <div
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                addFiles(event.dataTransfer.files);
              }}
              onClick={() => fileInput.current?.click()}
              className={cn(
                "flex cursor-pointer flex-col items-center justify-center rounded-card border border-dashed px-6 py-10 text-center transition-colors",
                dragging ? "border-ink bg-paper-deep/70" : "border-line-strong bg-paper-deep/30 hover:border-ink/40",
              )}
            >
              <Upload size={22} className="mb-2.5 text-ink-soft" />
              <p className="text-[13.5px] text-ink">拖拽文件到这里，或点击选择</p>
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
                    className="flex items-center justify-between gap-3 rounded-md border border-line bg-paper-soft px-3 py-2"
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
            <Field label="正文" hint={`${pasteText.trim().length} 字符`}>
              <Textarea
                value={pasteText}
                onChange={(event) => setPasteText(event.target.value)}
                rows={10}
                placeholder="把讲义、笔记或错题解析粘贴到这里，建议 300 字以上以获得更准确的知识点。"
              />
            </Field>
          </div>
        )}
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
        <p className="text-[13px] text-ink-soft">{pendingDelete?.title}</p>
      </Modal>
    </div>
  );
}
