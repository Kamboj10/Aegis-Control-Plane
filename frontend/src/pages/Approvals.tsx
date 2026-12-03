import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { Ticket } from "../lib/types";
import { fmtDate, prettyJson, timeAgo } from "../lib/format";
import { Badge, riskTone, statusTone } from "../components/Badge";
import { Button } from "../components/Button";
import { Modal } from "../components/Modal";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";
import { useAuth } from "../components/useAuth";
import { useToast } from "../components/Toast";
import { CopyButton } from "../components/CopyButton";

const STATUS_TABS = ["pending", "approved", "rejected", "expired", "all"] as const;
type StatusTab = (typeof STATUS_TABS)[number];

function expiresIn(ticket: Ticket): string {
  const ms = new Date(ticket.expires_at.endsWith("Z") ? ticket.expires_at : `${ticket.expires_at}Z`).getTime() - Date.now();
  if (Number.isNaN(ms)) return "—";
  if (ms <= 0) return "expired";
  const minutes = Math.floor(ms / 60000);
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

export default function ApprovalsPage() {
  const { isAdmin } = useAuth();
  const { push } = useToast();
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [tab, setTab] = useState<StatusTab>("pending");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Ticket | null>(null);
  const [note, setNote] = useState("");
  const [deciding, setDeciding] = useState<"approve" | "reject" | null>(null);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const rows = await api.listTickets(tab === "all" ? undefined : tab, 200);
      setTickets(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load tickets");
    } finally {
      setLoading(false);
    }
  }, [tab]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => void load(true), 10000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, load]);

  const counts = useMemo(() => {
    const pending = tickets.filter((t) => t.status === "pending").length;
    return { shown: tickets.length, pending };
  }, [tickets]);

  async function decide(kind: "approve" | "reject") {
    if (!selected) return;
    setDeciding(kind);
    try {
      const result = kind === "approve" ? await api.approveTicket(selected.id, note || undefined) : await api.rejectTicket(selected.id, note || undefined);
      push({
        tone: kind === "approve" ? "success" : "warning",
        title: kind === "approve" ? "Ticket approved" : "Ticket rejected",
        message: result.title,
      });
      setSelected(result);
      setNote("");
      await load(true);
    } catch (err) {
      push({ tone: "error", title: "Decision failed", message: err instanceof ApiError ? err.detail : String(err) });
    } finally {
      setDeciding(null);
    }
  }

  async function purge() {
    try {
      const result = await api.purgeTickets();
      push({ tone: "info", title: "Purged", message: result.message });
      await load();
    } catch (err) {
      push({ tone: "error", title: "Purge failed", message: err instanceof Error ? err.message : String(err) });
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex rounded-lg border border-stroke bg-panel/60 p-0.5">
          {STATUS_TABS.map((value) => (
            <button
              key={value}
              type="button"
              onClick={() => setTab(value)}
              className={`rounded-md px-3 py-1.5 text-xs capitalize transition-colors ${tab === value ? "bg-signal/15 text-signal" : "text-muted hover:text-ink"}`}
            >
              {value}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" checked={autoRefresh} onChange={(e) => setAutoRefresh(e.target.checked)} className="accent-signal" />
            auto-refresh 10s
          </label>
          <Button size="sm" variant="quiet" onClick={() => void load()}>
            <Icon.Refresh width={14} height={14} /> Refresh
          </Button>
          {isAdmin && (
            <Button size="sm" variant="ghost" onClick={() => void purge()}>Purge expired</Button>
          )}
        </div>
      </div>

      <Panel>
        <PanelHead
          title="Human-in-the-loop approvals"
          subtitle={`${counts.shown} ticket(s) · ${counts.pending} pending · admins decide · secrets revealed after approval only`}
        />
        {loading ? (
          <LoadingBlock label="Loading tickets…" />
        ) : error ? (
          <ErrorBlock message={error} onRetry={() => void load()} />
        ) : tickets.length === 0 ? (
          <EmptyState
            title={`No ${tab === "all" ? "" : tab + " "}tickets`}
            hint="Privileged copilot tools and approval-required policies create tickets here."
          />
        ) : (
          <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2 xl:grid-cols-3">
            {tickets.map((ticket) => (
              <button
                key={ticket.id}
                type="button"
                onClick={() => {
                  setSelected(ticket);
                  setNote("");
                }}
                className={`group rounded-xl border p-4 text-left transition-colors hover:border-stroke-bright hover:bg-raised/40
                  ${ticket.status === "pending" ? "border-amber/25 bg-amber/[0.03]" : "border-stroke bg-abyss/40"}`}
              >
                <div className="flex items-start justify-between gap-2">
                  <Badge tone={statusTone(ticket.status)} className="capitalize">{ticket.status}</Badge>
                  <Badge tone={riskTone(ticket.risk_level)} className="capitalize">{ticket.risk_level}</Badge>
                </div>
                <p className="mt-2.5 line-clamp-2 text-sm font-medium text-ink">{ticket.title}</p>
                {ticket.summary && <p className="mt-1 line-clamp-2 text-xs text-muted">{ticket.summary}</p>}
                <div className="mt-3 flex items-center justify-between font-mono text-[10px] text-faint">
                  <span className="truncate">{ticket.action_type}</span>
                  <span>{ticket.status === "pending" ? `expires ${expiresIn(ticket)}` : timeAgo(ticket.decided_at ?? ticket.created_at)}</span>
                </div>
                <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-faint">
                  <span className="truncate">{ticket.tenant_name ?? "system"}</span>
                  <span className="text-signal opacity-0 transition-opacity group-hover:opacity-100">review →</span>
                </div>
              </button>
            ))}
          </div>
        )}
      </Panel>

      {/* ------------------------------------------------------------- detail */}
      <Modal
        open={selected !== null}
        title={selected?.title ?? ""}
        subtitle={selected ? `${selected.action_type} · ${selected.source} · ${selected.tenant_name ?? "system"}` : undefined}
        onClose={() => setSelected(null)}
        widthClass="max-w-2xl"
        footer={
          selected && isAdmin && selected.status === "pending" ? (
            <>
              <Button variant="quiet" onClick={() => setSelected(null)}>Close</Button>
              <Button variant="danger" loading={deciding === "reject"} disabled={deciding !== null} onClick={() => void decide("reject")}>
                Reject
              </Button>
              <Button variant="primary" loading={deciding === "approve"} disabled={deciding !== null} onClick={() => void decide("approve")}>
                <Icon.Check width={14} height={14} /> Approve & execute
              </Button>
            </>
          ) : (
            <Button variant="quiet" onClick={() => setSelected(null)}>Close</Button>
          )
        }
      >
        {selected && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={statusTone(selected.status)} className="capitalize">{selected.status}</Badge>
              <Badge tone={riskTone(selected.risk_level)} className="capitalize">{selected.risk_level}</Badge>
              <span className="font-mono text-[11px] text-faint">id {selected.id}</span>
            </div>
            {selected.summary && <p className="text-sm text-muted">{selected.summary}</p>}
            <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
              <Meta label="Created" value={fmtDate(selected.created_at)} />
              <Meta label="Expires" value={selected.status === "pending" ? expiresIn(selected) : fmtDate(selected.expires_at)} />
              <Meta label="Decided" value={selected.decided_at ? fmtDate(selected.decided_at) : "—"} />
              <Meta label="Decided by" value={selected.decided_by ?? "—"} />
            </div>

            <JsonBlock title="Requested action payload" value={selected.payload} />

            {selected.result && <JsonBlock title="Execution result (post-approval)" value={selected.result} secret />}
            {selected.error && (
              <div className="rounded-lg border border-danger/30 bg-danger/5 p-3 text-xs text-danger">{selected.error}</div>
            )}
            {selected.decision_note && (
              <div className="rounded-lg border border-stroke bg-abyss/60 p-3 text-xs text-muted">
                <span className="text-faint">Decision note:</span> {selected.decision_note}
              </div>
            )}

            {selected.status === "pending" && isAdmin && (
              <label className="block">
                <span className="field-label">Decision note (audited)</span>
                <textarea
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  rows={2}
                  maxLength={2000}
                  placeholder="Why are you approving / rejecting?"
                  className="input"
                />
              </label>
            )}
            {selected.status === "pending" && !isAdmin && (
              <p className="rounded-lg border border-stroke bg-abyss/50 p-3 text-xs text-faint">
                Only <span className="text-muted">admin</span> keys can decide tickets.
              </p>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
      <p className="text-faint">{label}</p>
      <p className="mt-0.5 truncate font-mono text-ink">{value}</p>
    </div>
  );
}

function JsonBlock({ title, value, secret }: { title: string; value: unknown; secret?: boolean }) {
  const text = prettyJson(value);
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between">
        <span className="panel-title">{title}</span>
        <CopyButton value={text} label="Copy JSON" className="px-2 py-1 text-[10px]" />
      </div>
      <pre
        className={`max-h-64 overflow-auto rounded-lg border p-3 font-mono text-[11px] leading-relaxed
          ${secret ? "border-lime/25 bg-lime/[0.03] text-lime/90" : "border-stroke bg-abyss/70 text-muted"}`}
      >
        {text}
      </pre>
    </div>
  );
}
