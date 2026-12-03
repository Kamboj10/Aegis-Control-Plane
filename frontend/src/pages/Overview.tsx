import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { DashboardOverview } from "../lib/types";
import { fmtBytes, fmtCompact, fmtMs, fmtPercent, fmtUsd, timeAgo } from "../lib/format";
import { AreaChart, BarList, Gauge, SplitBar, Sparkline } from "../components/Charts";
import { Badge, StatusDot, statusTone } from "../components/Badge";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { KpiCard } from "../components/KpiCard";
import { Button } from "../components/Button";
import { Icon } from "../components/icons";

export default function OverviewPage() {
  const [data, setData] = useState<DashboardOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const navigate = useNavigate();

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    else setRefreshing(true);
    setError(null);
    try {
      const overview = await api.overview();
      setData(overview);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), 15000);
    return () => window.clearInterval(timer);
  }, [load]);

  const timeseries = useMemo(() => {
    if (!data) return [];
    return data.timeseries.map((point) => ({
      label: point.bucket.slice(11, 16),
      value: point.requests,
    }));
  }, [data]);

  const errorSeries = useMemo(() => {
    if (!data) return [];
    return data.timeseries.map((point) => ({
      label: point.bucket.slice(11, 16),
      value: point.errors,
    }));
  }, [data]);

  const tokenSeries = useMemo(() => {
    if (!data) return [];
    return data.timeseries.map((point) => ({
      label: point.bucket.slice(11, 16),
      value: point.tokens,
    }));
  }, [data]);

  if (loading && !data) return <LoadingBlock label="Initializing telemetry stream…" />;
  if (error && !data) return <ErrorBlock message={error} onRetry={() => void load()} />;
  if (!data) return null;

  const hw = data.hardware ?? {};
  const errorRate = data.requests_24h > 0 ? (data.errors_24h / data.requests_24h) * 100 : 0;

  return (
    <div className="space-y-5">
      {/* ------------------------------------------------------------ header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-ink">System overview</h2>
          <p className="text-xs text-faint">
            Live gateway telemetry · last 24h · updated {timeAgo(data.generated_at)} · auto-refresh 15s
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => void load(true)} loading={refreshing}>
            <Icon.Refresh width={14} height={14} /> Refresh
          </Button>
          <Button size="sm" variant="primary" onClick={() => navigate("/copilot")}>
            <Icon.Copilot width={14} height={14} /> Open Copilot
          </Button>
        </div>
      </div>

      {/* --------------------------------------------------------------- KPIs */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        <KpiCard
          label="Requests 24h"
          value={fmtCompact(data.requests_24h)}
          tone="signal"
          icon={<Icon.Bolt width={15} height={15} />}
          sub={`${fmtPercent(errorRate)} error rate`}
          spark={<Sparkline values={data.timeseries.map((p) => p.requests)} />}
        />
        <KpiCard
          label="Cost 24h"
          value={fmtUsd(data.cost_24h_usd, 2)}
          tone="lime"
          sub={`${fmtCompact(data.tokens_24h)} tokens`}
          spark={<Sparkline values={data.timeseries.map((p) => p.cost_usd)} color="#a3e635" />}
        />
        <KpiCard
          label="Avg latency"
          value={fmtMs(data.avg_latency_ms)}
          tone="default"
          sub="gateway + provider"
          spark={<Sparkline values={data.timeseries.map((p) => p.requests).reverse()} color="#a78bfa" />}
        />
        <KpiCard
          label="Blocked"
          value={fmtCompact(data.blocked_24h)}
          tone={data.blocked_24h > 0 ? "danger" : "default"}
          icon={<Icon.Shield width={15} height={15} />}
          sub="injection · quota · policy"
        />
        <KpiCard
          label="Approvals"
          value={fmtCompact(data.pending_approvals)}
          tone={data.pending_approvals > 0 ? "amber" : "default"}
          icon={<Icon.Approvals width={15} height={15} />}
          sub={data.pending_approvals > 0 ? "awaiting admin" : "queue clear"}
        />
        <KpiCard
          label="Gateway keys"
          value={`${data.active_keys}/${data.total_keys}`}
          sub={`${fmtCompact(data.catalog_models)} catalog models`}
          icon={<Icon.Key width={15} height={15} />}
        />
      </div>

      {/* ------------------------------------------------------------ charts */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Panel className="xl:col-span-2">
          <PanelHead title="Traffic" subtitle="requests vs errors · 12 buckets × 2h" />
          <div className="p-4">
            <AreaChart
              points={timeseries}
              secondary={errorSeries}
              secondaryLabel="errors"
              label="gateway traffic"
              height={210}
              formatValue={(v) => fmtCompact(Math.round(v))}
            />
          </div>
        </Panel>

        <Panel>
          <PanelHead title="Providers" subtitle="health · latency · models" />
          <div className="divide-y divide-stroke/60">
            {data.providers.length === 0 && <EmptyState title="No provider data" hint="Health checks run every few seconds." />}
            {data.providers.map((provider) => (
              <div key={provider.name} className="flex items-center justify-between gap-3 px-4 py-3">
                <div className="flex items-center gap-2.5">
                  <StatusDot active={provider.healthy} />
                  <div>
                    <p className="text-sm font-medium text-ink">{provider.name}</p>
                    <p className="text-[11px] text-faint">
                      {provider.models} models · {provider.enabled ? "enabled" : "disabled"}
                    </p>
                  </div>
                </div>
                <div className="text-right">
                  <Badge tone={provider.healthy ? "success" : "danger"}>{provider.healthy ? "healthy" : "degraded"}</Badge>
                  <p className="mt-1 font-mono text-[11px] text-faint">
                    {provider.latency_ms !== null ? fmtMs(provider.latency_ms) : "—"}
                  </p>
                  {provider.detail && <p className="mt-0.5 max-w-[180px] truncate text-[10px] text-faint">{provider.detail}</p>}
                </div>
              </div>
            ))}
          </div>
          <SplitBar
            left={data.local_requests_24h}
            right={data.cloud_requests_24h}
            leftLabel="local"
            rightLabel="cloud"
          />
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Panel>
          <PanelHead title="Tokens" subtitle="12 buckets × 2h" />
          <div className="p-4">
            <AreaChart points={tokenSeries} label="tokens" height={150} color="#a78bfa" formatValue={(v) => fmtCompact(Math.round(v))} />
          </div>
        </Panel>

        <Panel>
          <PanelHead title="Top models" subtitle="by requests · 24h" />
          <BarList
            items={data.top_models.map((m) => ({ label: m.model, value: m.requests, hint: fmtUsd(m.cost_usd, 4) }))}
            formatValue={(v) => fmtCompact(v)}
          />
        </Panel>

        <Panel>
          <PanelHead title="Host hardware" subtitle="live sample" />
          <div className="grid gap-4 p-4">
            <Gauge percent={hw.cpu?.percent ?? 0} label="CPU" caption={`${hw.cpu?.cores_logical ?? 0} logical cores`} />
            <Gauge
              percent={hw.memory?.percent ?? 0}
              label="Memory"
              caption={hw.memory ? `${fmtBytes(hw.memory.used)} / ${fmtBytes(hw.memory.total)}` : "—"}
            />
            <Gauge
              percent={hw.disk?.percent ?? 0}
              label="Disk"
              caption={hw.disk ? `${fmtBytes(hw.disk.free)} free` : "—"}
            />
          </div>
        </Panel>
      </div>

      {/* -------------------------------------------------------- recent feed */}
      <Panel>
        <PanelHead
          title="Recent activity"
          subtitle="audit ledger tail"
          actions={
            <Button size="sm" variant="quiet" onClick={() => navigate("/audit")}>
              View ledger <Icon.Audit width={13} height={13} />
            </Button>
          }
        />
        <div className="max-h-[340px] overflow-y-auto">
          <table className="table">
            <thead className="sticky top-0 bg-panel">
              <tr>
                <th>Time</th>
                <th>Action</th>
                <th>Tenant</th>
                <th>Target</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {data.recent_audit.length === 0 && (
                <tr>
                  <td colSpan={5}>
                    <EmptyState title="No audit events yet" />
                  </td>
                </tr>
              )}
              {data.recent_audit.map((entry) => (
                <tr key={entry.id}>
                  <td className="whitespace-nowrap font-mono text-xs text-faint">{timeAgo(entry.created_at)}</td>
                  <td className="font-mono text-xs text-ink">{entry.action}</td>
                  <td className="max-w-[140px] truncate text-xs text-muted">{entry.tenant_name ?? "—"}</td>
                  <td className="max-w-[220px] truncate text-xs text-faint">
                    {entry.provider ? `${entry.provider}/` : ""}
                    {entry.model ?? entry.resource ?? "—"}
                  </td>
                  <td>
                    <Badge tone={statusTone(entry.status)}>{entry.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
