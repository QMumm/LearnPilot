import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { api } from "../api/client";
import type { AccountActivity, AuthUser, CapacitySnapshot } from "../api/types";
import { useAuth } from "./auth-gate";
import { Badge, Button, Card, Field, Input, Modal } from "./ui";

export function AccountSettings() {
  const auth = useAuth();
  const [error, setError] = useState("");
  const [loggingOut, setLoggingOut] = useState(false);
  if (!auth.enabled || !auth.user) return null;
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div><h2 className="text-base font-medium text-ink">账号与安全</h2><p className="mt-1 text-sm text-ink-soft">当前账号：{auth.user.username} {auth.user.is_admin ? "（管理员）" : ""}</p></div>
        <Button loading={loggingOut} onClick={() => {
          setLoggingOut(true); setError("");
          void auth.logout().catch((failure: Error) => { setError(failure.message); setLoggingOut(false); });
        }}>退出登录</Button>
      </div>
      {error ? <p role="alert" className="mt-3 text-sm text-danger">{error}</p> : null}
      <PasswordForm />
      {auth.user.is_admin ? <UserManagement currentUser={auth.user} /> : null}
      {auth.user.is_admin ? <CapacityPanel /> : null}
    </Card>
  );
}

const laneNames = { exam_write: "保存与交卷", general: "常规请求", login: "账号登录", upload: "导入资料", expensive: "高开销请求", stream: "进度连接" } as const;
const jobNames = { grade_attempt: "判分", create_exam: "出卷", ingest: "资料解析", training_plan: "专项训练" } as const;
const submitSteps = { admission: "等待名额", auth: "认证", routing: "路由与调度", freeze: "锁定答卷",
  stage: "写入状态和任务", commit: "提交事务", response: "通知与响应" } as const;
const healthWarnings = {
  workers_unavailable: "后台线程未全部运行，请检查进程和任务日志。",
  queue_delayed: "任务通知积压，请检查判卷等待时间和模型响应。",
  history_timeout: "近 5 分钟有周报或复测查询等待超时，请检查查询负载。",
  history_delayed: "周报或复测排队已达等待上限的一半，请检查并发数和缓存命中情况。",
  memory_high: "内存用量已达资源组上限的 85%，请检查高开销任务。",
  memory_sustained: "近 5 分钟内，资源组内存曾连续至少 30 秒达到上限的 85%，请检查高开销任务和内存限制。",
  metrics_stale: "资源采样已延迟，当前读数暂不可用，请检查服务进程。",
  disk_unknown: "暂时无法读取数据盘容量，请检查挂载状态。",
  disk_low: "数据盘可用空间偏低，请检查卷容量和备份占用。",
};

function memory(bytes: number | null) {
  if (bytes == null) return "未知";
  if (bytes > 0 && bytes < 1048576) return Math.ceil(bytes / 1024) + " KiB";
  return (bytes / 1048576).toFixed(1) + " MiB";
}

function duration(ms: number | null) {
  if (ms == null) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const purposeNames: Record<string, string> = {
  ...jobNames, generate_exam: "生成试题", review_exam: "试卷复核", extract_kps: "提取知识点",
  review_rubric_scope: "评分要点复核", diagnose: "诊断", grade_subjective: "主观题判分",
  training_summary: "训练小结", connectivity_test: "连接测试",
};

function ActivityTable({ jobs, requests }: { jobs: AccountActivity[]; requests: AccountActivity[] }) {
  const [account, setAccount] = useState("");
  const rows = [...jobs, ...requests];
  const accounts = [...new Set(rows.map((row) => row.account))].sort();
  const selected = accounts.includes(account) ? account : "";
  if (!rows.length) return null;
  return (
    <details className="border-t border-line pt-3">
      <summary className="cursor-pointer font-medium text-ink">分账号任务与模型用量</summary>
      <p className="my-2 text-xs leading-relaxed text-muted">分别取最近 512 个已结束的后台任务和在线请求。账号和模型代号随服务重启更换。请求含重试，用量取渠道返回值。</p>
      <select aria-label="按账号代号筛选" className="rounded-md border border-line bg-paper-soft p-1.5" value={selected}
        onChange={(event) => setAccount(event.target.value)}>
        <option value="">全部账号</option>
        {accounts.map((id) => <option key={id} value={id}>{id}</option>)}
      </select>
      <div className="mt-2 max-h-72 overflow-auto">
        <table aria-label="账号与模型统计" className="num w-full whitespace-nowrap text-right text-xs">
          <thead className="sticky top-0 bg-paper-soft text-muted">
            <tr>{["账号代号", "任务", "模型代号", "次数 / 失败", "等待 P95", "执行 P95", "已知 Token", "未知用量次数"].map((title) => <th key={title} className="px-2 py-2">{title}</th>)}</tr>
          </thead>
          <tbody>{rows.filter((row) => !selected || row.account === selected).map((row) => (
            <tr key={[row.account, row.purpose, row.model].join("/")} className="border-t border-line [&>td]:p-2">
              <th scope="row" className="font-medium">{row.account}</th><td>{purposeNames[row.purpose] ?? "其他"}</td>
              <td>{row.model ?? "后台任务"}</td><td>{row.samples} / {row.failed}</td>
              <td>{duration(row.wait_p95_ms)}</td><td>{duration(row.run_p95_ms)}</td>
              <td>{row.reported_tokens ?? "—"}</td><td>{row.unknown_usage ?? "—"}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </details>
  );
}

function ResourceReadings({ data }: { data: NonNullable<CapacitySnapshot["resources"]> }) {
  const recent = data.window;
  return (
    <div className="space-y-1">
      <p>服务进程常驻内存 {memory(data.rss_bytes)} · CPU {data.cpu_percent == null ? "等待采样" :
        <>{data.cpu_percent}%（近 {data.sample_seconds} 秒，单核为 100%）</>}</p>
      {data.group_bytes != null && <p>资源组内存 {memory(data.group_bytes)} · 上限 {memory(data.group_limit_bytes)}</p>}
      {recent && <section className="rounded-lg bg-paper-deep/60 p-3">
        <h3 className="font-medium text-ink">近 {recent.seconds / 60} 分钟资源峰值</h3>
        <p className="mt-1 text-xs text-muted">共 {recent.samples} 次采样 · 上次采样距今 {data.age_seconds} 秒</p>
        <dl className="num mt-2 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
          <div><dt className="text-muted">进程常驻内存</dt><dd>{memory(recent.rss_peak_bytes)}</dd></div>
          <div><dt className="text-muted">进程 CPU</dt><dd>{recent.cpu_peak_percent == null ? "—" : recent.cpu_peak_percent + "%"}</dd></div>
          {recent.group_peak_bytes != null && <div><dt className="text-muted">资源组内存</dt><dd>{memory(recent.group_peak_bytes)}</dd></div>}
          <div><dt className="text-muted">临时盘最低可用</dt><dd>{memory(recent.temp_min_free_bytes)}</dd></div>
        </dl>
      </section>}
    </div>
  );
}

function CapacityPanel() {
  const [open, setOpen] = useState(false);
  const stats = useQuery({ queryKey: ["server-capacity"], queryFn: api.capacity, enabled: open,
    staleTime: 0, retry: false, refetchInterval: open ? 15000 : false });
  const data = stats.data;
  return (
    <details className="mt-4 border-t border-line pt-4" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer text-sm font-medium text-ink">服务器负载</summary>
      {open && <div className="mt-3 space-y-3 text-[13px] text-ink-soft">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>展开时每 15 秒刷新，累计值从进程启动时开始计算。</span>
          <Button size="sm" loading={stats.isFetching} onClick={() => void stats.refetch()}>刷新负载</Button>
        </div>
        {stats.isError ? <p role="alert" className="text-danger">暂时无法读取服务器负载，请稍后刷新。</p> : data ? (
          <>
            {data.health && <div className="space-y-1">
              {data.health.warnings.length > 0 && <ul role="alert" className="rounded-lg bg-gold-soft p-3 text-ink">
                {data.health.warnings.map((warning) => <li key={warning}>{healthWarnings[warning]}</li>)}
              </ul>}
              <p>最早通知已等待 {data.workers.oldest_notification_sec} 秒（达到 {data.health.queue_warn_seconds} 秒告警）</p>
              <p>数据盘可用 {data.health.disk_free_mb == null ? "未知" : data.health.disk_free_mb.toLocaleString() + " MiB"}（低于 {data.health.disk_warn_free_mb.toLocaleString()} MiB 告警）</p>
            </div>}
            {data.resources && <ResourceReadings data={data.resources} />}
            <p className={data.workers.stopping || data.workers.alive < data.workers.configured ? "text-danger" : "text-ink"}>
              后台线程 {data.workers.alive}/{data.workers.configured} · 等待处理的任务通知 {data.workers.pending_notifications} 条
              （含判卷 {data.workers.pending_grades} 条）
              {data.workers.stopping ? " · 正在停机" : ""}
            </p>
            {data.ocr?.enabled && <p className={data.ocr.alive ? "text-ink" : "text-danger"}>
              扫描件识别{data.ocr.alive ? "" : "线程已停止"} · 在途 {data.ocr.outstanding}/{data.ocr.limit} 份 ·
              已识别 {data.ocr.pages} 页 · 失败 {data.ocr.failed} 份 · 限流 {data.ocr.rejected} 次
            </p>}
            <p>考试写入排队 {data.lanes.exam_write.waiting}/{data.exam_write_backlog} · 累计排队 {data.lanes.exam_write.delayed} 次 · 最长等待 {data.exam_write_wait_ms / 1000} 秒</p>
            {data.history_reads && <p>周报与复测查询 {data.history_reads.active}/{data.history_reads.limit} · 排队 {data.history_reads.waiting} 个 · 累计等待 {data.history_reads.delayed} 次 · 等待超时 {data.history_reads.timed_out} 次 · 等待上限 {data.history_reads.wait_ms / 1000} 秒
              {data.history_reads.waiting > 0 && data.history_reads.oldest_wait_ms != null && <> · 队首已等待 {duration(data.history_reads.oldest_wait_ms)}</>}</p>}
            {data.history_cache && <p>学习记录缓存 {data.history_cache.limit_mb === 0 ? "已关闭" : <>
              {memory(data.history_cache.bytes)} / {data.history_cache.limit_mb} MiB · {data.history_cache.entries} 项 · 命中 {data.history_cache.hits} 次 · 未命中 {data.history_cache.misses} 次 · 淘汰 {data.history_cache.evictions} 项 · 超限跳过 {data.history_cache.oversized} 项</>}</p>}
            {data.creation_yield_ms != null && <p>新建任务为考试写入让行 {(data.lanes.general.yielded ?? 0) + (data.lanes.upload.yielded ?? 0)} 次 · 单次最多 {data.creation_yield_ms} 毫秒</p>}
            {data.history_yield_ms != null && <p>周报与复测为考试写入让行 {data.lanes.expensive.yielded ?? 0} 次 · 单次最多 {data.history_yield_ms} 毫秒</p>}
            {data.model && <div className="space-y-1 rounded-lg bg-paper-deep/60 p-3">
              <p>在线模型并发 {data.model.active}/{data.model.limit} · 并发已满 {data.model.busy} 次 · 重试预算 {data.model.retry_budget_sec} 秒</p>
              <p>每账号每日上限 · 调用 {data.model.daily_calls || "不限"} · 申请输出 Token {data.model.daily_output_tokens || "不限"}</p>
              <p>请求 {data.model.attempts} 次 · 已知用量 {data.model.reported_tokens == null ? "未知" : data.model.reported_tokens + " Token"} · 用量未知或未返回 {data.model.unknown_usage} 次</p>
            </div>}
            <div className="overflow-x-auto">
              <table className="num w-full text-right text-xs" aria-label="各类请求负载">
                <thead><tr className="text-muted"><th className="py-2 text-left">请求</th><th>使用/上限</th><th>峰值</th><th>拒绝</th><th>5xx</th></tr></thead>
                <tbody>{(Object.keys(laneNames) as (keyof typeof laneNames)[]).map((name) => {
                  const row = data.lanes[name];
                  if (!row) return null;
                  return <tr key={name} className="border-t border-line">
                    <th scope="row" className="py-2.5 text-left font-medium">{laneNames[name]}</th>
                    <td>{row.active}/{row.limit}</td><td>{row.peak}</td><td>{row.rejected}</td><td>{row.errors_5xx}</td>
                  </tr>;
                })}</tbody>
              </table>
            </div>
            <p className="text-xs text-muted">拒绝数只统计超过并发或排队上限的请求。5xx 统计已接收请求中的服务端错误。</p>
            {data.submission && <section className="rounded-lg bg-paper-deep/60 p-3">
              <h3 className="font-medium">交卷确认 P95 · {duration(data.submission.total_p95_ms)}</h3>
              <p className="mt-1 text-xs text-muted">最近 {data.submission.samples} 次首次交卷成功的服务端耗时，最多 256 次。各阶段单独统计，不能相加。</p>
              <dl className="num mt-2 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                {(Object.keys(submitSteps) as (keyof typeof submitSteps)[]).map((key) => (
                  <div key={key}><dt className="text-muted">{submitSteps[key]}</dt><dd>{duration(data.submission!.p95_ms[key])}</dd></div>
                ))}
              </dl>
            </section>}
            {data.workers.jobs && <>
              <div className="overflow-x-auto">
                <table className="num w-full whitespace-nowrap text-right text-xs" aria-label="后台任务耗时">
                  <thead><tr className="text-muted"><th className="py-2 text-left">任务</th><th>结束 / 失败</th><th>样本</th><th>等待 P95</th><th>执行 P95</th></tr></thead>
                  <tbody>{(Object.keys(jobNames) as (keyof typeof jobNames)[]).map((name) => {
                    const row = data.workers.jobs[name];
                    return <tr key={name} className="border-t border-line">
                      <th scope="row" className="py-2.5 text-left font-medium">{jobNames[name]}</th>
                      <td>{row.completed} / {row.failed}</td><td>{row.samples}</td>
                      <td className={name === "grade_attempt" && (row.wait_p95_ms ?? 0) > 30000 ? "text-danger" : ""}>{duration(row.wait_p95_ms)}</td>
                      <td>{duration(row.run_p95_ms)}</td>
                    </tr>;
                  })}</tbody>
                </table>
              </div>
              <p className="text-xs text-muted">每类取最近 256 个已结束任务，含失败任务。P95 表示 95% 的样本在该时长内完成等待或执行。尚未结束的任务不计入。</p>
            </>}
            <ActivityTable jobs={data.account_jobs ?? []} requests={data.account_requests ?? []} />
          </>
        ) : <p role="status">正在读取负载…</p>}
      </div>}
    </details>
  );
}

function PasswordForm() {
  const auth = useAuth();
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const update = useMutation({ mutationFn: api.changePassword, onSuccess: () => {
    setCurrent(""); setPassword(""); setConfirm(""); auth.reloadSession();
  } });
  function submit(event: FormEvent) {
    event.preventDefault();
    if (update.isPending) return;
    setError("");
    if (password !== confirm) { setError("两次输入的新密码不一致"); return; }
    update.mutate({ current_password: current, new_password: password }, {
      onError: (failure: Error) => setError(failure.message),
    });
  }
  return (
    <details className="mt-5 border-t border-line pt-4">
      <summary className="cursor-pointer text-sm font-medium text-ink">修改密码</summary>
      <form className="mt-4 grid gap-3 sm:grid-cols-3" onSubmit={submit}>
        <Field label="当前密码"><Input type="password" autoComplete="current-password" required maxLength={128} value={current} disabled={update.isPending} onChange={(event) => setCurrent(event.target.value)} /></Field>
        <Field label="新密码" hint="至少 12 位"><Input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={password} disabled={update.isPending} onChange={(event) => setPassword(event.target.value)} /></Field>
        <Field label="确认新密码"><Input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={confirm} disabled={update.isPending} onChange={(event) => setConfirm(event.target.value)} /></Field>
        {error ? <p role="alert" className="text-sm text-danger sm:col-span-3">{error}</p> : null}
        <div className="sm:col-span-3"><Button type="submit" loading={update.isPending}>更新密码</Button></div>
      </form>
    </details>
  );
}

function UserManagement({ currentUser }: { currentUser: AuthUser }) {
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [pendingDisable, setPendingDisable] = useState<AuthUser | null>(null);
  const [disableError, setDisableError] = useState("");
  const users = useQuery({ queryKey: ["auth-users"], queryFn: api.users, retry: false });
  const create = useMutation({ mutationFn: api.createUser, onSuccess: (user) => {
    setUsername(""); setPassword(""); setSuccess(`已创建账号 ${user.username}`);
    void queryClient.invalidateQueries({ queryKey: ["auth-users"] });
  } });
  const disable = useMutation({ mutationFn: api.disableUser, onSuccess: () => {
    setPendingDisable(null); void queryClient.invalidateQueries({ queryKey: ["auth-users"] });
  }, onError: (failure: Error) => setDisableError(failure.message) });
  function submit(event: FormEvent) {
    event.preventDefault();
    if (create.isPending) return;
    setError(""); setSuccess("");
    create.mutate({ username: username.trim(), password }, { onError: (failure: Error) => setError(failure.message) });
  }
  return (
    <details className="mt-4 border-t border-line pt-4">
      <summary className="cursor-pointer text-sm font-medium text-ink">管理账号</summary>
      <p className="mt-3 text-sm text-ink-soft">新账号拥有独立的学习资料、作答记录和 AI 配置。</p>
      <form className="mt-4 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onSubmit={submit}>
        <Field label="新账号用户名"><Input autoComplete="off" required minLength={3} maxLength={64} value={username} disabled={create.isPending} onChange={(event) => setUsername(event.target.value)} /></Field>
        <Field label="初始密码" hint="至少 12 位"><Input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={password} disabled={create.isPending} onChange={(event) => setPassword(event.target.value)} /></Field>
        <Button type="submit" loading={create.isPending}>创建账号</Button>
      </form>
      {error ? <p role="alert" className="mt-3 break-words text-sm text-danger">{error}</p> : null}
      {success ? <p role="status" className="mt-3 text-sm text-jade">{success}</p> : null}
      {users.isPending ? <p role="status" className="mt-4 text-sm text-muted">正在读取账号…</p> : users.isError ? (
        <div role="alert" className="mt-4 text-sm text-danger">{users.error.message} <Button size="sm" onClick={() => void users.refetch()}>重新读取账号</Button></div>
      ) : (
        <ul className="mt-4 divide-y divide-line">
          {users.data.map((user) => <li key={user.id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
            <span className="break-all text-ink">{user.username} {user.is_admin ? "（管理员）" : ""} {user.id === currentUser.id ? "· 当前账号" : ""}</span>
            {user.is_active === false ? <Badge>已停用</Badge> : user.id !== currentUser.id ? <Button size="sm" variant="danger" onClick={() => { setDisableError(""); setPendingDisable(user); }}>停用 {user.username}</Button> : null}
          </li>)}
        </ul>
      )}
      <Modal open={Boolean(pendingDisable)} onClose={() => { if (!disable.isPending) setPendingDisable(null); }} title="停用账号？" description={`停用 ${pendingDisable?.username ?? ""} 后，该用户将无法继续登录。学习数据会保留。`} footer={<>
        <Button disabled={disable.isPending} onClick={() => setPendingDisable(null)}>取消</Button>
        <Button variant="danger" loading={disable.isPending} onClick={() => { if (pendingDisable) { setDisableError(""); disable.mutate(pendingDisable.id); } }}>确认停用</Button>
      </>}><p className="text-sm text-ink-soft">请确认要停用的账号：{pendingDisable?.username}</p>
        {disableError ? <p role="alert" className="mt-3 break-words text-sm text-danger">{disableError}</p> : null}
      </Modal>
    </details>
  );
}
