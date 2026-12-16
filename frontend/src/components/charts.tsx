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
  const gradId = useId().replace(/:/g, "");
  const ratio = max > 0 ? Math.max(0, Math.min(1, score / max)) : 0;
  const stroke = Math.max(8, Math.round(size * 0.072));
  const radius = (size - stroke) / 2 - 2;
  const innerRadius = radius - stroke * 0.88;
  const circumference = 2 * Math.PI * radius;
  const resolvedTone = tone ?? (ratio >= 0.8 ? "jade" : ratio >= 0.6 ? "gold" : "danger");
  const palettes: Record<string, [string, string]> = {
    jade: ["#2B6A58", "#428E76"],
    gold: ["#B47F1E", "#D2A03F"],
    danger: ["#B4422D", "#D45C42"],
    ink: ["#19283E", "#375072"],
  };
  const [startColor, endColor] = palettes[resolvedTone];
  const scoreSize = size >= 140 ? "text-[30px]" : size >= 120 ? "text-[26px]" : "text-[22px]";

  return (
    <div
      className="relative inline-flex items-center justify-center"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`${Number.isInteger(score) ? score : score.toFixed(1)} / ${Number.isInteger(max) ? max : max.toFixed(1)} ${label}`}
    >
      <svg width={size} height={size} className="-rotate-90" aria-hidden="true">
        <defs>
          <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor={startColor} />
            <stop offset="100%" stopColor={endColor} />
          </linearGradient>
        </defs>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="#ECE6DA"
          strokeWidth={stroke}
        />
        {innerRadius > 20 ? (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={innerRadius}
            fill="none"
            stroke="#E4DDD0"
            strokeWidth="1"
            strokeDasharray="2 4"
            opacity="0.7"
          />
        ) : null}
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={`url(#${gradId})`}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={`${circumference * ratio} ${circumference}`}
          className="transition-[stroke-dasharray] duration-700 ease-out"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className={cn("num font-serif-cn font-semibold leading-none text-ink", scoreSize)}>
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
  measured,
  showValue = true,
  className,
  height = 7,
}: {
  score: number;
  measured?: boolean;
  showValue?: boolean;
  className?: string;
  height?: number;
}) {
  const value = Math.max(0, Math.min(100, score));
  const isMeasured = measured ?? value > 0;
  const color =
    value >= 80 ? "bg-jade" : value >= 60 ? "bg-gold" : value > 0 ? "bg-danger" : "bg-line-strong";
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <div
        className="relative w-full overflow-hidden rounded-pill bg-paper-deep shadow-[inset_0_1px_1px_rgba(25,40,62,0.06)]"
        style={{ height }}
        role="progressbar"
        aria-label="掌握度进度"
        aria-valuenow={isMeasured ? Math.round(value) : 0}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cn("h-full rounded-pill transition-[width] duration-500 ease-out", color)}
          style={{ width: `${value}%` }}
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-[60%] w-px bg-paper-soft/75"
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-[80%] w-px bg-paper-soft/75"
        />
      </div>
      {showValue ? (
        <span
          className={cn(
            "num w-9 shrink-0 text-right text-[12px] font-medium",
            isMeasured && value < 60 ? "text-danger" : "text-ink-soft",
          )}
        >
          {isMeasured ? Math.round(value) : "—"}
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
  tone = "#2B6A58",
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
  const delta = Math.round(values[values.length - 1] - values[0]);
  const resolvedTone = delta < -5 ? "#B4422D" : delta > 5 ? "#2B6A58" : tone;
  const min = Math.min(...values, 0);
  const max = Math.max(...values, 100);
  const stepX = width / (values.length - 1);
  const coords = values.map((value, index) => {
    const x = index * stepX;
    const y = height - ((value - min) / Math.max(1, max - min)) * (height - 5) - 2.5;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const line = `M ${coords.join(" L ")}`;
  const area = `${line} L ${width},${height} L 0,${height} Z`;

  return (
    <svg
      width={width}
      height={height}
      role="img"
      aria-label={`掌握度趋势，最新 ${Math.round(values[values.length - 1])} 分`}
      className="overflow-visible"
    >
      <title>最近 {values.length} 次变化：{delta >= 0 ? `+${delta}` : delta} 分</title>
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={resolvedTone} stopOpacity="0.22" />
          <stop offset="100%" stopColor={resolvedTone} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradientId})`} />
      <path d={line} fill="none" stroke={resolvedTone} strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
      <circle
        cx={width}
        cy={Number(coords[coords.length - 1].split(",")[1])}
        r="2.5"
        fill={resolvedTone}
        stroke="#FFFEFB"
        strokeWidth="1"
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
        <li
          key={item.label}
          className="grid grid-cols-[5.5rem_minmax(0,1fr)_auto] items-center gap-2 sm:grid-cols-[7.5rem_minmax(0,1fr)_auto] sm:gap-3"
        >
          <span className="truncate text-[12.5px] text-ink-soft" title={item.label}>
            {item.label}
          </span>
          <span className="h-2 w-full overflow-hidden rounded-pill bg-paper-deep shadow-[inset_0_1px_1px_rgba(25,40,62,0.06)]">
            <span
              className={cn("block h-full rounded-pill transition-[width] duration-500 ease-out", colors[tone])}
              style={{ width: `${(item.value / peak) * 100}%` }}
            />
          </span>
          <span className="num w-10 text-right text-[12px] font-medium text-ink-soft">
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
  const ratio = total > 0 ? Math.min(1, measured / total) : 0;
  const pct = measured > 0 ? Math.max(4, ratio * 100) : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <span className="text-[12px] text-muted">画像覆盖</span>
        <span className="num text-[12px] font-medium text-ink-soft">
          {measured}/{total}
        </span>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-pill bg-paper-deep shadow-[inset_0_1px_1px_rgba(25,40,62,0.06)]">
        <div
          className="h-full rounded-pill bg-ink transition-[width] duration-500 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}
