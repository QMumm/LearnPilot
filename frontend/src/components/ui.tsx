import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";

import { cn } from "../lib/utils";

// ── button ──────────────────────────────────────────────────
type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "quiet";
type ButtonSize = "sm" | "md" | "lg";

const BUTTON_VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-ink text-paper-soft border border-ink hover:bg-[#233754] shadow-[inset_0_1px_0_rgba(255,255,255,0.14),0_2px_6px_-2px_rgba(25,40,62,0.35)]",
  secondary:
    "bg-paper-soft text-ink border border-line-strong hover:border-ink/40 hover:bg-white shadow-[0_1px_2px_rgba(25,40,62,0.04)]",
  ghost:
    "bg-transparent text-ink-soft border border-transparent hover:bg-paper-deep hover:text-ink",
  danger:
    "bg-danger-soft text-danger border border-danger/25 hover:bg-danger hover:text-white",
  quiet:
    "bg-paper-deep text-ink-soft border border-transparent hover:bg-line/70 hover:text-ink",
};

const BUTTON_SIZES: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-[13px] gap-1.5",
  md: "h-10 px-4 text-sm gap-2",
  lg: "h-12 px-6 text-[15px] gap-2.5",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: ReactNode;
}

export function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  icon,
  className,
  children,
  disabled,
  ...rest
}: ButtonProps) {
  return (
    <button
      type="button"
      disabled={disabled || loading}
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center whitespace-nowrap rounded-lg font-medium transition-[transform,background-color,border-color,color,box-shadow] duration-150 enabled:hover:-translate-y-px enabled:active:translate-y-0 enabled:active:scale-[0.985]",
        "disabled:cursor-not-allowed disabled:opacity-50",
        BUTTON_VARIANTS[variant],
        BUTTON_SIZES[size],
        className,
      )}
      {...rest}
    >
      {loading ? <Spinner size={14} /> : icon}
      {children}
    </button>
  );
}

export function IconButton({
  label,
  children,
  className,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-transparent text-muted transition-[transform,background-color,border-color,color] duration-150 hover:border-line hover:bg-paper-deep hover:text-ink active:scale-95 disabled:opacity-45",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

// ── inputs ──────────────────────────────────────────────────
export function Input({
  className,
  ...rest
}: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "h-10 w-full rounded-md border border-line-strong bg-paper-soft px-3 text-sm text-ink transition-[border-color,background-color,box-shadow] duration-150",
        "placeholder:text-muted hover:border-ink/25 focus:border-accent/60 focus:bg-white focus:outline-none focus:ring-2 focus:ring-accent/25",
        "disabled:cursor-not-allowed disabled:bg-paper-deep disabled:text-muted",
        className,
      )}
      {...rest}
    />
  );
}

export function Textarea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "w-full resize-y rounded-md border border-line-strong bg-paper-soft px-3 py-2.5 text-sm leading-relaxed text-ink transition-[border-color,background-color,box-shadow] duration-150",
        "placeholder:text-muted focus:border-accent/60 focus:bg-white focus:outline-none focus:ring-2 focus:ring-accent/25",
        className,
      )}
      {...rest}
    />
  );
}

export function Select({
  className,
  children,
  ...rest
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "h-10 w-full appearance-none rounded-md border border-line-strong bg-paper-soft px-3 pr-8 text-sm text-ink transition-[border-color,background-color,box-shadow] duration-150",
        "hover:border-ink/25 focus:border-accent/60 focus:bg-white focus:outline-none focus:ring-2 focus:ring-accent/25",
        "bg-[url('data:image/svg+xml;charset=utf-8,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%2212%22 height=%2212%22 viewBox=%220 0 12 12%22%3E%3Cpath d=%22M2.5 4.5L6 8l3.5-3.5%22 fill=%22none%22 stroke=%22%2358677a%22 stroke-width=%221.4%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22/%3E%3C/svg%3E')] bg-[position:right_0.7rem_center] bg-no-repeat",
        className,
      )}
      {...rest}
    >
      {children}
    </select>
  );
}

export function Field({
  label,
  hint,
  error,
  children,
  className,
  as = "label",
}: {
  label: string;
  hint?: string;
  error?: string;
  children: ReactNode;
  className?: string;
  as?: "label" | "div";
}) {
  const Tag = as;
  return (
    <Tag
      role={as === "div" ? "group" : undefined}
      aria-label={as === "div" ? label : undefined}
      className={cn("block space-y-1.5", className)}
    >
      <span className="flex items-baseline justify-between gap-2">
        <span className="text-[13px] font-medium text-ink">{label}</span>
        {hint ? <span className="text-[12px] text-muted">{hint}</span> : null}
      </span>
      {children}
      {error ? <span className="block text-[12px] text-danger">{error}</span> : null}
    </Tag>
  );
}

// ── badge & cards ───────────────────────────────────────────
type Tone = "neutral" | "accent" | "jade" | "gold" | "danger" | "ink";

const TONES: Record<Tone, string> = {
  neutral: "bg-paper-deep text-ink-soft border-line",
  accent: "bg-accent-soft text-accent border-accent/20",
  jade: "bg-jade-soft text-jade border-jade/20",
  gold: "bg-gold-soft text-gold border-gold/25",
  danger: "bg-danger-soft text-danger border-danger/20",
  ink: "bg-ink text-paper-soft border-ink",
};

export function Badge({
  tone = "neutral",
  className,
  children,
}: {
  tone?: Tone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-pill border px-2 py-0.5 text-[12px] font-medium leading-5",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Card({
  className,
  children,
  as: Tag = "div",
}: {
  className?: string;
  children: ReactNode;
  as?: "div" | "section" | "article" | "aside";
}) {
  return <Tag className={cn("paper-card", className)}>{children}</Tag>;
}

// ── progress / loading ──────────────────────────────────────
export function ProgressBar({
  value,
  tone = "ink",
  className,
  height = 6,
  label,
  indeterminate = false,
}: {
  value: number;
  tone?: "ink" | "jade" | "accent" | "gold" | "danger";
  className?: string;
  height?: number;
  label?: string;
  indeterminate?: boolean;
}) {
  const colors: Record<string, string> = {
    ink: "bg-ink",
    jade: "bg-jade",
    accent: "bg-accent",
    gold: "bg-gold",
    danger: "bg-danger",
  };
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div
      className={cn("w-full overflow-hidden rounded-pill bg-paper-deep/90 shadow-[inset_0_1px_2px_rgba(25,40,62,0.06)]", className)}
      style={{ height }}
      role="progressbar"
      aria-valuenow={indeterminate ? undefined : Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label}
    >
      <div
        className={cn(
          "h-full rounded-pill",
          colors[tone],
          indeterminate ? "progress-indeterminate" : "transition-[width] duration-500 ease-out",
        )}
        style={indeterminate ? undefined : { width: `${pct}%` }}
      />
    </div>
  );
}

export function Spinner({ size = 16, className }: { size?: number; className?: string }) {
  return (
    <svg
      className={cn("animate-spin", className)}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
      <path
        d="M21 12a9 9 0 0 0-9-9"
        stroke="currentColor"
        strokeWidth="3"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("skeleton rounded-md", className)} aria-hidden="true" />;
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center rounded-card border border-dashed border-line-strong/70 bg-paper/45 px-6 py-14 text-center",
        className,
      )}
    >
      {icon ? (
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-paper-soft text-ink-soft shadow-[0_6px_16px_-10px_rgba(25,40,62,0.28)]">
          {icon}
        </div>
      ) : null}
      <p className="font-serif-cn text-[17.5px] text-ink">{title}</p>
      {description ? (
        <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-muted">{description}</p>
      ) : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

export function ErrorNote({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-danger/25 bg-danger-soft/65 px-4 py-3">
      <div className="flex min-w-0 items-start gap-2.5">
        <CircleAlert size={16} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
        <p role="alert" className="min-w-0 break-words text-[13px] text-danger">{message}</p>
      </div>
      {onRetry ? (
        <Button size="sm" variant="secondary" className="min-h-11" onClick={onRetry}>
          重试
        </Button>
      ) : null}
    </div>
  );
}

// ── tabs / segmented ────────────────────────────────────────
export function Segmented<T extends string>({
  id,
  label,
  options,
  value,
  onChange,
  className,
  size = "md",
  panelId,
}: {
  id?: string;
  label: string;
  options: { value: T; label: string; hint?: string }[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
  size?: "sm" | "md";
  /** A linked content panel gives the control tab semantics; other uses are radio groups. */
  panelId?: string;
}) {
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const selectedIndex = Math.max(0, options.findIndex((option) => option.value === value));

  return (
    <div
      className={cn(
        "inline-flex flex-wrap items-center gap-1 rounded-md border border-line bg-paper-deep/60 p-1",
        className,
      )}
      role={panelId ? "tablist" : "radiogroup"}
      aria-label={label}
    >
      {options.map((option, index) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            id={id ? `${id}-${option.value}` : undefined}
            ref={(element) => { buttons.current[index] = element; }}
            type="button"
            role={panelId ? "tab" : "radio"}
            aria-selected={panelId ? active : undefined}
            aria-checked={panelId ? undefined : active}
            aria-controls={panelId}
            tabIndex={index === selectedIndex ? 0 : -1}
            title={option.hint}
            onClick={() => onChange(option.value)}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey) return;
              let nextIndex: number;
              switch (event.key) {
                case "ArrowRight":
                  nextIndex = (index + 1) % options.length;
                  break;
                case "ArrowLeft":
                  nextIndex = (index - 1 + options.length) % options.length;
                  break;
                case "ArrowDown":
                  if (panelId) return;
                  nextIndex = (index + 1) % options.length;
                  break;
                case "ArrowUp":
                  if (panelId) return;
                  nextIndex = (index - 1 + options.length) % options.length;
                  break;
                case "Home":
                  nextIndex = 0;
                  break;
                case "End":
                  nextIndex = options.length - 1;
                  break;
                default:
                  return;
              }
              event.preventDefault();
              buttons.current[nextIndex]?.focus();
              if (options[nextIndex].value !== value) onChange(options[nextIndex].value);
            }}
            className={cn(
              "min-h-11 rounded-[6px] font-medium transition-colors",
              size === "sm" ? "px-2.5 py-1 text-[12px]" : "px-3 py-1.5 text-[13px]",
              active
                ? "bg-paper-soft text-ink shadow-[0_1px_0_rgba(27,42,65,0.08)]"
                : "text-muted hover:text-ink",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

// ── modal ───────────────────────────────────────────────────
export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  width = "md",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  width?: "sm" | "md" | "lg";
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      // Escape belongs to the input method while the user is composing Chinese text.
      if (event.isComposing || event.keyCode === 229 || event.defaultPrevented) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab" && ref.current) {
        const focusable = Array.from(
          ref.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.tabIndex >= 0 && !el.matches(":disabled") && (el.offsetParent !== null || el === document.activeElement));
        if (focusable.length === 0) {
          event.preventDefault();
          ref.current.focus();
          return;
        }
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (event.shiftKey) {
          if (document.activeElement === first || document.activeElement === ref.current) {
            event.preventDefault();
            last.focus();
          }
        } else if (document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    // Parent forms pass inline close handlers; typing must not refocus the dialog.
    const previousFocus = document.activeElement as HTMLElement | null;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    ref.current?.focus();
    return () => {
      document.body.style.overflow = previous;
      if (previousFocus && document.contains(previousFocus)) {
        previousFocus.focus();
      }
    };
  }, [open]);

  if (!open) return null;

  const widths = { sm: "max-w-md", md: "max-w-2xl", lg: "max-w-4xl" };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-ink/40 px-4 py-8 backdrop-blur-[3px] fade-in sm:items-center sm:py-10">
      <div
        className="absolute inset-0"
        onClick={onClose}
        aria-hidden="true"
        role="presentation"
      />
      <div
        ref={ref}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={cn(
          "relative z-10 flex max-h-[calc(100dvh-4rem)] w-full flex-col overflow-hidden rounded-card border border-line bg-paper-soft shadow-[0_32px_90px_-36px_rgba(25,40,62,0.58)] rise-in",
          widths[width],
        )}
      >
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div>
            <h2 className="font-serif-cn text-[18px] leading-6 text-ink">{title}</h2>
            {description ? (
              <p className="mt-1 text-[13px] leading-relaxed text-muted">{description}</p>
            ) : null}
          </div>
          <IconButton label="关闭" onClick={onClose}>
            <X size={16} aria-hidden="true" />
          </IconButton>
        </header>
        <div className="overflow-y-auto px-6 py-5">{children}</div>
        {footer ? (
          <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-line bg-paper/50 px-6 py-3.5">
            {footer}
          </footer>
        ) : null}
      </div>
    </div>
  );
}

// ── toasts ──────────────────────────────────────────────────
type ToastTone = "success" | "error" | "info";
interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

interface ToastApi {
  push: (message: string, tone?: ToastTone) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const counter = useRef(0);

  const push = useCallback((message: string, tone: ToastTone = "info") => {
    counter.current += 1;
    const id = counter.current;
    setItems((current) => [...current, { id, message, tone }]);
    window.setTimeout(() => {
      setItems((current) => current.filter((item) => item.id !== id));
    }, 3800);
  }, []);

  const api = useMemo(() => ({ push }), [push]);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const tones: Record<ToastTone, string> = {
    success: "border-jade/30 bg-jade-soft text-jade",
    error: "border-danger/30 bg-danger-soft text-danger",
    info: "border-line-strong bg-paper-soft text-ink",
  };

  const icons: Record<ToastTone, ReactNode> = {
    success: <CheckCircle2 size={15} className="mt-0.5 shrink-0" aria-hidden="true" />,
    error: <CircleAlert size={15} className="mt-0.5 shrink-0" aria-hidden="true" />,
    info: <Info size={15} className="mt-0.5 shrink-0 text-muted" aria-hidden="true" />,
  };

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed bottom-4 left-4 right-4 z-[60] flex w-auto max-w-sm flex-col gap-2 sm:bottom-6 sm:left-auto sm:right-6 sm:w-full"
      >
        {items.map((item) => (
          <div
            key={item.id}
            role="status"
            className={cn(
              "pointer-events-auto flex items-start gap-2.5 rounded-card border px-3.5 py-3 text-[13px] shadow-[0_18px_42px_-22px_rgba(25,40,62,0.52)] rise-in",
              tones[item.tone],
            )}
          >
            {icons[item.tone]}
            <span className="min-w-0 flex-1 break-words leading-snug">{item.message}</span>
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              aria-label="关闭提示"
              className="-mr-1 -mt-0.5 shrink-0 rounded p-1 opacity-65 transition-opacity hover:opacity-100"
            >
              <X size={13} aria-hidden="true" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const context = useContext(ToastContext);
  if (!context) throw new Error("useToast must be used inside ToastProvider");
  return context;
}
