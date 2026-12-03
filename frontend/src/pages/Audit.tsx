import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import type { AuditEntry, AuditPage } from "../lib/types";
import { fmtClock, fmtDate, fmtMs, fmtUsd, prettyJson } from "../lib/format";
import { Badge, statusTone } from "../components/Badge";
import { Button } from "../components/Button";
import { Field, Input, Select } from "../components/Field";
import { Modal } from "../components/Modal";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";

const ACTIONS = [
  "",
  "chat.completions",
  "embeddings",
  "keys.created",
  "keys.updated",
  "keys.rotated",
  "keys.revoked",
  "policies.created",
  "policies.updated",
  "policies.deleted",
  "registry.sync",
  "hitl.created",
  "hitl.approved",
  "hitl.rejected",
  "security.injection_blocked",
  "quota.exceeded",
  "gateway.blocked",
  "copilot.chat",
];
const STATUSES = ["", "success", "blocked", "error", "cancelled", "policy", "partial"];
const HOURS = [
  { value: "", label: "all time" },
  { value: "1", label: "1h" },
  { value: "24", label: "24h" },
  { value: "168", label: "7d" },
  { value: "720", label: "30d" },
];
const PAGE_SIZE = 25;

export default function AuditPage() {
  const [page, setPage] = useState<AuditPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [filters, setFilters] = useState({ action: "", status: "", hours: "24", search: "", tenant: "" });
  const [selected, setSelected] = useState<AuditEntry | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.listAudit({
        limit: PAGE_SIZE,
        offset,
        action: filters.action || undefined,
        status: filters.status || undefined,
        hours: filters.hours ? Number(filters.hours) : undefined,
        search: filters.search || undefined,
        tenant: filters.tenant || undefined,
      });
      setPage(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load audit log");
    } finally {
      setLoading(false);
    }
  }, [offset, filters]);

  useEffect(() => {
    void load();
  }, [load]);

  function setFilter<K extends keyof typeof filters>(key: K, value: string) {
    setOffset(0);
    setFilters((current) => ({ ...current, [key]: value }));
  }

  const total = page?.total ?? 0;
  const shownFrom = total === 0 ? 0 : offset + 1;
  const shownTo = Math.min(offset + PAGE_SIZE, total);

  return (
    <div className="space-y-4">
      <Panel>
        <PanelHead title="Audit ledger" subtitle="append-only · every gateway decision, key change, policy edit, copilot action" />
        <div className="grid grid-cols-1 gap-3 border-b border-stroke p-4 sm:grid-cols-2 xl:grid-cols-5">
          <Field label="Search">
            <div className="relative">
              <Icon.Search width={13} height={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint" />
              <Input className="pl-8" value={filters.search} onChange={(e) => setFilter("search", e.target.value)} placeholder="model, resource, request id…" />
            </div>
          </Field>
          <Field label="Action">
            <Select value={filters.action} onChange={(e) => setFilter("action", e.target.value)}>
              {ACTIONS.map((value) => (
                <option key={value} value={value}>{value || "all actions"}</option>
              ))}
            </Select>
          </Field>
          <Field label="Status">
            <Select value={filters.status} onChange={(e) => setFilter("status", e.target.value)}>
              {STATUSES.map((value) => (
                <option key={value} value={value}>{value || "all statuses"}</option>
              ))}
            </Select>
          </Field>
          <Field label="Window">
            <Select value={filters.hours} onChange={(e) => setFilter("hours", e.target.value)}>
              {HOURS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </Select>
          </Field>
          <Field label="Tenant">
            <Input value={filters.tenant} onChange={(e) => setFilter("tenant", e.target.value)} placeholder="tenant name…" />
          </Field>
        </div>

        {loading ? (
          <LoadingBlock label="Reading ledger…" />
        ) : error ? (
          <ErrorBlock message={error} onRetry={() => void load()} />
        ) : !page || page.items.length === 0 ? (
          <EmptyState title="No matching entries" hint="Adjust filters or generate traffic." />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="table min-w-[1050px]">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Action</th>
                    <th>Tenant</th>
                    <th>Provider / Model</th>
                    <th>Status</th>
                    <th className="text-right">Tokens</th>
                    <th className="text-right">Cost</th>
                    <th className="text-right">Latency</th>
                    <th className="text-right">Risk</th>
                  </tr>
                </thead>
                <tbody>
                  {page.items.map((entry) => (
                    <tr key={entry.id} onClick={() => setSelected(entry)} className="cursor-pointer">
                      <td className="whitespace-nowrap font-mono text-xs text-faint">{fmtClock(entry.created_at)}</td>
                      <td className="font-mono text-xs text-ink">{entry.action}</td>
                      <td className="max-w-[130px] truncate text-xs text-muted">{entry.tenant_name ?? "—"}</td>
                      <td className="max-w-[200px] truncate font-mono text-xs text-muted">
                        {entry.provider ? `${entry.provider}/` : ""}
                        {entry.model ?? "—"}
                      </td>
                      <td><Badge tone={statusTone(entry.status)}>{entry.status}</Badge></td>
                      <td className="text-right font-mono text-xs text-muted">{entry.prompt_tokens + entry.completion_tokens}</td>
                      <td className="text-right font-mono text-xs text-ink">{entry.cost_usd > 0 ? fmtUsd(entry.cost_usd, 4) : "—"}</td>
                      <td className="text-right font-mono text-xs text-muted">{fmtMs(entry.latency_ms)}</td>
                      <td className="text-right">
                        <span className={`font-mono text-xs ${entry.risk_score >= 0.6 ? "text-danger" : entry.risk_score > 0 ? "text-amber" : "text-faint"}`}>
                          {entry.risk_score.toFixed(2)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-stroke px-4 py-3 text-xs text-muted">
              <span className="font-mono text-[11px]">
                {shownFrom}–{shownTo} of {total}
              </span>
              <div className="flex gap-2">
                <Button size="sm" variant="quiet" disabled={offset === 0} onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}>
                  Previous
                </Button>
                <Button size="sm" variant="quiet" disabled={shownTo >= total} onClick={() => setOffset((value) => value + PAGE_SIZE)}>
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </Panel>

      <Modal
        open={selected !== null}
        title={selected?.action ?? ""}
        subtitle={selected ? fmtDate(selected.created_at) : undefined}
        onClose={() => setSelected(null)}
        widthClass="max-w-2xl"
      >
        {selected && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              <Meta label="Request id" value={selected.request_id} />
              <Meta label="Status" value={selected.status} />
              <Meta label="Tenant" value={selected.tenant_name ?? "—"} />
              <Meta label="Provider" value={selected.provider ?? "—"} />
              <Meta label="Model" value={selected.model ?? "—"} />
              <Meta label="IP" value={selected.ip_address ?? "—"} />
              <Meta label="Prompt tokens" value={String(selected.prompt_tokens)} />
              <Meta label="Completion tokens" value={String(selected.completion_tokens)} />
              <Meta label="Cost" value={fmtUsd(selected.cost_usd, 6)} />
              <Meta label="Latency" value={fmtMs(selected.latency_ms)} />
              <Meta label="Risk score" value={selected.risk_score.toFixed(3)} />
              <Meta label="Resource" value={selected.resource ?? "—"} />
            </div>
            <div>
              <p className="panel-title mb-1.5">Detail</p>
              <pre className="max-h-72 overflow-auto rounded-lg border border-stroke bg-abyss/70 p-3 font-mono text-[11px] leading-relaxed text-muted">
                {prettyJson(selected.detail)}
              </pre>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-stroke bg-abyss/60 p-2">
      <p className="text-[10px] uppercase tracking-wider text-faint">{label}</p>
      <p className="mt-0.5 truncate font-mono text-ink" title={value}>{value}</p>
    </div>
  );
}
