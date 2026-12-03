// Custom lightweight SVG charts — no charting dependency.

export interface ChartPoint {
  label: string;
  value: number;
}

interface AreaChartProps {
  points: ChartPoint[];
  secondary?: ChartPoint[];
  height?: number;
  color?: string;
  secondaryColor?: string;
  secondaryLabel?: string;
  label?: string;
  formatValue?: (value: number) => string;
  fill?: boolean;
}

function buildPath(values: number[], width: number, height: number, padY: number, max: number): { line: string; area: string } {
  if (values.length === 0) return { line: "", area: "" };
  const usable = height - padY * 2;
  const stepX = values.length > 1 ? width / (values.length - 1) : width;
  const coords = values.map((value, index) => {
    const x = values.length > 1 ? index * stepX : width / 2;
    const y = padY + usable - (max > 0 ? (value / max) * usable : 0);
    return [x, y] as const;
  });
  const line = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const base = padY + usable;
  const first = coords[0];
  const last = coords[coords.length - 1];
  const area = `${line} L${last[0].toFixed(1)},${base.toFixed(1)} L${first[0].toFixed(1)},${base.toFixed(1)} Z`;
  return { line, area };
}

export function AreaChart({
  points,
  secondary,
  height = 180,
  color = "#22d3ee",
  secondaryColor = "#f87171",
  secondaryLabel = "errors",
  label,
  formatValue = (value) => String(Math.round(value)),
  fill = true,
}: AreaChartProps) {
  const width = 640;
  const padY = 14;
  const max = Math.max(
    1,
    ...points.map((p) => p.value),
    ...(secondary ? secondary.map((p) => p.value) : []),
  );
  const primary = buildPath(points.map((p) => p.value), width, height, padY, max);
  const second = secondary ? buildPath(secondary.map((p) => p.value), width, height, padY, max) : null;

  if (points.length === 0) {
    return (
      <div className="flex items-center justify-center rounded-lg border border-dashed border-stroke" style={{ height }}>
        <span className="text-xs text-faint">No data in this window</span>
      </div>
    );
  }

  const gridLines = [0.25, 0.5, 0.75];
  const peak = points.reduce((best, p) => (p.value > best.value ? p : best), points[0]);
  const lastPoint = points[points.length - 1];
  const firstLabel = points[0].label;
  const lastLabel = lastPoint.label;

  return (
    <div className="w-full">
      <div className="mb-1.5 flex items-baseline justify-between gap-3">
        <div className="flex items-center gap-3 text-[11px]">
          {label && <span className="font-medium uppercase tracking-[0.14em] text-muted">{label}</span>}
          {secondary && (
            <span className="inline-flex items-center gap-1.5 text-faint">
              <span className="inline-block h-1.5 w-3 rounded-sm" style={{ background: secondaryColor }} />
              {secondaryLabel}
            </span>
          )}
        </div>
        <div className="font-mono text-[11px] text-faint">
          peak {formatValue(peak.value)} · last {formatValue(lastPoint.value)}
        </div>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" className="w-full" style={{ height }} role="img" aria-label={label ?? "chart"}>
        <defs>
          <linearGradient id={`grad-${label ?? "c"}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.32" />
            <stop offset="100%" stopColor={color} stopOpacity="0" />
          </linearGradient>
        </defs>
        {gridLines.map((g) => (
          <line
            key={g}
            x1="0"
            x2={width}
            y1={padY + (height - padY * 2) * (1 - g)}
            y2={padY + (height - padY * 2) * (1 - g)}
            stroke="#1a2b3f"
            strokeWidth="1"
            strokeDasharray="3 5"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        <line x1="0" x2={width} y1={height - padY} y2={height - padY} stroke="#1a2b3f" strokeWidth="1" vectorEffect="non-scaling-stroke" />
        {fill && <path d={primary.area} fill={`url(#grad-${label ?? "c"})`} />}
        <path d={primary.line} fill="none" stroke={color} strokeWidth="1.8" vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" />
        {second && (
          <path d={second.line} fill="none" stroke={secondaryColor} strokeWidth="1.4" vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" />
        )}
        {points.map((p, i) => (
          <circle key={`${p.label}-${i}`} cx={(points.length > 1 ? i * (width / (points.length - 1)) : width / 2)} cy={height - padY} r="0" fill={color}>
            <title>{`${p.label}: ${formatValue(p.value)}`}</title>
          </circle>
        ))}
      </svg>
      <div className="mt-1 flex justify-between font-mono text-[10px] text-faint">
        <span>{firstLabel}</span>
        <span>scale {formatValue(max)}</span>
        <span>{lastLabel}</span>
      </div>
    </div>
  );
}

export function Sparkline({ values, color = "#22d3ee", width = 120, height = 32 }: { values: number[]; color?: string; width?: number; height?: number }) {
  if (values.length < 2) return <div style={{ width, height }} />;
  const max = Math.max(1, ...values);
  const min = Math.min(0, ...values);
  const range = max - min || 1;
  const step = width / (values.length - 1);
  const d = values
    .map((value, index) => `${index === 0 ? "M" : "L"}${(index * step).toFixed(1)},${(height - ((value - min) / range) * height).toFixed(1)}`)
    .join(" ");
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="shrink-0">
      <path d={d} fill="none" stroke={color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Gauge({ percent, label, caption, color }: { percent: number; label: string; caption?: string; color?: string }) {
  const clamped = Math.max(0, Math.min(100, percent || 0));
  const radius = 38;
  const circumference = 2 * Math.PI * radius;
  const stroke = color ?? (clamped >= 85 ? "#f87171" : clamped >= 65 ? "#fbbf24" : "#22d3ee");
  return (
    <div className="flex items-center gap-4">
      <svg width="92" height="92" viewBox="0 0 92 92" className="shrink-0">
        <circle cx="46" cy="46" r={radius} fill="none" stroke="#1a2b3f" strokeWidth="8" />
        <circle
          cx="46"
          cy="46"
          r={radius}
          fill="none"
          stroke={stroke}
          strokeWidth="8"
          strokeLinecap="round"
          strokeDasharray={`${(clamped / 100) * circumference} ${circumference}`}
          transform="rotate(-90 46 46)"
          style={{ transition: "stroke-dasharray 600ms ease" }}
        />
        <text x="46" y="50" textAnchor="middle" className="font-mono" fontSize="16" fontWeight="600" fill="#e6f1ff">
          {Math.round(clamped)}%
        </text>
      </svg>
      <div className="min-w-0">
        <p className="text-xs font-medium uppercase tracking-[0.14em] text-muted">{label}</p>
        {caption && <p className="mt-1 font-mono text-xs text-faint">{caption}</p>}
      </div>
    </div>
  );
}

export function BarList({
  items,
  color = "#22d3ee",
  formatValue = (value: number) => String(Math.round(value)),
}: {
  items: Array<{ label: string; value: number; hint?: string }>;
  color?: string;
  formatValue?: (value: number) => string;
}) {
  const max = Math.max(1, ...items.map((item) => item.value));
  if (items.length === 0) return <p className="px-4 py-8 text-center text-xs text-faint">No data</p>;
  return (
    <div className="space-y-2.5 px-4 py-3">
      {items.map((item) => (
        <div key={item.label}>
          <div className="mb-1 flex items-baseline justify-between gap-3">
            <span className="truncate font-mono text-xs text-ink">{item.label}</span>
            <span className="shrink-0 font-mono text-xs text-muted">
              {formatValue(item.value)}
              {item.hint ? <span className="ml-2 text-faint">{item.hint}</span> : null}
            </span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-abyss">
            <div
              className="h-full rounded-full transition-all duration-500"
              style={{ width: `${(item.value / max) * 100}%`, background: color }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

export function SplitBar({ left, right, leftLabel, rightLabel }: { left: number; right: number; leftLabel: string; rightLabel: string }) {
  const total = left + right;
  const leftPct = total > 0 ? (left / total) * 100 : 0;
  return (
    <div className="px-4 py-3">
      <div className="mb-2 flex items-center justify-between text-[11px]">
        <span className="inline-flex items-center gap-1.5 text-signal">
          <span className="h-1.5 w-1.5 rounded-full bg-signal" /> {leftLabel} {left}
        </span>
        <span className="inline-flex items-center gap-1.5 text-violet">
          {rightLabel} {right} <span className="h-1.5 w-1.5 rounded-full bg-violet" />
        </span>
      </div>
      <div className="flex h-2 overflow-hidden rounded-full bg-abyss">
        <div className="bg-signal transition-all duration-500" style={{ width: `${leftPct}%` }} />
        <div className="bg-violet transition-all duration-500" style={{ width: `${100 - leftPct}%` }} />
      </div>
      <p className="mt-1.5 text-center font-mono text-[10px] text-faint">{total === 0 ? "no gateway traffic in 24h" : `${Math.round(leftPct)}% local · ${Math.round(100 - leftPct)}% cloud`}</p>
    </div>
  );
}
