import {
  Brain,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Dumbbell,
  FileText,
  LayoutDashboard,
  Library,
  Settings as SettingsIcon,
  Sparkles,
  Target,
  WifiOff,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";

import { useSettings } from "../api/queries";
import { useActiveSubject } from "../lib/subject";
import { cn } from "../lib/utils";
import { Select, Skeleton } from "./ui";

const NAV = [
  { to: "/", label: "总览", icon: LayoutDashboard, end: true },
  { to: "/materials", label: "资料库", icon: Library, end: false },
  { to: "/exams", label: "试卷", icon: FileText, end: false },
  { to: "/reviews", label: "错题本", icon: BookOpen, end: false },
  { to: "/weakness", label: "薄弱点", icon: Target, end: false },
  { to: "/training", label: "专项训练", icon: Dumbbell, end: false },
  { to: "/settings", label: "设置", icon: SettingsIcon, end: false },
];

function Brand({ collapsed }: { collapsed: boolean }) {
  return (
    <div className={cn("flex items-center gap-2.5", collapsed && "justify-center")}>
      <span className="relative flex h-9 w-9 items-center justify-center rounded-[9px] bg-ink text-paper-soft">
        <Brain size={18} strokeWidth={1.7} />
        <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-paper bg-accent" />
      </span>
      {!collapsed ? (
        <span className="leading-tight">
          <span className="block font-serif-cn text-[17px] tracking-tight text-ink">LearnPilot</span>
          <span className="block text-[11px] tracking-[0.14em] text-muted">AI 学习驾驶舱</span>
        </span>
      ) : null}
    </div>
  );
}

function ProviderPill() {
  const { data, isLoading } = useSettings();
  if (isLoading) return <Skeleton className="h-7 w-full" />;
  const offline = data?.offline ?? true;
  return (
    <NavLink
      to="/settings"
      className="flex items-center justify-between gap-2 rounded-md border border-line bg-paper-soft px-2.5 py-2 transition-colors hover:border-line-strong"
    >
      <span className="flex items-center gap-1.5 text-[12px] text-ink-soft">
        {offline ? <WifiOff size={13} /> : <Sparkles size={13} className="text-accent" />}
        {data?.provider_label ?? "未知"}
      </span>
      <span className={cn("h-1.5 w-1.5 rounded-full", offline ? "bg-gold" : "bg-jade")} />
    </NavLink>
  );
}

function SubjectPicker({ compact = false }: { compact?: boolean }) {
  const { subjects, subject, setSubjectId } = useActiveSubject();
  if (subjects.length === 0) return null;
  if (compact) {
    return (
      <Select
        aria-label="切换学习空间"
        value={subject?.id ?? ""}
        onChange={(event) => setSubjectId(event.target.value)}
        className="h-8 w-auto max-w-[9rem] text-[12px]"
      >
        {subjects.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </Select>
    );
  }
  return (
    <label className="block">
      <span className="mb-1 block text-[11px] uppercase tracking-[0.16em] text-muted">
        学习空间
      </span>
      <Select
        aria-label="切换学习空间"
        value={subject?.id ?? ""}
        onChange={(event) => setSubjectId(event.target.value)}
        className="h-9 text-[13px]"
      >
        {subjects.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </Select>
    </label>
  );
}

export function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const location = useLocation();
  const { subject } = useActiveSubject();

  const current = NAV.find((item) =>
    item.end ? location.pathname === item.to : location.pathname.startsWith(item.to),
  );

  return (
    <div className="min-h-screen bg-paper">
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-30 hidden flex-col border-r border-line bg-paper-soft/70 px-3 py-4 backdrop-blur transition-[width] duration-200 md:flex",
          collapsed ? "w-[76px]" : "w-[236px]",
        )}
      >
        <div className="flex items-center justify-between px-1">
          <Brand collapsed={collapsed} />
          <button
            type="button"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "展开侧边栏" : "收起侧边栏"}
            className="rounded p-1 text-muted transition-colors hover:bg-paper-deep hover:text-ink"
          >
            {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
        </div>

        {!collapsed ? (
          <div className="mt-5">
            <SubjectPicker />
          </div>
        ) : null}

        <nav className="mt-5 flex-1 space-y-0.5" aria-label="主导航">
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "group flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13.5px] transition-colors",
                    collapsed && "justify-center px-0",
                    isActive
                      ? "bg-ink text-paper-soft"
                      : "text-ink-soft hover:bg-paper-deep hover:text-ink",
                  )
                }
                title={collapsed ? item.label : undefined}
              >
                <Icon size={16} strokeWidth={1.8} />
                {!collapsed ? <span>{item.label}</span> : null}
              </NavLink>
            );
          })}
        </nav>

        <div className="mt-4 space-y-2">
          {!collapsed ? <ProviderPill /> : null}
          {!collapsed ? (
            <p className="px-1 text-[11px] leading-relaxed text-muted">
              资料 → 出卷 → 判分 → 训练
              <span className="mx-1 text-line-strong">·</span>
              闭环学习
            </p>
          ) : null}
        </div>
      </aside>

      {/* mobile header */}
      <header className="sticky top-0 z-30 border-b border-line bg-paper/95 backdrop-blur md:hidden">
        <div className="flex items-center justify-between px-4 py-2.5">
          <Brand collapsed={false} />
          <SubjectPicker compact />
        </div>
        <nav className="flex gap-1 overflow-x-auto px-3 pb-2" aria-label="移动端导航">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  "whitespace-nowrap rounded-pill px-3 py-1 text-[12.5px]",
                  isActive ? "bg-ink text-paper-soft" : "text-ink-soft",
                )
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
      </header>

      <main className={cn("transition-[padding] duration-200", collapsed ? "md:pl-[76px]" : "md:pl-[236px]")}>
        <div className="mx-auto w-full max-w-[1180px] px-5 py-7 md:px-9 md:py-10">
          <div className="mb-6 hidden items-center gap-2 text-[12px] text-muted md:flex">
            <span>学习空间</span>
            <ChevronRight size={12} />
            <span className="text-ink-soft">{subject?.name ?? "—"}</span>
            <ChevronRight size={12} />
            <span className="text-ink">{current?.label ?? "详情"}</span>
          </div>
          <Outlet />
        </div>
      </main>
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  icon,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div className="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow ? (
          <p className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-[0.18em] text-muted">
            {icon}
            {eyebrow}
          </p>
        ) : null}
        <h1 className="font-serif-cn text-[26px] leading-tight tracking-tight text-ink md:text-[30px]">
          {title}
        </h1>
        {description ? (
          <p className="mt-2 max-w-2xl text-[13.5px] leading-relaxed text-ink-soft">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function SectionTitle({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-3 flex items-end justify-between gap-3">
      <div>
        <h2 className="font-serif-cn text-[16px] text-ink">{title}</h2>
        {description ? <p className="mt-0.5 text-[12.5px] text-muted">{description}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function EmptyHint({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-card border border-dashed border-line px-5 py-10 text-center text-[13px] text-muted">
      {children}
    </div>
  );
}
