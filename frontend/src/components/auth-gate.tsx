import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { api, ApiError, AUTH_EXPIRED_EVENT, setConfirmedIdentity } from "../api/client";
import type { AuthUser } from "../api/types";
import { AUTH_CHANNEL, AUTH_EPOCH_KEY, clearPrivateBrowserState, publishAuthChange, rememberIdentity } from "../lib/auth-session";
import { Button, Card, Field, Input, Spinner } from "./ui";

interface AuthContextValue {
  enabled: boolean;
  user: AuthUser | null;
  logout: () => Promise<void>;
  reloadSession: () => void;
}

const AuthContext = createContext<AuthContextValue>({ enabled: false, user: null, logout: async () => {}, reloadSession: () => {} });
export const useAuth = () => useContext(AuthContext);

type AuthState = { kind: "checking" } | { kind: "local" } | { kind: "authenticated"; user: AuthUser } |
  { kind: "login" } | { kind: "error"; message: string };

export function AuthGate({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [state, setState] = useState<AuthState>({ kind: "checking" });
  const [revision, setRevision] = useState(0);
  const transitioning = useRef(false);

  const clear = () => {
    setConfirmedIdentity(null);
    clearPrivateBrowserState();
    void queryClient.cancelQueries();
    queryClient.clear();
  };

  const reloadSession = () => {
    if (transitioning.current) return;
    transitioning.current = true;
    // The hard reload also discards in-flight callbacks and in-memory answers.
    setState({ kind: "checking" });
    clear();
    publishAuthChange();
    window.location.reload();
  };

  useEffect(() => {
    let active = true;
    async function check() {
      try {
        const status = await api.authStatus();
        if (!active) return;
        if (typeof status.enabled !== "boolean") throw new Error("登录服务返回了无效状态，请重试。");
        if (!status.enabled) { setConfirmedIdentity(null); setState({ kind: "local" }); return; }
        const user = await api.me();
        if (!active) return;
        if (!user.id || !user.username) throw new Error("登录信息无效，请重试。");
        rememberIdentity(user.id);
        setConfirmedIdentity(user.id);
        setState({ kind: "authenticated", user });
      } catch (error) {
        if (!active) return;
        if (error instanceof ApiError && error.status === 401) {
          clear();
          setState({ kind: "login" });
        } else setState({ kind: "error", message: (error as Error).message });
      }
    }
    void check();
    return () => { active = false; };
  }, [revision, queryClient]);

  useEffect(() => {
    if (state.kind !== "authenticated") return;
    let active = true;
    let checking = false;
    const recheck = () => {
      if (document.visibilityState === "hidden" || checking || transitioning.current) return;
      checking = true;
      void api.me().then((user) => {
        if (active && (user.id !== state.user.id || !user.is_active)) reloadSession();
      }).catch((error: unknown) => {
        if (active && error instanceof ApiError && error.status === 401) reloadSession();
        // A temporary network failure must preserve edits for the same account.
        // The server checks the identity header before any subsequent write.
      }).finally(() => { checking = false; });
    };
    window.addEventListener("focus", recheck);
    document.addEventListener("visibilitychange", recheck);
    return () => {
      active = false;
      window.removeEventListener("focus", recheck);
      document.removeEventListener("visibilitychange", recheck);
    };
  }, [state.kind === "authenticated" ? state.user.id : null]);

  useEffect(() => {
    if (state.kind === "local") return;
    const expired = () => reloadSession();
    const changed = () => {
      if (transitioning.current) return;
      transitioning.current = true;
      setState({ kind: "checking" });
      clear();
      window.location.reload();
    };
    const storage = (event: StorageEvent) => { if (event.key === AUTH_EPOCH_KEY) changed(); };
    // Restoring a frozen page must recheck its cookie, rather than displaying a
    // React tree that was cached before a logout or an account switch.
    const restored = (event: PageTransitionEvent) => { if (event.persisted) window.location.reload(); };
    const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(AUTH_CHANNEL) : undefined;
    if (channel) channel.onmessage = changed;
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    window.addEventListener("storage", storage);
    window.addEventListener("pageshow", restored);
    return () => {
      window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
      window.removeEventListener("storage", storage);
      window.removeEventListener("pageshow", restored);
      channel?.close();
    };
  }, [state.kind, queryClient]);

  if (state.kind === "checking") return <main className="grid min-h-dvh place-items-center bg-paper"><p role="status" className="flex items-center gap-2 text-sm text-muted"><Spinner /> 正在确认登录状态…</p></main>;
  if (state.kind === "error") return (
    <main className="grid min-h-dvh place-items-center bg-paper p-5"><Card className="w-full max-w-md p-6">
      <h1 className="text-xl font-medium text-ink">无法连接登录服务</h1>
      <p role="alert" className="my-4 break-words text-sm text-danger">{state.message}</p>
      <Button onClick={() => { setState({ kind: "checking" }); setRevision((value) => value + 1); }}>重试</Button>
    </Card></main>
  );
  if (state.kind === "login") return <LoginForm onLogin={reloadSession} />;

  const value: AuthContextValue = {
    enabled: state.kind === "authenticated",
    user: state.kind === "authenticated" ? state.user : null,
    reloadSession,
    logout: async () => { await api.logout(); reloadSession(); },
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

function LoginForm({ onLogin }: { onLogin: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending) return;
    setPending(true);
    setError("");
    try { await api.login({ username: username.trim(), password }); setPassword(""); onLogin(); }
    catch (failure) { setPassword(""); setError((failure as Error).message); setPending(false); }
  }
  return (
    <main className="grid min-h-dvh place-items-center bg-paper px-5 py-10">
      <Card className="w-full max-w-md p-7">
        <p className="mb-2 text-xs tracking-widest text-muted">LEARNPILOT AI</p>
        <h1 className="font-serif-cn text-2xl text-ink">登录学习驾驶舱</h1>
        <p className="mb-6 mt-2 text-sm text-ink-soft">使用管理员为你创建的账号登录。</p>
        <form onSubmit={(event) => void submit(event)} className="space-y-4">
          <Field label="用户名"><Input name="username" autoComplete="username" autoFocus required maxLength={64} value={username} disabled={pending} onChange={(event) => setUsername(event.target.value)} /></Field>
          <Field label="密码"><Input name="password" type="password" autoComplete="current-password" required maxLength={128} value={password} disabled={pending} onChange={(event) => setPassword(event.target.value)} /></Field>
          {error ? <p role="alert" className="break-words text-sm text-danger">{error}</p> : null}
          <Button type="submit" variant="primary" className="w-full" loading={pending}>登录</Button>
        </form>
      </Card>
    </main>
  );
}
