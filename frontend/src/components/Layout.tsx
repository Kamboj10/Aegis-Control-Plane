import { useCallback, useEffect, useState, type ComponentType } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "./useAuth";
import { Icon } from "./icons";
import { Badge } from "./Badge";

interface NavItem {
  to: string;
  label: string;
  icon: ComponentType<{ width?: number; height?: number; className?: string }>;
  hint?: string;
}

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: Icon.Overview },
  { to: "/keys", label: "Gateway Keys", icon: Icon.Key },
  { to: "/registry", label: "Model Registry", icon: Icon.Registry },
  { to: "/policies", label: "Routing Policies", icon: Icon.Policy },
  { to: "/copilot", label: "AI Copilot", icon: Icon.Copilot },
  { to: "/approvals", label: "Approvals", icon: Icon.Approvals },
  { to: "/audit", label: "Audit Ledger", icon: Icon.Audit },
  { to: "/history", label: "History", icon: Icon.Audit },
  { to: "/telemetry", label: "Telemetry", icon: Icon.Telemetry },
  { to: "/system", label: "System", icon: Icon.System },
];

export function AppLayout() {
  const { session, role, logout, canAudit } = useAuth();
  const location = useLocation();
  const [pendingApprovals, setPendingApprovals] = useState(0);
  const [mobileOpen, setMobileOpen] = useState(false);

  const refreshPending = useCallback(async () => {
    if (!canAudit) return;
    try {
      const tickets = await api.listTickets("pending", 200);
      setPendingApprovals(tickets.length);
    } catch {
      // silently ignore; badge is best-effort
    }
  }, [canAudit]);

  useEffect(() => {
    void refreshPending();
    const timer = window.setInterval(() => void refreshPending(), 20000);
    return () => window.clearInterval(timer);
  }, [refreshPending, location.pathname]);

  const current = NAV.find((item) => item.to === location.pathname) ?? NAV[0];

  return (
    <div className="flex min-h-full">
      {/* ------------------------------------------------------------ sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-[248px] flex-col border-r border-stroke bg-abyss/95 backdrop-blur transition-transform
          lg:static lg:translate-x-0 ${mobileOpen ? "translate-x-0" : "-translate-x-full"}`}
      >
        <div className="flex items-center gap-2.5 border-b border-stroke px-5 py-4">
          <LogoMark />
          <div className="min-w-0">
            <p className="font-semibold tracking-tight text-ink">Aegis-CP</p>
            <p className="text-[10px] uppercase tracking-[0.22em] text-signal">Mission Control</p>
          </div>
        </div>

        <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 py-4" aria-label="Primary">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) =>
                `group flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors
                 ${isActive ? "bg-signal/10 text-signal" : "text-muted hover:bg-raised hover:text-ink"}`
              }
            >
              {({ isActive }) => (
                <>
                  <span className={isActive ? "text-signal" : "text-faint group-hover:text-muted"}>
                    {(() => { const ItemIcon = item.icon; return <ItemIcon />; })()}
                  </span>
                  <span className="flex-1 truncate">{item.label}</span>
                  {item.label === "Approvals" && pendingApprovals > 0 && (
                    <Badge tone="warning" className="px-1.5 py-0">
                      {pendingApprovals}
                    </Badge>
                  )}
                  {isActive && <span className="h-1.5 w-1.5 rounded-full bg-signal shadow-glow-sm" />}
                </>
              )}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-stroke px-4 py-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate text-xs font-medium text-ink">{session?.name ?? "unknown"}</p>
              <p className="truncate font-mono text-[10px] text-faint">{session?.key_prefix ?? ""}</p>
            </div>
            <Badge tone="neutral" className="capitalize">{role ?? "viewer"}</Badge>
          </div>
          <button
            type="button"
            onClick={logout}
            className="btn-ghost mt-3 w-full justify-start px-3 py-1.5 text-xs text-muted"
          >
            <Icon.Logout width={15} height={15} />
            Sign out
          </button>
        </div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-30 bg-black/60 lg:hidden" onClick={() => setMobileOpen(false)} aria-hidden />
      )}

      {/* --------------------------------------------------------------- main */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex items-center justify-between gap-3 border-b border-stroke bg-void/85 px-5 py-3 backdrop-blur">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              className="rounded-lg border border-stroke p-1.5 text-muted hover:text-ink lg:hidden"
              onClick={() => setMobileOpen((open) => !open)}
              aria-label="Toggle navigation"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
                <path d="M4 6h16M4 12h16M4 18h16" strokeLinecap="round" />
              </svg>
            </button>
            <div className="min-w-0">
              <h1 className="truncate text-[15px] font-semibold text-ink">{current.label}</h1>
              <p className="hidden truncate text-[11px] text-faint sm:block">Aegis Control Plane · local-first gateway</p>
            </div>
          </div>
          <div className="flex items-center gap-2.5">
            <SystemPulse />
            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className="hidden items-center gap-1.5 rounded-lg border border-stroke px-2.5 py-1.5 text-xs text-muted transition-colors hover:border-stroke-bright hover:text-ink sm:inline-flex"
            >
              API Docs
            </a>
          </div>
        </header>

        <main className="min-w-0 flex-1 px-4 py-5 sm:px-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

function LogoMark() {
  return (
    <div className="relative grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-lg border border-signal/30 bg-signal/10">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
        <path d="M12 2 4 6v6c0 4.4 3.4 7.9 8 10 4.6-2.1 8-5.6 8-10V6z" stroke="#22d3ee" strokeWidth="1.6" />
        <circle cx="12" cy="11" r="2.6" fill="#22d3ee" />
      </svg>
      <span className="pointer-events-none absolute inset-0 overflow-hidden rounded-lg opacity-50">
        <span className="absolute inset-x-0 -top-1/2 h-1/3 animate-scan bg-gradient-to-b from-transparent via-signal/30 to-transparent" />
      </span>
    </div>
  );
}

function SystemPulse() {
  const [health, setHealth] = useState<{ ollama_healthy: boolean; cloud_enabled: boolean; database: boolean } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const info = await api.health();
        if (!cancelled) setHealth(info);
      } catch {
        if (!cancelled) setHealth(null);
      }
    };
    void load();
    const timer = window.setInterval(load, 30000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const localOk = health?.ollama_healthy ?? false;
  const dbOk = health?.database ?? false;

  return (
    <div className="hidden items-center gap-2 rounded-lg border border-stroke bg-panel/60 px-2.5 py-1.5 text-[11px] md:flex">
      <span className="inline-flex items-center gap-1.5">
        <span className={`h-1.5 w-1.5 rounded-full ${localOk ? "bg-lime" : "bg-danger"}`} />
        <span className="text-muted">Ollama</span>
      </span>
      <span className="text-faint">·</span>
      <span className="inline-flex items-center gap-1.5">
        <span className={`h-1.5 w-1.5 rounded-full ${health?.cloud_enabled ? "bg-signal" : "bg-faint"}`} />
        <span className="text-muted">Cloud {health?.cloud_enabled ? "on" : "off"}</span>
      </span>
      <span className="text-faint">·</span>
      <span className="inline-flex items-center gap-1.5">
        <span className={`h-1.5 w-1.5 rounded-full ${dbOk ? "bg-lime" : "bg-danger"}`} />
        <span className="text-muted">DB</span>
      </span>
    </div>
  );
}

