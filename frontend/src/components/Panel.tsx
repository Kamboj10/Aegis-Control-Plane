import type { ReactNode } from "react";

export function Panel({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>{children}</section>;
}

export function PanelHead({
  title,
  subtitle,
  actions,
  icon,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div className="panel-head">
      <div className="flex min-w-0 items-center gap-2.5">
        {icon && <span className="text-signal">{icon}</span>}
        <div className="min-w-0">
          <h2 className="panel-title">{title}</h2>
          {subtitle && <p className="mt-0.5 truncate text-[11px] text-faint">{subtitle}</p>}
        </div>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({ title, hint, icon }: { title: string; hint?: string; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      {icon ?? (
        <svg width="30" height="30" viewBox="0 0 24 24" fill="none" className="text-faint">
          <path d="M4 4h16v16H4z" stroke="currentColor" strokeWidth="1.4" opacity="0.4" />
          <path d="M8 9h8M8 13h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      )}
      <p className="text-sm font-medium text-muted">{title}</p>
      {hint && <p className="max-w-md text-xs text-faint">{hint}</p>}
    </div>
  );
}

export function LoadingBlock({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2.5 px-6 py-12 text-sm text-muted">
      <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-stroke border-t-signal" />
      {label}
    </div>
  );
}

export function ErrorBlock({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="m-4 rounded-lg border border-danger/30 bg-danger/5 px-4 py-3 text-sm">
      <p className="font-medium text-danger">Something went wrong</p>
      <p className="mt-1 break-words text-xs text-muted">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className="btn-ghost mt-3 px-3 py-1.5 text-xs">
          Retry
        </button>
      )}
    </div>
  );
}
