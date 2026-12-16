import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ScanText } from "lucide-react";
import { useEffect, useState } from "react";

import { api } from "../api/client";
import { qk } from "../api/queries";
import type { OcrReview } from "../api/types";
import { Badge, Button, Card, ErrorNote, Skeleton, Textarea, useToast } from "./ui";

function OriginalPage({ id, page }: { id: string; page: number }) {
  const [url, setUrl] = useState("");
  const [zoom, setZoom] = useState(false);
  const image = useQuery({
    queryKey: ["ocr-page", id, page], queryFn: () => api.ocrPage(id, page),
    gcTime: 0, staleTime: Infinity, retry: false,
  });
  useEffect(() => {
    if (!image.data) return;
    const src = URL.createObjectURL(image.data);
    setUrl(src);
    return () => URL.revokeObjectURL(src);
  }, [image.data]);
  if (image.error) return <ErrorNote message={image.error.message} onRetry={() => void image.refetch()} />;
  if (!url) return <Skeleton className="h-64" />;
  return <div className="min-w-0">
    <div className="mb-2 flex items-center justify-between">
      <span className="text-sm font-medium text-ink">原页预览</span>
      <Button size="sm" variant="ghost" aria-pressed={zoom} onClick={() => setZoom(!zoom)}>
        {zoom ? "适应宽度" : "放大原页"}
      </Button>
    </div>
    <div tabIndex={0} role="region" aria-label="原页滚动查看" className="max-h-[52vh] overflow-auto rounded-md border border-line bg-paper-deep">
      <img src={url} alt={"扫描件原页，第 " + page + " 页"} className={zoom ? "max-w-none" : "w-full"} />
    </div>
  </div>;
}

function Editor({ id, draft, onChange }: { id: string; draft: OcrReview; onChange: (next: OcrReview) => void }) {
  const toast = useToast();
  const [current, setCurrent] = useState(0);
  const [checked, setChecked] = useState(false);
  const [pages, setPages] = useState(() => draft.pages.map((p) => p.text));
  const [revision, setRevision] = useState(draft.revision);
  const [saved, setSaved] = useState(pages);
  const dirty = pages.some((p, i) => p !== saved[i]);
  const page = draft.pages[current];
  const length = pages.reduce((n, p) => n + p.trim().length, 0);
  const save = useMutation({
    mutationFn: (confirm: boolean) => api.editOcr(id, revision, pages, confirm),
    onSuccess: (next) => {
      setSaved(pages);
      setRevision(next.revision);
      onChange(next);
      toast.push(next.status === "confirmed" ? "校对完成，已提交解析" : "已保存全部页面", "success");
    },
  });
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-medium text-ink">校对识别稿</h2>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!current} onClick={() => setCurrent(current - 1)}>上一页</Button>
        <span role="status" className="num text-sm">第 {current + 1} / {pages.length} 页</span>
        <Button size="sm" disabled={current + 1 === pages.length} onClick={() => setCurrent(current + 1)}>下一页</Button>
      </div>
    </div>
    <div className="grid min-w-0 gap-4 lg:grid-cols-2">
      <OriginalPage key={current} id={id} page={current + 1} />
      <div className="min-w-0 space-y-2">
        <div className="flex min-h-8 flex-wrap items-center gap-2 text-sm">
          <label htmlFor="ocr-text" className="font-medium text-ink">第 {current + 1} 页识别稿</label>
          {page.low_confidence && <Badge tone="gold">{page.confidence === null ? "未识别到文字，请手动补录" : "部分文字置信度低"}</Badge>}
          {page.check_symbols && <Badge tone="gold">请逐项核对数字和运算符</Badge>}
          {page.confidence !== null && <span className="text-xs text-muted">原始平均置信度 {page.confidence} / 100</span>}
        </div>
        <Textarea id="ocr-text" key={current} rows={12} maxLength={12000} value={pages[current]}
          aria-describedby="ocr-hint" disabled={save.isPending} placeholder="对照原页补充文字，留空将忽略本页"
          onChange={(event) => {
            setChecked(false);
            setPages(pages.map((value, i) => i === current ? event.target.value : value));
          }} />
        <p id="ocr-hint" className="text-xs leading-relaxed text-muted">高置信度也可能认错公式或打乱表格顺序。留空的页面会被忽略。全文共 {length} 字，至少需要 20 字。</p>
      </div>
    </div>
    <div className="space-y-3 border-t border-line pt-4 text-[13px]">
      <label className="flex cursor-pointer items-start gap-2 leading-relaxed text-ink-soft">
        <input className="mt-1 size-4 shrink-0 accent-accent" type="checkbox" checked={checked}
          disabled={save.isPending} onChange={(e) => setChecked(e.target.checked)} />
        我已核对全部 {pages.length} 页，同意将校对稿用于知识点提取和出题。确认后会移除预览，无法继续编辑。
      </label>
      {save.error && <ErrorNote message={save.error.message} />}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <span role="status" className="mr-auto text-xs text-muted">{dirty ? "有未保存的修改，离开前请保存" : "校对稿已保存"}</span>
        <Button disabled={!dirty || save.isPending} loading={save.isPending && !save.variables} onClick={() => save.mutate(false)}>保存草稿</Button>
        <Button variant="primary" disabled={!checked || save.isPending || length < 20} loading={save.isPending && save.variables}
          onClick={() => save.mutate(true)}>确认并解析</Button>
      </div>
    </div>
  </div>;
}

export function OcrPanel({ id }: { id: string }) {
  const qc = useQueryClient();
  const key = ["ocr", id];
  const review = useQuery({
    queryKey: key, queryFn: () => api.ocr(id), gcTime: 0, retry: false,
    refetchOnWindowFocus: false, refetchOnReconnect: false,
    refetchInterval: (q) => ["queued", "running"].includes(q.state.data?.status ?? "") ? 1500 : false,
  });
  const onChange = (next: OcrReview) => {
    qc.setQueryData(key, next);
    void qc.invalidateQueries({ queryKey: qk.materialsRoot });
    void qc.invalidateQueries({ queryKey: qk.material(id) });
    if (next.status === "confirmed") {
      for (const queryKey of [qk.overview, qk.subjects, ["knowledge-points"], ["diagnostics"]]) {
        void qc.invalidateQueries({ queryKey });
      }
    }
  };
  const start = useMutation({ mutationFn: () => api.startOcr(id), onSuccess: onChange });
  const data = review.data;
  useEffect(() => {
    if (data?.status === "confirmed") void qc.invalidateQueries({ queryKey: qk.material(id) });
  }, [data?.status, id, qc]);
  if (review.error) return <ErrorNote message={review.error.message} onRetry={() => void review.refetch()} />;
  if (!data) return <Skeleton className="h-36" />;
  if (data.status === "draft") return <Card className="min-w-0 p-4 sm:p-5"><Editor id={id} draft={data} onChange={onChange} /></Card>;
  const busy = data.status === "queued" || data.status === "running";
  return <Card className="space-y-3 p-5">
    <h2 className="flex items-center gap-2 font-medium text-ink"><ScanText size={18} />扫描件文字识别</h2>
    {busy || data.status === "confirmed" ? (
      <p role="status" className="text-sm text-ink-soft">{data.status === "confirmed" ? "校对完成，正在更新资料…" :
        (data.status === "queued" ? "正在排队。" : "正在识别原页。") + "可稍后从资料库回来校对。"}</p>
    ) : <>
      <p className="text-sm leading-relaxed text-ink-soft">未提取到可用文字。可在本机或部署服务器上识别最多 {data.page_limit} 页，校对并确认后才会提取知识点。</p>
      {(data.error || start.error) && <ErrorNote message={start.error?.message || data.error} />}
      <Button variant="primary" loading={start.isPending} onClick={() => start.mutate()}>{data.status === "failed" ? "重新识别" : "识别扫描件"}</Button>
    </>}
  </Card>;
}
