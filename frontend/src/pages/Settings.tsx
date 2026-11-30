import {
  BookOpen,
  Check,
  Compass,
  Cpu,
  FileText,
  Home,
  Plus,
  RefreshCw,
  Settings as SettingsIcon,
  Sparkles,
  Trash,
  WifiOff,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import {
  useCreateSubject,
  useDeleteSubject,
  useSettings,
  useSubjects,
  useTestSettings,
  useUpdateSettings,
} from "../api/queries";
import { PageHeader, SectionTitle } from "../components/layout";
import {
  Badge,
  Button,
  Card,
  Field,
  IconButton,
  Input,
  Segmented,
  Skeleton,
  useToast,
} from "../components/ui";
import { useActiveSubject } from "../lib/subject";
import { cn } from "../lib/utils";

export function SettingsPage() {
  const toast = useToast();
  const settings = useSettings();
  const update = useUpdateSettings();
  const test = useTestSettings();
  const subjects = useSubjects();
  const createSubject = useCreateSubject();
  const deleteSubject = useDeleteSubject();
  const { setSubjectId } = useActiveSubject();

  const [provider, setProvider] = useState<"auto" | "deepseek" | "mock">("auto");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("deepseek-chat");
  const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com");
  const [temperature, setTemperature] = useState(0.3);
  const [newSubject, setNewSubject] = useState("");
  const [testResult, setTestResult] = useState<string | null>(null);

  useEffect(() => {
    const data = settings.data;
    if (!data) return;
    setProvider(data.provider);
    setModel(data.model);
    setBaseUrl(data.base_url);
    setTemperature(data.temperature);
  }, [settings.data]);

  const save = async () => {
    const payload: Record<string, unknown> = { provider, model, base_url: baseUrl, temperature };
    if (apiKey.trim()) payload.api_key = apiKey.trim();
    try {
      await update.mutateAsync(payload);
      setApiKey("");
      toast.push("设置已保存", "success");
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

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="设置"
        icon={<SettingsIcon size={12} />}
        title="模型与学习空间"
        description="配置 AI 提供方与密钥。未配置密钥时会自动使用离线模拟引擎，完整流程依然可用。"
      />

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="space-y-5">
          <Card className="p-5">
            <SectionTitle
              title="AI 提供方"
              description="DeepSeek 兼容 OpenAI 协议，也可以填任意兼容端点。"
              action={
                <Badge tone={data?.offline ? "gold" : "jade"}>
                  {data?.offline ? <WifiOff size={11} /> : <Sparkles size={11} />}
                  {data?.provider_label}
                </Badge>
              }
            />

            {data?.notice ? (
              <p className="mb-4 rounded-md border border-gold/25 bg-gold-soft/50 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-ink-soft">
                {data.notice}
              </p>
            ) : null}

            <div className="space-y-4">
              <Field label="模式">
                <Segmented
                  value={provider}
                  onChange={setProvider}
                  options={[
                    { value: "auto", label: "自动" },
                    { value: "deepseek", label: "DeepSeek" },
                    { value: "mock", label: "离线模拟" },
                  ]}
                />
              </Field>

              <Field
                label="API Key"
                hint={data?.api_key_set ? `已配置 ${data.api_key_masked}` : "未配置"}
              >
                <Input
                  type="password"
                  autoComplete="off"
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                  placeholder={data?.api_key_set ? "留空表示不修改" : "sk-..."}
                />
              </Field>

              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="模型">
                  <Input
                    value={model}
                    onChange={(event) => setModel(event.target.value)}
                    list="model-options"
                    placeholder="deepseek-chat"
                  />
                  <datalist id="model-options">
                    {(data?.options.models ?? []).map((name) => (
                      <option key={name} value={name} />
                    ))}
                  </datalist>
                </Field>
                <Field label="Base URL">
                  <Input
                    value={baseUrl}
                    onChange={(event) => setBaseUrl(event.target.value)}
                    placeholder="https://api.deepseek.com"
                  />
                </Field>
              </div>

              <Field label={`温度 ${temperature.toFixed(1)}`} hint="越低越稳定，越高越发散">
                <input
                  type="range"
                  min={0}
                  max={1.5}
                  step={0.1}
                  value={temperature}
                  onChange={(event) => setTemperature(Number(event.target.value))}
                  className="w-full accent-[#1B2A41]"
                />
              </Field>

              <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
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
                  onClick={async () => {
                    setTestResult(null);
                    try {
                      const result = await test.mutateAsync();
                      setTestResult(
                        `${result.message}${result.latency_ms ? `（${result.latency_ms}ms）` : ""}`,
                      );
                    } catch (error) {
                      setTestResult((error as Error).message);
                    }
                  }}
                >
                  测试连接
                </Button>
                {testResult ? (
                  <span className="text-[12px] text-ink-soft">{testResult}</span>
                ) : null}
              </div>
            </div>
          </Card>

          <Card className="p-5">
            <SectionTitle title="学习空间" description="一个空间对应一套资料与知识点。可删除多余空间。" />
            <div className="mb-3 flex gap-2">
              <Input
                value={newSubject}
                onChange={(event) => setNewSubject(event.target.value)}
                placeholder="新学习空间名称，例如：计算机网络"
                onKeyDown={(event) => {
                  if (event.key === "Enter" && newSubject.trim()) {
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
                    className="h-2.5 w-2.5 rounded-full"
                    style={{ backgroundColor: subject.color }}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13px] text-ink">{subject.name}</p>
                    <p className="text-[11.5px] text-muted">
                      {subject.material_count} 份资料 · {subject.kp_count} 个知识点 · {subject.exam_count} 份试卷
                    </p>
                  </div>
                  <IconButton
                    label={`删除 ${subject.name}`}
                    onClick={async () => {
                      if ((subjects.data ?? []).length <= 1) {
                        toast.push("至少需要保留一个学习空间", "error");
                        return;
                      }
                      try {
                        await deleteSubject.mutateAsync(subject.id);
                        toast.push("已删除", "success");
                      } catch (error) {
                        toast.push((error as Error).message, "error");
                      }
                    }}
                  >
                    <Trash size={14} />
                  </IconButton>
                </li>
              ))}
            </ul>
          </Card>
        </div>

        <div className="space-y-4">
          <Card className="p-4">
            <h3 className="font-serif-cn text-[14px] text-ink">当前状态</h3>
            <dl className="mt-3 space-y-2 text-[12.5px]">
              <div className="flex justify-between gap-3">
                <dt className="text-muted">实际使用</dt>
                <dd className={cn("text-ink", data?.offline && "text-gold")}>
                  {data?.offline ? "离线模拟引擎" : "DeepSeek API"}
                </dd>
              </div>
              <div className="flex justify-between gap-3">
                <dt className="text-muted">模型</dt>
                <dd className="truncate text-ink">{data?.model}</dd>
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

          <Card className="bg-paper-deep/40 p-4">
            <h3 className="flex items-center gap-1.5 font-serif-cn text-[14px] text-ink">
              <RefreshCw size={13} /> 离线模拟说明
            </h3>
            <p className="mt-2 text-[12px] leading-relaxed text-ink-soft">
              离线模式会基于资料原文做关键词抽取、完形/判断/简答题生成与要点覆盖度判分，流程与真实模型一致，但不具备语义理解能力。
              配置密钥后切换到「自动」或「DeepSeek」即可获得完整效果。
            </p>
          </Card>

          <Card className="bg-paper-deep/40 p-4">
            <h3 className="font-serif-cn text-[14px] text-ink">接口文档</h3>
            <p className="mt-2 text-[12px] leading-relaxed text-ink-soft">
              后端启动后可在{" "}
              <a
                href="/docs"
                target="_blank"
                rel="noreferrer"
                className="text-accent hover:underline"
              >
                /docs
              </a>{" "}
              查看 OpenAPI 文档。健康检查：<code className="rounded bg-paper px-1 py-0.5 text-[11.5px]">/api/health</code>
            </p>
          </Card>
        </div>
      </div>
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
          <Link to="/" className="inline-flex items-center gap-1.5 rounded-md bg-ink px-4 py-2 text-[13px] font-medium text-paper transition-colors hover:bg-ink/90">
            <Home size={14} /> 回到总览
          </Link>
          <Link to="/exams" className="inline-flex items-center gap-1.5 rounded-md border border-line bg-paper px-4 py-2 text-[13px] text-ink transition-colors hover:border-ink/30">
            <FileText size={14} /> 我的试卷
          </Link>
          <Link to="/reviews" className="inline-flex items-center gap-1.5 rounded-md border border-line bg-paper px-4 py-2 text-[13px] text-ink transition-colors hover:border-ink/30">
            <BookOpen size={14} /> 错题本
          </Link>
        </div>
      </Card>
    </div>
  );
}
