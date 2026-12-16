import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, CalendarDays, Check, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import { qk } from "../api/queries";
import type { ChapterOption, ChapterSlot, StatsOverview, StudyCalendar, StudyChange } from "../api/types";
import { Badge, Button, Card, ErrorNote, Field, IconButton, Input, Modal, Select } from "./ui";

function chapterName(chapter: ChapterOption) {
  return chapter.heading ? chapter.material_title + " · " + chapter.heading : chapter.material_title;
}

type Props = { subjectId: string; plan?: StudyCalendar | null };

function GoalEditor({ subjectId, plan, onClose, onSave, saving, error }: Props & {
  onClose: () => void; onSave: (change: StudyChange) => void; saving: boolean; error?: Error | null;
}) {
  // Keep the original revision with this draft, even if the overview refreshes mid-edit.
  const [revision] = useState(plan?.revision ?? 0);
  const [examDate, setExamDate] = useState(plan?.exam_date ?? "");
  const [minutes, setMinutes] = useState(String(plan?.daily_minutes ?? 30));
  const [zone, setZone] = useState(() => plan?.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const [paused, setPaused] = useState(Boolean(plan?.paused));
  const [selected, setSelected] = useState<ChapterOption[]>(plan?.chapters ?? []);
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  useEffect(() => {
    const timer = window.setTimeout(() => { setQuery(search.trim()); setOffset(0); }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  const choices = useQuery({
    queryKey: ["study-chapters", subjectId, query, offset],
    queryFn: () => api.studyChapters(subjectId, query, offset), staleTime: 0,
  });
  const zones = new Set([zone, "Asia/Shanghai", "UTC", ...(Intl.supportedValuesOf?.("timeZone") ?? [])]);
  const remove = (key: string) => setSelected(selected.filter((item) => item.chunk_id !== key));
  const stale = revision !== (plan?.revision ?? 0);
  return (
    <Modal open title="备考安排" onClose={() => { if (!saving) onClose(); }}
      description="按选择顺序安排考前复习，每章一次，每次 5–20 分钟。调整计划不会调用模型。"
      footer={<>
        <Button variant="ghost" disabled={saving} onClick={onClose}>取消</Button>
        <Button variant="primary" type="submit" form="study-goal" loading={saving} disabled={stale}>保存计划</Button>
      </>}>
      <form id="study-goal" className="space-y-4" onSubmit={(event) => {
        event.preventDefault();
        if (!stale && !saving) onSave({ expected_revision: revision, exam_date: examDate, daily_minutes: Number(minutes),
          time_zone: zone, paused, chapter_ids: selected.map((chapter) => chapter.chunk_id) });
      }}>
        <fieldset className="grid min-w-0 gap-3 sm:grid-cols-2" disabled={saving}>
          <Field label="考试日期"><Input required type="date" className="min-w-0" value={examDate} onChange={(e) => setExamDate(e.target.value)} /></Field>
          <Field label="每天复习分钟数"><Input required type="number" min={5} max={480} step={1} value={minutes} onChange={(e) => setMinutes(e.target.value)} /></Field>
          <Field label="备考时区"><Select value={zone} onChange={(e) => setZone(e.target.value)}>
            {[...zones].map((key) => <option key={key} value={key}>{key}</option>)}
          </Select></Field>
          {plan && <label className="flex min-h-11 items-center gap-2 self-end text-sm"><input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} />暂停安排，保留进度</label>}
        </fieldset>
        <div className="text-sm font-medium">优先章节 · {selected.length}/40</div>
        {selected.length > 0 && <ol aria-label="已选章节" className="max-h-44 divide-y divide-line overflow-y-auto rounded-lg bg-paper-deep/60 px-3">
          {selected.map((chapter, index) => (
            <li key={chapter.chunk_id} className="flex items-center gap-1.5 py-1 text-[13px]">
              <span className="num text-muted">{index + 1}.</span>
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{chapterName(chapter)}</span>
              <IconButton className="min-h-11 min-w-11" label={"上移第 " + (index + 1) + " 章"} disabled={!index || saving} onClick={() => {
                const ordered = [...selected];
                [ordered[index - 1], ordered[index]] = [ordered[index], ordered[index - 1]];
                setSelected(ordered);
              }}><ArrowUp size={15} /></IconButton>
              <IconButton className="min-h-11 min-w-11" label={"移除第 " + (index + 1) + " 章"} disabled={saving} onClick={() => remove(chapter.chunk_id)}><X size={15} /></IconButton>
            </li>
          ))}
        </ol>}
        <Input type="search" maxLength={120} aria-label="搜索资料或章节" placeholder="搜索资料或章节" value={search} onChange={(e) => setSearch(e.target.value)} />
        {choices.isError ? <ErrorNote message={choices.error.message} onRetry={() => void choices.refetch()} /> :
          <div className="max-h-48 divide-y divide-line overflow-y-auto text-[13px]">
            {choices.isLoading ? "正在读取章节…" : !choices.data?.length ? <p className="text-muted">没有匹配章节。可先保存考试日期，导入资料后再选。</p> :
              choices.data.map((chapter) => {
                const checked = selected.some((s) => s.chunk_id === chapter.chunk_id);
                return <label key={chapter.chunk_id} className="flex min-h-11 cursor-pointer items-center gap-2 py-2 [overflow-wrap:anywhere]">
                  <input type="checkbox" className="shrink-0 accent-jade" checked={checked} disabled={saving || (!checked && selected.length >= 40)}
                    onChange={() => checked ? remove(chapter.chunk_id) : setSelected([...selected, chapter])} />
                  {chapterName(chapter)}
                </label>;
              })}
          </div>}
        {(offset > 0 || choices.data?.length === 50) && <div className="flex gap-2">
          <Button disabled={!offset} onClick={() => setOffset(offset - 50)}>上一页</Button>
          <Button disabled={choices.data?.length !== 50} onClick={() => setOffset(offset + 50)}>下一页</Button>
        </div>}
        {stale ? <ErrorNote message="计划已在其他页面更新，请关闭后重新编辑。" /> : error && <ErrorNote message={error.message} />}
      </form>
    </Modal>
  );
}

function slotLabel(slot: ChapterSlot) {
  switch (slot.status) {
    case "skipped": return "已跳过";
    case "done": return slot.day + " · 已完成";
    case "overflow": return "暂未排入";
    case "paused": return "已暂停";
    case "scheduled": return slot.day + " · " + slot.minutes + " 分钟";
  }
}

export function StudyCalendarPanel({ subjectId, plan }: Props) {
  const [editing, setEditing] = useState(false);
  const qc = useQueryClient();
  const queryKey = qk.overviewScoped(subjectId);
  const mutation = useMutation({
    mutationFn: (change: StudyChange) => api.changeStudyPlan(subjectId, change),
    onSuccess: async (updated) => {
      await qc.cancelQueries({ queryKey });
      qc.setQueryData<StatsOverview>(queryKey, (previous) => previous && (previous.study_plan?.revision ?? 0) <= updated.revision
        ? { ...previous, study_plan: updated } : previous);
      setEditing(false);
    },
    onError: (error) => {
      if (error instanceof ApiError && [0, 404, 409].includes(error.status)) {
        void qc.invalidateQueries({ queryKey });
        void qc.invalidateQueries({ queryKey: ["study-chapters", subjectId] });
      }
    },
  });
  const change = (slot: ChapterSlot, action: "complete" | "defer" | "skip" | "restore") => {
    if (plan) mutation.mutate({ expected_revision: plan.revision, action, today: plan.today, chunk_id: slot.chunk_id });
  };
  const chapters = plan?.chapters ?? [];
  const isToday = (slot: ChapterSlot) => slot.status === "scheduled" && slot.day === plan?.today;
  const today = chapters.filter(isToday);
  const rest = chapters.filter((slot) => !isToday(slot)).sort((a, b) => {
    const date = (item: ChapterSlot) => item.status === "scheduled" ? item.day ?? "" : "~";
    return date(a) < date(b) ? -1 : date(a) > date(b) ? 1 : 0;
  });
  const overflow = chapters.filter((chapter) => chapter.status === "overflow").length;
  const done = chapters.filter((chapter) => chapter.status === "done").length;
  const busy = mutation.isPending;
  return (
    <section aria-label="备考计划">
      <Card className="p-5 [overflow-wrap:anywhere]">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <CalendarDays size={17} className="text-jade" />
              <h2 className="font-serif-cn text-[18px] font-medium">备考计划</h2>
              {plan && <Badge tone={plan.days_left > 0 && !plan.paused ? "jade" : "gold"}>
                {plan.paused ? "已暂停" : plan.days_left > 0 ? "距考试 " + plan.days_left + " 天" : plan.days_left === 0 ? "今天考试" : "考试日期已过"}
              </Badge>}
            </div>
            <p className="mt-1 text-[13px] text-muted">{plan ?
              plan.exam_date + " 考试 · " + plan.time_zone + " · 每天 " + plan.daily_minutes + " 分钟 · 已完成 " + done + "/" + chapters.length + " 章"
              : "选出重点章节，按每天可用时间排到考试前一天。"}</p>
          </div>
          <Button className="min-h-11" disabled={busy} onClick={() => { mutation.reset(); setEditing(true); }}>{plan ? "调整计划" : "设置备考计划"}</Button>
        </div>
        {plan && !plan.paused && <div className="mt-4 border-t border-line pt-3 text-[13px] text-ink-soft">
          {plan.days_left <= 0 ? <p>已停止排课。调整考试日期后可继续安排。</p> : !chapters.length ? <p>还没有可复习的章节。请在「调整计划」中选择就绪资料，重新解析后需重新选择。</p> : <>
            <p aria-live="polite">今天 · {plan.today}　已完成 {plan.spent_today} 分钟，{today.length ? "还有 " + today.reduce((sum, c) => sum + c.minutes, 0) + " 分钟" : "没有待复习章节"}</p>
            {overflow > 0 && <p className="mt-2 text-gold">还有 {overflow} 章排不进考前时间，可增加每日分钟数或调整顺序。</p>}
            <ol aria-label="今日章节" className="mt-1 divide-y divide-line">
              {today.map((chapter) => <li key={chapter.chunk_id} className="flex flex-wrap items-center justify-between gap-x-3 py-2">
                <Link to={"/materials/" + chapter.material_id + "#chunk-" + chapter.chunk_id} className="flex min-h-11 min-w-0 flex-1 basis-60 items-center gap-2 text-ink hover:underline">
                  <Badge tone="jade" className="shrink-0">{chapter.minutes} 分钟</Badge><span className="min-w-0">{chapterName(chapter)}</span>
                </Link>
                <div className="flex flex-wrap gap-1">
                  <Button className="min-h-11" size="sm" variant="primary" icon={<Check size={14} />} disabled={busy} onClick={() => change(chapter, "complete")}>完成</Button>
                  <Button className="min-h-11" size="sm" variant="ghost" disabled={busy || plan.days_left <= 1} onClick={() => change(chapter, "defer")}>延至明天</Button>
                  <Button className="min-h-11" size="sm" variant="ghost" disabled={busy} onClick={() => change(chapter, "skip")}>跳过</Button>
                </div>
              </li>)}
            </ol>
          </>}
          {rest.length > 0 && <details className="mt-2">
            <summary className="cursor-pointer py-2 font-medium text-ink">其他日期与复习记录（{rest.length}）</summary>
            <ul className="divide-y divide-line">{rest.map((item) => <li key={item.chunk_id} className="flex flex-wrap items-center gap-x-3 py-2">
              <span className="text-muted">{slotLabel(item)}</span><span className="min-w-0 flex-1 basis-48">{chapterName(item)}</span>
              {(item.status === "done" || item.status === "skipped" || (item.deferred_until && item.deferred_until > plan.today)) &&
                <Button className="min-h-11" size="sm" variant="ghost" disabled={busy} onClick={() => change(item, "restore")}>恢复安排</Button>}
            </li>)}</ul>
          </details>}
        </div>}
        {!editing && mutation.error && <ErrorNote message={mutation.error.message} />}
      </Card>
      {editing && <GoalEditor subjectId={subjectId} plan={plan} onClose={() => { mutation.reset(); setEditing(false); }}
        onSave={mutation.mutate} saving={busy} error={mutation.error} />}
    </section>
  );
}
