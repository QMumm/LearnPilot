import { useId } from "react";

import { cn } from "../lib/utils";

// ── score ring ──────────────────────────────────────────────
export function ScoreRing({
  score,
  max,
  size = 148,
  label = "得分",
  tone,
}: {
  score: number;
  max: number;
  size?: number;
  label?: string;
  tone?: "jade" | "gold" | "danger" | "ink";
}) {
  const ratio = max > 0 ? Math.max(0, Math.min(1, score / max)) : 0;
  const stroke = Math.max(8, Math.round(size * 0.075));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const resolvedTone = tone ?? (ratio >= 0.8 ? "jade" : ratio >= 0.6 ? "gold" : "danger");
  const colors: Record<string, string> = {
    jade: "#2F6C5B",
    gold: "#B98523",
    danger: "#B4442F",
    ink: "#1B2A41",
  };

  return (
    <div className="relative inline-flex items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden="true">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="#EFEAE0"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={colors[resolvedTone]}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={`${circumference * ratio} ${circumference}`}
          className="transition-[stroke-dasharray] duration-700 ease-out"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="num font-serif-cn text-[30px] leading-none text-ink">
          {Number.isInteger(score) ? score : score.toFixed(1)}
        </span>
        <span className="num mt-1 text-[11px] text-muted">
          / {Number.isInteger(max) ? max : max.toFixed(1)} {label}
        </span>
      </div>
    </div>
  );
}

// ── mastery bar ─────────────────────────────────────────────
export function MasteryBar({
  score,
  showValue = true,
  className,
  height = 7,
}: {
  score: number;
  showValue?: boolean;
  className?: string;
  height?: number;
}) {
  const value = Math.max(0, Math.min(100, score));
  const color =
    value >= 80 ? "bg-jade" : value >= 60 ? "bg-gold" : value > 0 ? "bg-danger" : "bg-line-strong";
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <div
        className="relative w-full overflow-hidden rounded-pill bg-paper-deep"
        style={{ height }}
        role="progressbar"
        aria-valuenow={Math.round(value)}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cn("h-full rounded-pill transition-[width] duration-500", color)}
          style={{ width: `${value}%` }}
        />
      </div>
      {showValue ? (
        <span className="num w-9 shrink-0 text-right text-[12px] text-ink-soft">
          {value <= 0 ? "—" : Math.round(value)}
        </span>
      ) : null}
    </div>
  );
}

// ── sparkline ───────────────────────────────────────────────
export function Sparkline({
  points,
  width = 96,
  height = 26,
  tone = "#2F6C5B",
}: {
  points: { s: number }[];
  width?: number;
  height?: number;
  tone?: string;
}) {
  const gradientId = useId().replace(/:/g, "");
  if (!points || points.length < 2) {
    return <span className="text-[11px] text-muted">数据不足</span>;
  }
  const values = points.map((point) => point.s);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, 100);
  const stepX = width / (values.length - 1);
  const coords = values.map((value, index) => {
    const x = index * stepX;
    const y = height - ((value - min) / Math.max(1, max - min)) * (height - 4) - 2;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const line = `M ${coords.join(" L ")}`;
  const area = `${line} L ${width},${height} L 0,${height} Z`;

  return (
    <svg width={width} height={height} aria-hidden="true" className="overflow-visible">
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={tone} stopOpacity="0.18" />
          <stop offset="100%" stopColor={tone} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradientId})`} />
      <path d={line} fill="none" stroke={tone} strokeWidth="1.6" strokeLinecap="round" />
      <circle
        cx={width}
        cy={Number(coords[coords.length - 1].split(",")[1])}
        r="2.2"
        fill={tone}
      />
    </svg>
  );
}

// ── horizontal bar list ─────────────────────────────────────
export function BarList({
  items,
  max,
  tone = "ink",
  valueFormatter,
}: {
  items: { label: string; value: number; hint?: string }[];
  max?: number;
  tone?: "ink" | "jade" | "gold" | "danger" | "accent";
  valueFormatter?: (value: number) => string;
}) {
  const peak = Math.max(1, max ?? Math.max(...items.map((item) => item.value), 1));
  const colors: Record<string, string> = {
    ink: "bg-ink",
    jade: "bg-jade",
    gold: "bg-gold",
    danger: "bg-danger",
    accent: "bg-accent",
  };
  return (
    <ul className="space-y-2.5">
      {items.map((item) => (
        <li key={item.label} className="grid grid-cols-[7.5rem_1fr_auto] items-center gap-3">
          <span className="truncate text-[12.5px] text-ink-soft" title={item.label}>
            {item.label}
          </span>
          <span className="h-1.5 w-full overflow-hidden rounded-pill bg-paper-deep">
            <span
              className={cn("block h-full rounded-pill", colors[tone])}
              style={{ width: `${(item.value / peak) * 100}%` }}
            />
          </span>
          <span className="num w-10 text-right text-[12px] text-muted">
            {valueFormatter ? valueFormatter(item.value) : item.value}
          </span>
        </li>
      ))}
    </ul>
  );
}

// ── coverage gauge (thin arc) ───────────────────────────────
export function CoverageMeter({
  measured,
  total,
}: {
  measured: number;
  total: number;
}) {
  const ratio = total > 0 ? measured / total : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <span className="text-[12px] text-muted">画像覆盖</span>
        <span className="num text-[12px] text-ink-soft">
          {measured}/{total}
        </span>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-pill bg-paper-deep">
        <div
          className="h-full rounded-pill bg-ink transition-[width] duration-500"
          style={{ width: `${Math.max(2, ratio * 100)}%` }}
        />
      </div>
    </div>
  );
}
