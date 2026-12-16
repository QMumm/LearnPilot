import {
  BookOpen,
  Check,
  Compass,
  Cpu,
  Eye,
  EyeOff,
  FileText,
  Home,
  Pencil,
  Plus,
  RefreshCw,
  Settings as SettingsIcon,
  Sparkles,
  Trash,
  WifiOff,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import {
  useCreateSubject,
  useDeleteSubject,
  useSettings,
  useSubjects,
  useTestSettings,
  useUpdateSettings,
  useUpdateSubject,
} from "../api/queries";
import type { SettingsInput, Subject } from "../api/types";
import { PageHeader, SectionTitle } from "../components/layout";
import { AccountSettings } from "../components/account-settings";
import { ReviewSettingsCard } from "../components/review-settings";
import {
  Badge,
  Button,
  Card,
  Field,
  IconButton,
  Input,
  Modal,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn } from "../lib/utils";

const SPACE_COLORS = [
  { hex: "#2B6A58", label: "松石绿" },
  { hex: "#19283E", label: "靛蓝墨" },
  { hex: "#CF4C27", label: "朱砂橙" },
  { hex: "#B47F1E", label: "琥珀金" },
  { hex: "#5B4B6B", label: "烟紫灰" },
  { hex: "#2E5D75", label: "青黛蓝" },
];

export function SettingsPage() {
  return <div className="space-y-6"><AccountSettings /><ModelSettingsPage /></div>;
}

function ModelSettingsPage() {
  const toast = useToast();
  const settings = useSettings();
  const update = useUpdateSettings();
  const test = useTestSettings();
  const subjects = useSubjects();
  const createSubject = useCreateSubject();
  const updateSubject = useUpdateSubject();
  const deleteSubject = useDeleteSubject();
  const { subject: activeSubject, setSubjectId } = useActiveSubject();

  const provider = "auto" as const;
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [clearKey, setClearKey] = useState(false);
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com");
  const [temperature, setTemperature] = useState(0.3);
  const [newSubject, setNewSubject] = useState("");
  const [editingSubject, setEditingSubject] = useState<Subject | null>(null);
  const [editName, setEditName] = useState("");
  const [editColor, setEditColor] = useState("#2B6A58");
  const [pendingDeleteSubject, setPendingDeleteSubject] = useState<Subject | null>(null);
  const [testResult, setTestResult] = useState<{ message: string; ok: boolean } | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const edited = useRef(false);
  const revision = useRef(0);

  useEffect(() => {
    const data = settings.data;
    if (!data) return;
    revision.current += 1;
    setTestResult(null);
    if (edited.current) return;
    setModel(data.model);
    setBaseUrl(data.base_url);
    setTemperature(data.temperature);
  }, [settings.data]);

  useEffect(() => {
    if (!dirty) return;
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [dirty]);

  const edit = (change: () => void) => {
    edited.current = true;
    revision.current += 1;
    setDirty(true);
    setTestResult(null);
    setFormError(null);
    change();
  };

  const draftPayload = (): SettingsInput | null => {
    try {
      const url = new URL(baseUrl.trim());
      if (!["http:", "https:"].includes(url.protocol) || !url.hostname || /\s|\\/.test(baseUrl.trim())) {
        throw new Error("invalid endpoint");
      }
    } catch {
      setFormError("Base URL 须为有效的 http:// 或 https:// 地址");
      return null;
    }
    setFormError(null);
    const payload: SettingsInput = { provider, model: model.trim(), base_url: baseUrl.trim(), temperature };
    if (clearKey) payload.api_key = "";
    else if (apiKey.trim()) payload.api_key = apiKey.trim();
    return payload;
  };

  const resetDraft = () => {
    const saved = settings.data;
    if (!saved) return;
    edited.current = false;
    revision.current += 1;
    setModel(saved.model);
    setBaseUrl(saved.base_url);
    setTemperature(saved.temperature);
    setApiKey("");
    setClearKey(false);
    setShowKey(false);
    setTestResult(null);
    setFormError(null);
    setDirty(false);
  };

  const save = async () => {
    const payload = draftPayload();
    if (!payload || update.isPending) return;
    try {
      const saved = await update.mutateAsync(payload);
      edited.current = false;
      revision.current += 1;
      setModel(saved.model);
      setBaseUrl(saved.base_url);
      setTemperature(saved.temperature);
      setApiKey("");
      setShowKey(false);
      setClearKey(false);
      setDirty(false);
      setTestResult(null);
      toast.push("设置已保存", "success");
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const testConnection = async () => {
    const payload = draftPayload();
    if (!payload || test.isPending) return;
    const startedRevision = revision.current;
    setTestResult(null);
    try {
      const result = await test.mutateAsync(payload);
      if (startedRevision !== revision.current) return;
      if (!payload.model && result.model) {
        edited.current = true;
        setDirty(true);
        setModel(result.model);
      }
      setTestResult({
        message: `${result.message}${result.model ? `（模型：${result.model}）` : ""}${result.latency_ms !== undefined ? `（${result.latency_ms}ms）` : ""}`,
        ok: result.ok,
      });
    } catch (error) {
      if (startedRevision === revision.current) {
        setTestResult({ message: (error as Error).message, ok: false });
      }
    }
  };

  const saveSubjectEdit = async () => {
    if (!editingSubject || !editName.trim() || updateSubject.isPending) return;
    try {
      await updateSubject.mutateAsync({
        id: editingSubject.id,
        name: editName.trim(),
        color: editColor,
      });
      toast.push("学习空间已更新", "success");
      setEditingSubject(null);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  const confirmDeleteSubject = async () => {
    if (!pendingDeleteSubject || deleteSubject.isPending) return;
    const deletingId = pendingDeleteSubject.id;
    const remaining = (subjects.data ?? []).filter((item) => item.id !== deletingId);
    try {
      if (activeSubject?.id === deletingId && remaining.length > 0) {
        setSubjectId(remaining[0].id);
      }
      await deleteSubject.mutateAsync(deletingId);
      toast.push("已删除学习空间", "success");
      setPendingDeleteSubject(null);
    } catch (error) {
      toast.push((error as Error).message, "error");
    }
  };

  if (settings.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-9 w-1/4" />
        <Skeleton className="h-72" />
      </div>
    );
  }

  const data = settings.data;

  if (!data) {
    return (
      <div className="space-y-5">
        <PageHeader eyebrow="设置" title="模型与学习空间" description="读取配置后即可编辑模型参数。" />
        <Card className="p-5">
          <div role="alert">
            <p className="font-medium text-danger">无法读取模型设置</p>
            <p className="mt-2 break-words text-[13px] text-ink-soft">{settings.error?.message ?? "请重试读取配置。"}</p>
          </div>
          <Button className="mt-4" loading={settings.isFetching} onClick={() => void settings.refetch()}>重试</Button>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="设置"
        icon={<SettingsIcon size={12} />}
        title="模型与学习空间"
        description="支持官方服务和中转站。填写 API 接口地址与对应 Key，模型可自动识别；未配置密钥时使用离线模拟引擎。"
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-5">
          <ReviewSettingsCard />
          <Card className="p-5">
            <SectionTitle
              title="AI 渠道"
              description="当前支持一个 OpenAI 兼容的 Chat Completions 渠道。"
              action={
                <Badge tone={data?.offline ? "gold" : "jade"}>
                  {data?.offline ? <WifiOff size={11} /> : <Sparkles size={11} />}
                  {data?.provider_label}
                </Badge>
              }
            />

            {data?.notice ? (
              <p className="mb-4 rounded-lg border border-gold/25 bg-gold-soft/50 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-ink-soft">
                {data.notice}
              </p>
            ) : null}

            {settings.isError ? (
              <p role="alert" className="mb-4 text-[12.5px] text-danger">刷新配置失败，当前显示上次读取的配置：{settings.error.message}</p>
            ) : null}

            <fieldset disabled={update.isPending} className="min-w-0 space-y-4">
              <Field label="接口地址" hint="填写 API 基地址（通常含 /v1），也可填写完整的 /chat/completions 地址">
                <Input
                  aria-label="Base URL"
                  value={baseUrl}
                  onChange={(event) => edit(() => {
                    if (event.target.value.trim() !== baseUrl.trim()) setModel("");
                    setBaseUrl(event.target.value);
                  })}
                  placeholder="https://api.example.com/v1"
                />
              </Field>
              <p className="text-[12px] leading-relaxed text-muted">
                使用官方服务或中转站提供的 API 地址，不要填写管理后台或充值链接。接入中转站时，请使用该站签发的 Key。
              </p>

              <div className="space-y-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <label htmlFor="settings-api-key" className="text-[13px] font-medium text-ink">
                    API Key
                  </label>
                  <span className="text-[12px] text-muted">
                    {clearKey ? "保存后清除" : data.api_key_set ? `已配置 ${data.api_key_masked}` : "未配置"}
                  </span>
                </div>
                <div className="relative">
                  <Input
                    id="settings-api-key"
                    type={showKey ? "text" : "password"}
                    aria-label="API Key"
                    autoComplete="off"
                    value={apiKey}
                    onChange={(event) => edit(() => { setApiKey(event.target.value); setClearKey(false); })}
                    placeholder={clearKey ? "当前密钥将在保存后清除" : data.api_key_set ? "留空表示不修改" : "粘贴官方服务或中转站签发的 Key"}
                    className="pr-10"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((value) => !value)}
                    aria-label={showKey ? "隐藏密钥" : "显示密钥"}
                    title={showKey ? "隐藏密钥" : "显示密钥"}
                    className="absolute right-2 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-muted transition-colors hover:bg-paper-deep hover:text-ink"
                  >
                    {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>
              {data.api_key_set || clearKey ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="sm" variant="ghost" onClick={() => edit(() => {
                    setClearKey(!clearKey);
                    setApiKey("");
                  })}>{clearKey ? "撤销清除" : "清除密钥"}</Button>
                  {clearKey ? <span className="text-[12px] text-muted">点击保存后停用当前密钥；重新填写可替换。</span> : null}
                </div>
              ) : null}

              <details className="rounded-lg border border-line/80 bg-paper/45 px-3.5 py-3">
                <summary className="cursor-pointer text-[12.5px] font-medium text-ink">高级设置</summary>
                <div className="mt-3 space-y-4">
                  <Field label="模型名称" hint="留空自动获取并优先选择常见聊天模型；失败时填写渠道提供的模型名称">
                    <Input
                      aria-label="模型"
                      value={model}
                      onChange={(event) => edit(() => setModel(event.target.value))}
                      placeholder="留空自动识别"
                    />
                  </Field>
                  <Field label={`温度 ${temperature.toFixed(1)}`} hint="越低越稳定，越高越发散">
                    <input
                      type="range"
                      aria-label="温度"
                      min={0}
                      max={2}
                      step={0.1}
                      value={temperature}
                      onChange={(event) => edit(() => setTemperature(Number(event.target.value)))}
                      className="w-full"
                    />
                  </Field>
                </div>
              </details>

              {formError ? <p role="alert" className="text-[12.5px] text-danger">{formError}</p> : null}
              <p className="text-[12px] leading-relaxed text-muted">
                {dirty ? "有未保存的修改。" : "当前显示已保存的配置。"}测试连接仅验证当前填写的参数；保存后用于后续出题与评分。
              </p>
              <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
                {dirty ? (
                  <Button variant="ghost" onClick={resetDraft}>
                    撤销修改
                  </Button>
                ) : null}
                <Button
                  variant="primary"
                  icon={<Check size={14} />}
                  loading={update.isPending}
                  onClick={() => void save()}
                >
                  保存设置
                </Button>
                <Button
                  variant="secondary"
                  icon={<Cpu size={14} />}
                  loading={test.isPending}
                  onClick={() => void testConnection()}
                >
                  测试连接
                </Button>
                {testResult ? (
                  <span aria-live="polite" className={cn("text-[12px] font-medium", testResult.ok ? "text-jade" : "text-danger")}>{testResult.message}</span>
                ) : null}
              </div>
            </fieldset>
          </Card>

          <Card className="p-5">
            <SectionTitle title="学习空间" description="一个空间对应一套资料与知识点。支持重命名、更换标识色与删除多余空间。" />
            <div className="mb-3 flex flex-col gap-2 sm:flex-row">
              <Input
                aria-label="新学习空间名称"
                value={newSubject}
                onChange={(event) => setNewSubject(event.target.value)}
                placeholder="新学习空间名称，例如：计算机网络"
                className="min-w-0 flex-1"
                onKeyDown={(event) => {
                  if (
                    event.key === "Enter" &&
                    !event.nativeEvent.isComposing &&
                    !createSubject.isPending &&
                    newSubject.trim()
                  ) {
                    void createSubject
                      .mutateAsync({ name: newSubject.trim() })
                      .then((created) => {
                        setNewSubject("");
                        setSubjectId(created.id);
                        toast.push("已创建学习空间", "success");
                      })
                      .catch((error: Error) => toast.push(error.message, "error"));
                  }
                }}
              />
              <Button
                variant="secondary"
                icon={<Plus size={14} />}
                loading={createSubject.isPending}
                disabled={!newSubject.trim()}
                onClick={async () => {
                  try {
                    const created = await createSubject.mutateAsync({ name: newSubject.trim() });
                    setNewSubject("");
                    setSubjectId(created.id);
                    toast.push("已创建学习空间", "success");
                  } catch (error) {
                    toast.push((error as Error).message, "error");
                  }
                }}
              >
                新建
              </Button>
            </div>
            <ul className="divide-y divide-line/70">
              {(subjects.data ?? []).map((subject) => (
                <li key={subject.id} className="flex items-center gap-3 py-2.5">
                  <span
                    className="h-3 w-3 shrink-0 rounded-full ring-2 ring-paper-soft"
                    style={{ backgroundColor: subject.color }}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13.5px] font-medium text-ink">{subject.name}</p>
                    <p className="text-[11.5px] text-muted">
                      {subject.material_count} 份资料 · {subject.kp_count} 个知识点 · {subject.exam_count} 份试卷
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <IconButton
                      label={`编辑 ${subject.name}`}
                      onClick={() => {
                        setEditingSubject(subject);
                        setEditName(subject.name);
                        setEditColor(subject.color || "#2B6A58");
                      }}
                    >
                      <Pencil size={14} />
                    </IconButton>
                    <IconButton
                      label={`删除 ${subject.name}`}
                      disabled={(subjects.data ?? []).length <= 1}
                      onClick={() => {
                        if ((subjects.data ?? []).length <= 1) {
                          toast.push("至少需要保留一个学习空间", "error");
                          return;
                        }
                        setPendingDeleteSubject(subject);
                      }}
                    >
                      <Trash size={14} />
                    </IconButton>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        </div>

        <div className="space-y-4">
          <Card className="p-4">
            <h3 className="font-serif-cn text-[14.5px] text-ink">当前状态</h3>
            <dl className="mt-3 space-y-2 text-[12.5px]">
              <div className="flex justify-between gap-3">
                <dt className="text-muted">实际使用</dt>
                <dd className={cn("font-medium text-ink", data?.offline && "text-gold")}>
                  {data?.provider_label}
                </dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted">模型</dt>
                <dd className="truncate text-ink">{data?.model || "未识别"}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted">密钥</dt>
                <dd className="text-ink">{data?.api_key_set ? "已配置" : "未配置"}</dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted">温度</dt>
                <dd className="num text-ink">{data?.temperature.toFixed(1)}</dd>
              </div>
            </dl>
          </Card>

          <Card className="bg-paper-deep/45 p-4">
            <h3 className="flex items-center gap-1.5 font-serif-cn text-[14.5px] text-ink">
              <RefreshCw size={13} /> 离线模拟说明
            </h3>
            <p className="mt-2 text-[12px] leading-relaxed text-ink-soft">
              离线模式会基于资料原文做关键词抽取、完形/判断/简答题生成与要点覆盖度判分，流程与真实模型一致，但不具备语义理解能力。
              填写官方服务或中转站的兼容接口地址和 API Key 后保存，即可切换到真实模型。
            </p>
          </Card>

          <Card className="bg-paper-deep/45 p-4">
            <h3 className="font-serif-cn text-[14.5px] text-ink">接口文档</h3>
            <p className="mt-2 text-[12px] leading-relaxed text-ink-soft">
              后端启动后可在{" "}
              <a
                href="/docs"
                target="_blank"
                rel="noreferrer"
                className="font-medium text-accent hover:underline"
              >
                /docs
              </a>{" "}
              查看 OpenAPI 文档。健康检查：<code className="rounded bg-paper px-1.5 py-0.5 font-mono-cn text-[11.5px]">/api/health</code>
            </p>
          </Card>
        </div>
      </div>

      <Modal
        open={Boolean(editingSubject)}
        onClose={() => setEditingSubject(null)}
        title="编辑学习空间"
        width="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setEditingSubject(null)}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={updateSubject.isPending}
              disabled={!editName.trim()}
              onClick={() => void saveSubjectEdit()}
            >
              保存修改
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <Field label="空间名称">
            <Input
              value={editName}
              onChange={(event) => setEditName(event.target.value)}
              onKeyDown={(event) => {
                if (
                  event.key === "Enter" &&
                  !event.nativeEvent.isComposing &&
                  !updateSubject.isPending &&
                  editName.trim()
                ) {
                  void saveSubjectEdit();
                }
              }}
            />
          </Field>
          <div>
            <p className="mb-2 text-[13px] font-medium text-ink">标识色</p>
            <div className="flex flex-wrap gap-2">
              {SPACE_COLORS.map((swatch) => {
                const active = editColor.toUpperCase() === swatch.hex;
                return (
                  <button
                    key={swatch.hex}
                    type="button"
                    title={swatch.label}
                    aria-label={`选择颜色 ${swatch.label}`}
                    aria-pressed={active}
                    onClick={() => setEditColor(swatch.hex)}
                    className={cn(
                      "flex h-8 w-8 items-center justify-center rounded-full border-2 transition-transform hover:scale-105",
                      active ? "border-ink scale-105" : "border-transparent",
                    )}
                    style={{ backgroundColor: swatch.hex }}
                  >
                    {active ? <Check size={14} className="text-white" strokeWidth={3} /> : null}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={Boolean(pendingDeleteSubject)}
        onClose={() => setPendingDeleteSubject(null)}
        title="删除这个学习空间？"
        width="sm"
        description="该空间内的全部资料、知识点、试卷、作答记录、错题本和专项训练都会永久删除且无法恢复。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPendingDeleteSubject(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={deleteSubject.isPending}
              onClick={() => void confirmDeleteSubject()}
            >
              确认删除
            </Button>
          </>
        }
      >
        <div className="rounded-lg border border-danger/25 bg-danger-soft/45 px-3.5 py-3 text-[13px]">
          <p className="font-medium text-ink">{pendingDeleteSubject?.name}</p>
          <p className="mt-1 text-[12px] text-ink-soft">
            {pendingDeleteSubject?.material_count ?? 0} 份资料 · {pendingDeleteSubject?.kp_count ?? 0} 个知识点 ·{" "}
            {pendingDeleteSubject?.exam_count ?? 0} 份试卷
          </p>
        </div>
      </Modal>
    </div>
  );
}

export function NotFoundPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="走错路了"
        icon={<Compass size={12} />}
        title="页面不存在"
        description="这个地址可能已经失效，或者链接里的编号不完整。"
      />
      <Card className="p-8">
        <p className="text-[13px] leading-relaxed text-ink-soft">
          可以从左侧导航回到任意模块；如果你原本想查看某份试卷或某道错题，最新的记录都在下面的入口里。
        </p>
        <div className="mt-5 flex flex-wrap gap-3">
          <Link to="/" className="inline-flex items-center gap-1.5 rounded-lg bg-ink px-4 py-2 text-[13px] font-medium text-paper-soft transition-colors hover:bg-ink/90">
            <Home size={14} /> 回到总览
          </Link>
          <Link to="/exams" className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-paper px-4 py-2 text-[13px] text-ink transition-colors hover:border-ink/30">
            <FileText size={14} /> 我的试卷
          </Link>
          <Link to="/reviews" className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-paper px-4 py-2 text-[13px] text-ink transition-colors hover:border-ink/30">
            <BookOpen size={14} /> 错题本
          </Link>
        </div>
      </Card>
    </div>
  );
}
