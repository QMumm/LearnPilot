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
import { useEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";

import { useOverview, useSettings } from "../api/queries";
import { useActiveSubject } from "../lib/subject";
import { cn } from "../lib/utils";
import { Select, Skeleton } from "./ui";

const SIDEBAR_STORAGE_KEY = "learnpilot.sidebarCollapsed";

const NAV = [
  { to: "/", label: "总览", icon: LayoutDashboard, end: true },
  { to: "/materials", label: "资料库", icon: Library, end: false },
  { to: "/exams", label: "试卷", icon: FileText, end: false },
  { to: "/reviews", label: "错题本", icon: BookOpen, end: false },
  { to: "/weakness", label: "薄弱点", icon: Target, end: false },
  { to: "/training", label: "专项训练", icon: Dumbbell, end: false },
  { to: "/settings", label: "设置", icon: SettingsIcon, end: false },
];

const TOP_LEVEL_PATHS = new Set(NAV.map((item) => item.to));

function isNavActive(item: (typeof NAV)[number], pathname: string): boolean {
  if (item.end) return pathname === item.to;
  if (item.to === "/exams" && pathname.startsWith("/attempts/")) return true;
  return pathname.startsWith(item.to);
}

function Brand({ collapsed }: { collapsed: boolean }) {
  return (
    <div className={cn("flex items-center gap-2.5", collapsed && "justify-center")}>
      <span className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-ink text-paper-soft shadow-[0_6px_14px_-8px_rgba(25,40,62,0.55)]">
        <Brain size={18} strokeWidth={1.7} />
        <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-paper-soft bg-accent" />
      </span>
      {!collapsed ? (
        <span className="min-w-0 leading-tight">
          <span className="block font-serif-cn text-[17px] tracking-tight text-ink">LearnPilot</span>
          <span className="block text-[10.5px] tracking-[0.14em] text-muted">AI 学习驾驶舱</span>
        </span>
      ) : null}
    </div>
  );
}

function ProviderPill({ collapsed }: { collapsed: boolean }) {
  const { data, isLoading } = useSettings();
  if (isLoading) return <Skeleton className={collapsed ? "mx-auto h-8 w-8 rounded-lg" : "h-9 w-full"} />;
  const offline = data?.offline ?? true;
  if (collapsed) {
    return (
      <NavLink
        to="/settings"
        title={`AI 状态：${data?.provider_label ?? "未知"}`}
        aria-label={`AI 状态：${data?.provider_label ?? "未知"}`}
        className="mx-auto flex h-9 w-9 items-center justify-center rounded-lg border border-line bg-paper-soft text-ink-soft transition-colors hover:border-line-strong"
      >
        <span className="relative">
          {offline ? <WifiOff size={14} /> : <Sparkles size={14} className="text-accent" />}
          <span
            className={cn(
              "absolute -right-1 -top-1 h-2 w-2 rounded-full border border-paper-soft",
              offline ? "bg-gold" : "bg-jade",
            )}
          />
        </span>
      </NavLink>
    );
  }
  return (
    <NavLink
      to="/settings"
      className="flex items-center justify-between gap-2 rounded-lg border border-line bg-paper-soft px-2.5 py-2 transition-colors hover:border-line-strong hover:bg-white"
    >
      <span className="flex min-w-0 items-center gap-1.5 truncate text-[12px] text-ink-soft">
        {offline ? <WifiOff size={13} className="shrink-0" /> : <Sparkles size={13} className="shrink-0 text-accent" />}
        <span className="truncate">{data?.provider_label ?? "未知"}</span>
      </span>
      <span className={cn("h-2 w-2 shrink-0 rounded-full", offline ? "bg-gold" : "bg-jade")} />
    </NavLink>
  );
}

function SubjectPicker({ compact = false }: { compact?: boolean }) {
  const { subjects, subject, setSubjectId } = useActiveSubject();
  if (subjects.length === 0) return null;
  if (compact) {
    return (
      <div className="flex items-center gap-1.5">
        <span
          className="h-2.5 w-2.5 shrink-0 rounded-full"
          style={{ backgroundColor: subject?.color ?? "#2B6A58" }}
          aria-hidden="true"
        />
        <Select
          aria-label="切换学习空间"
          value={subject?.id ?? ""}
          onChange={(event) => setSubjectId(event.target.value)}
          className="h-8 w-auto max-w-[9.5rem] text-[12px]"
        >
          {subjects.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
      </div>
    );
  }
  return (
    <label className="block">
      <span className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium tracking-[0.14em] text-muted">
        <span
          className="h-2 w-2 rounded-full"
          style={{ backgroundColor: subject?.color ?? "#2B6A58" }}
          aria-hidden="true"
        />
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
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const location = useLocation();
  const { subject } = useActiveSubject();
  const overview = useOverview(subject?.id, Boolean(subject?.id));
  const dueCount = overview.data?.due_review_count ?? 0;
  const mobileNavRef = useRef<HTMLElement>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_STORAGE_KEY, collapsed ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
  }, [collapsed]);

  useEffect(() => {
    const activeLink = mobileNavRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    activeLink?.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
  }, [location.pathname]);

  const current = NAV.find((item) => isNavActive(item, location.pathname));
  const showShellBreadcrumb = TOP_LEVEL_PATHS.has(location.pathname);

  return (
    <div className="min-h-dvh bg-paper">
      <a className="skip-link print:hidden" href="#main-content">
        跳到主要内容
      </a>
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-30 hidden flex-col border-r border-line bg-paper-soft/85 px-3 py-4 backdrop-blur-md transition-[width] duration-200 md:flex print:hidden",
          collapsed ? "w-[76px]" : "w-[240px]",
        )}
      >
        <div
          className={cn(
            "flex items-center px-1",
            collapsed ? "flex-col gap-2" : "justify-between",
          )}
        >
          <Brand collapsed={collapsed} />
          <button
            type="button"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "展开侧边栏" : "收起侧边栏"}
            title={collapsed ? "展开侧边栏" : "收起侧边栏"}
            className="flex h-7 w-7 items-center justify-center rounded-md text-muted transition-colors hover:bg-paper-deep hover:text-ink"
          >
            {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
        </div>

        {!collapsed ? (
          <div className="mt-5">
            <SubjectPicker />
          </div>
        ) : subject ? (
          <div className="mt-4 flex justify-center">
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              title={`当前空间：${subject.name}（点击展开切换）`}
              aria-label={`当前学习空间：${subject.name}，点击展开切换`}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-paper text-[12px] font-medium text-ink transition-colors hover:border-line-strong hover:bg-paper-deep"
            >
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: subject.color }}
                aria-hidden="true"
              />
            </button>
          </div>
        ) : null}

        <nav className="mt-5 flex-1 space-y-1" aria-label="主导航">
          {NAV.map((item) => {
            const Icon = item.icon;
            const badge = item.to === "/reviews" && dueCount > 0 ? dueCount : 0;
            const active = isNavActive(item, location.pathname);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                aria-label={item.label}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "group relative flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13.5px] font-medium transition-[background-color,color,box-shadow] duration-150",
                  collapsed && "justify-center px-0",
                  active
                    ? "bg-ink text-paper-soft shadow-[0_6px_16px_-10px_rgba(25,40,62,0.75)]"
                    : "text-ink-soft hover:bg-paper-deep/80 hover:text-ink",
                )}
                title={collapsed ? (badge > 0 ? `${item.label}（${badge} 题到期）` : item.label) : undefined}
              >
                <Icon size={16} strokeWidth={1.8} className="shrink-0" aria-hidden="true" />
                {!collapsed ? <span className="min-w-0 flex-1 truncate">{item.label}</span> : null}
                {badge > 0 ? (
                  collapsed ? (
                    <span
                      aria-hidden="true"
                      className="absolute right-2 top-1.5 h-2 w-2 rounded-full bg-accent ring-2 ring-paper-soft"
                    />
                  ) : (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "num rounded-pill px-1.5 py-0.5 text-[10.5px] leading-none",
                        active
                          ? "bg-accent text-paper-soft"
                          : "bg-accent-soft text-accent",
                      )}
                    >
                      {badge > 99 ? "99+" : badge}
                    </span>
                  )
                ) : null}
              </NavLink>
            );
          })}
        </nav>

        <div className="mt-4 space-y-2 border-t border-line/70 pt-3">
          <ProviderPill collapsed={collapsed} />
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
      <header className="sticky top-0 z-30 border-b border-line bg-paper/95 pt-[env(safe-area-inset-top)] backdrop-blur-md md:hidden print:hidden">
        <div className="flex items-center justify-between gap-3 px-4 py-2.5">
          <Brand collapsed={false} />
          <SubjectPicker compact />
        </div>
        <nav
          ref={mobileNavRef}
          className="mobile-nav-scroll flex gap-1 overflow-x-auto px-3 pb-2.5"
          aria-label="移动端导航"
        >
          {NAV.map((item) => {
            const badge = item.to === "/reviews" && dueCount > 0 ? dueCount : 0;
            const active = isNavActive(item, location.pathname);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                aria-label={item.label}
                aria-current={active ? "page" : undefined}
                data-active={active ? "true" : undefined}
                className={cn(
                  "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-[12px] font-medium transition-colors",
                  active
                    ? "bg-ink text-paper-soft shadow-[0_2px_6px_rgba(25,40,62,0.18)]"
                    : "text-ink-soft hover:bg-paper-deep hover:text-ink",
                )}
              >
                <item.icon size={14} strokeWidth={1.8} aria-hidden="true" />
                <span>{item.label}</span>
                {badge > 0 ? (
                  <span
                    aria-hidden="true"
                    className={cn(
                      "num rounded-pill px-1.5 py-0.5 text-[10px] leading-none",
                      active ? "bg-accent text-paper-soft" : "bg-accent-soft text-accent",
                    )}
                  >
                    {badge > 99 ? "99+" : badge}
                  </span>
                ) : null}
              </NavLink>
            );
          })}
        </nav>
      </header>

      <main
        id="main-content"
        tabIndex={-1}
        className={cn(
          "transition-none md:transition-[padding] md:duration-200 print:!pl-0",
          collapsed ? "md:pl-[76px]" : "md:pl-[240px]",
        )}
      >
        <div className="mx-auto w-full max-w-[1200px] px-4 py-6 sm:px-6 md:px-9 md:py-9">
          {showShellBreadcrumb ? (
            <div className="mb-5 hidden items-center gap-2 text-[12px] text-muted md:flex">
              <span>学习空间</span>
              <ChevronRight size={12} aria-hidden="true" />
              <span className="inline-flex items-center gap-1.5 text-ink-soft">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: subject?.color ?? "#2B6A58" }}
                  aria-hidden="true"
                />
                {subject?.name ?? "—"}
              </span>
              <ChevronRight size={12} aria-hidden="true" />
              <span className="font-medium text-ink">{current?.label ?? "详情"}</span>
            </div>
          ) : null}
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
    <div className="mb-7 flex flex-wrap items-end justify-between gap-4 border-b border-line/70 pb-5">
      <div className="min-w-0">
        {eyebrow ? (
          <p className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-[0.18em] text-muted">
            {icon}
            {eyebrow}
          </p>
        ) : null}
        <h1 className="break-words font-serif-cn text-[26px] leading-[1.2] tracking-tight text-ink md:text-[31px]">
          {title}
        </h1>
        {description ? (
          <p className="mt-2 max-w-[65ch] text-[13.5px] leading-relaxed text-ink-soft">{description}</p>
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
    <div className="mb-3.5 flex items-end justify-between gap-3">
      <div className="min-w-0">
        <h2 className="font-serif-cn text-[16.5px] text-ink">{title}</h2>
        {description ? <p className="mt-0.5 text-[12.5px] text-muted">{description}</p> : null}
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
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
