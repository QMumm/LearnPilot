import { Component, Suspense, useEffect, type ReactNode } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";

import { Button, Spinner } from "./ui";

function PageLoading() {
  return (
    <div role="status" className="flex min-h-48 items-center justify-center gap-2 text-sm text-muted">
      <Spinner />
      <span>正在加载页面…</span>
    </div>
  );
}

/** Keep page navigation predictable when moving between long learning views. */
function ScrollToTop() {
  const { pathname } = useLocation();

  useEffect(() => {
    // Preserve an explicit in-page anchor, but reset scroll for ordinary route changes.
    if (window.location.hash) return;
    window.scrollTo({ top: 0, left: 0, behavior: "auto" });
  }, [pathname]);

  return null;
}

function getRouteTitle(pathname: string): string {
  if (pathname === "/") return "总览";
  if (pathname === "/weekly") return "学习周报";
  if (pathname === "/materials") return "资料库";
  if (pathname.startsWith("/materials/")) return "资料详情";
  if (pathname === "/exams") return "自测卷";
  if (pathname === "/exams/new") return "生成试卷";
  if (pathname.startsWith("/exams/")) return "试卷详情";
  if (pathname.startsWith("/attempts/") && pathname.endsWith("/report")) return "作答报告";
  if (pathname.startsWith("/attempts/")) return "作答";
  if (pathname === "/weakness") return "薄弱点";
  if (pathname === "/reviews") return "错题本";
  if (pathname.startsWith("/reviews/")) return "间隔复习";
  if (pathname === "/training") return "专项训练";
  if (pathname.startsWith("/training/")) return "训练会话";
  if (pathname === "/settings") return "设置";
  return "页面不存在";
}

function RouteDocumentTitle() {
  const { pathname } = useLocation();

  useEffect(() => {
    const title = getRouteTitle(pathname);
    document.title = `${title} · LearnPilot AI`;
  }, [pathname]);

  return null;
}

class PageErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="rounded-card border border-line bg-paper-soft px-6 py-10 text-center">
        <h1 className="font-serif-cn text-xl text-ink">页面加载失败</h1>
        <p className="mt-2 text-sm text-muted">请检查网络后刷新页面重试，也可以从导航进入其他模块。</p>
        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          <Button onClick={() => window.location.reload()}>刷新页面</Button>
          <Link to="/" className="text-sm text-ink underline underline-offset-4">返回总览</Link>
        </div>
      </div>
    );
  }
}

/** Keep navigation usable while a route downloads, or when a stale chunk cannot load. */
export function RouteContent() {
  const { pathname } = useLocation();
  return (
    <PageErrorBoundary key={pathname}>
      <ScrollToTop />
      <RouteDocumentTitle />
      <Suspense fallback={<PageLoading />}>
        <Outlet />
      </Suspense>
    </PageErrorBoundary>
  );
}
