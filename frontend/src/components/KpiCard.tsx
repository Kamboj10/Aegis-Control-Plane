import type { ReactNode } from "react";

export function KpiCard({
  label,
  value,
  sub,
  icon,
  tone = "default",
  spark,
}: {
  label: string;
  value: string;
  sub?: ReactNode;
  icon?: ReactNode;
  tone?: "default" | "signal" | "lime" | "amber" | "danger" | "violet";
  spark?: ReactNode;
}) {
  const toneText =
    tone === "signal"
      ? "text-signal"
      : tone === "lime"
        ? "text-lime"
        : tone === "amber"
          ? "text-amber"
          : tone === "danger"
            ? "text-danger"
            : tone === "violet"
              ? "text-violet"
              : "text-ink";
  return (
    <div className="panel group relative overflow-hidden p-4 transition-colors hover:border-stroke-bright">
      <div className="flex items-start justify-between gap-3">
        <p className="panel-title">{label}</p>
        {icon && <span className="text-faint transition-colors group-hover:text-signal">{icon}</span>}
      </div>
      <div className="mt-2 flex items-end justify-between gap-3">
        <div className="min-w-0">
          <p className={`kpi-value truncate ${toneText}`}>{value}</p>
          {sub && <div className="mt-1 text-[11px] leading-snug text-faint">{sub}</div>}
        </div>
        {spark}
      </div>
    </div>
  );
}
