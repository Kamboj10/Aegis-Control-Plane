import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "info" | "success" | "warning" | "danger" | "violet";

const TONE_CLASS: Record<BadgeTone, string> = {
  neutral: "border-stroke bg-raised/70 text-muted",
  info: "border-signal/30 bg-signal/10 text-signal",
  success: "border-lime/30 bg-lime/10 text-lime",
  warning: "border-amber/35 bg-amber/10 text-amber",
  danger: "border-danger/35 bg-danger/10 text-danger",
  violet: "border-violet/35 bg-violet/10 text-violet",
};

export function Badge({
  tone = "neutral",
  children,
  className = "",
}: {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
}) {
  return <span className={`badge ${TONE_CLASS[tone]} ${className}`}>{children}</span>;
}

export function StatusDot({ active, tone }: { active?: boolean; tone?: "success" | "danger" | "warning" | "info" }) {
  const resolved = tone ?? (active ? "success" : "danger");
  const color =
    resolved === "success"
      ? "bg-lime shadow-[0_0_8px_rgba(163,230,53,0.8)]"
      : resolved === "warning"
        ? "bg-amber shadow-[0_0_8px_rgba(251,191,36,0.8)]"
        : resolved === "info"
          ? "bg-signal shadow-[0_0_8px_rgba(34,211,238,0.8)]"
          : "bg-danger shadow-[0_0_8px_rgba(248,113,113,0.8)]";
  return <span className={`inline-block h-2 w-2 rounded-full ${color} animate-pulse-dot`} />;
}

// ------------------------------------------------------------------ tones
export function riskTone(risk: string): BadgeTone {
  switch (risk) {
    case "critical":
      return "danger";
    case "high":
      return "warning";
    case "medium":
      return "info";
    default:
      return "success";
  }
}

export function statusTone(status: string): BadgeTone {
  switch (status) {
    case "success":
    case "approved":
    case "healthy":
      return "success";
    case "blocked":
    case "error":
    case "rejected":
    case "denied":
    case "cancelled":
    case "expired":
      return "danger";
    case "pending":
    case "pending_approval":
    case "degraded":
    case "partial":
    case "policy":
      return "warning";
    case "planned":
      return "violet";
    default:
      return "neutral";
  }
}

export function roleTone(role: string): BadgeTone {
  switch (role) {
    case "admin":
      return "danger";
    case "operator":
      return "warning";
    case "auditor":
      return "violet";
    default:
      return "neutral";
  }
}
