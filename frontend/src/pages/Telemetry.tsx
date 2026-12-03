import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { HardwareSnapshot, TelemetrySnapshot } from "../lib/types";
import { fmtBytes, fmtMs, fmtNumber, fmtPercent } from "../lib/format";
import { Badge, StatusDot } from "../components/Badge";
import { Button } from "../components/Button";
import { AreaChart, BarList, Gauge } from "../components/Charts";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";

export default function TelemetryPage() {
  const [snapshot, setSnapshot] = useState<TelemetrySnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    else setRefreshing(true);
    setError(null);
    try {
      setSnapshot(await api.telemetrySnapshot());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load telemetry");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  const history = snapshot?.history ?? [];
  const cpuSeries = useMemo(
    () => history.map((point, index) => ({ label: shortLabel(point, index), value: point.cpu?.percent ?? 0 })),
    [history],
  );
  const memSeries = useMemo(
    () => history.map((point, index) => ({ label: shortLabel(point, index), value: point.memory?.percent ?? 0 })),
    [history],
  );

  if (loading && !snapshot) return <LoadingBlock label="Sampling hardware…" />;
  if (error && !snapshot) return <ErrorBlock message={error} onRetry={() => void load()} />;
  if (!snapshot) return null;

  const hw: HardwareSnapshot = snapshot.hardware ?? {};
  const perCore = hw.cpu?.per_core ?? [];
  const gpus = hw.gpu ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-ink">Live telemetry</h2>
          <p className="text-xs text-faint">
            hardware + provider health · {history.length} buffered samples · auto-refresh 5s ·{" "}
            {snapshot.cloud_enabled ? "cloud enabled" : "local-only mode"}
          </p>
        </div>
        <Button size="sm" variant="ghost" onClick={() => void load(true)} loading={refreshing}>
          <Icon.Refresh width={14} height={14} /> Refresh
        </Button>
      </div>

      {/* providers */}
      <Panel>
        <PanelHead title="Provider health" subtitle="refreshed in background · cached with TTL" />
        <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3">
          {snapshot.providers.length === 0 && <EmptyState title="No providers reporting" />}
          {snapshot.providers.map((provider) => (
            <div key={provider.name} className="rounded-lg border border-stroke bg-abyss/50 p-3.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <StatusDot active={provider.healthy} />
                  <span className="font-medium capitalize text-ink">{provider.name}</span>
                </div>
                <Badge tone={provider.healthy ? "success" : "danger"}>{provider.healthy ? "healthy" : "down"}</Badge>
              </div>
              <div className="mt-2.5 grid grid-cols-2 gap-2 font-mono text-[11px] text-faint">
                <span>latency {provider.latency_ms !== null ? fmtMs(provider.latency_ms) : "—"}</span>
                <span>models {provider.models}</span>
                <span>enabled {provider.enabled ? "yes" : "no"}</span>
                <span className="truncate" title={provider.detail ?? ""}>{provider.detail ?? "ok"}</span>
              </div>
            </div>
          ))}
        </div>
      </Panel>

      {/* gauges */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Panel className="p-4">
          <Gauge percent={hw.cpu?.percent ?? 0} label="CPU" caption={`${hw.cpu?.cores_physical ?? 0}P / ${hw.cpu?.cores_logical ?? 0}L cores`} />
        </Panel>
        <Panel className="p-4">
          <Gauge
            percent={hw.memory?.percent ?? 0}
            label="Memory"
            caption={hw.memory ? `${fmtBytes(hw.memory.used)} / ${fmtBytes(hw.memory.total)}` : "—"}
          />
        </Panel>
        <Panel className="p-4">
          <Gauge
            percent={hw.disk?.percent ?? 0}
            label="Disk"
            caption={hw.disk ? `${fmtBytes(hw.disk.used)} / ${fmtBytes(hw.disk.total)}` : "—"}
          />
        </Panel>
      </div>

      {/* charts */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Panel>
          <PanelHead title="CPU history" subtitle={`${cpuSeries.length} samples`} />
          <div className="p-4"><AreaChart points={cpuSeries} label="cpu %" height={170} color="#22d3ee" formatValue={(v) => v.toFixed(0) + "%"} /></div>
        </Panel>
        <Panel>
          <PanelHead title="Memory history" subtitle={`${memSeries.length} samples`} />
          <div className="p-4"><AreaChart points={memSeries} label="mem %" height={170} color="#a78bfa" formatValue={(v) => v.toFixed(0) + "%"} /></div>
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* per-core */}
        <Panel>
          <PanelHead title="Per-core CPU" subtitle={`${perCore.length} cores`} />
          {perCore.length === 0 ? (
            <EmptyState title="No core data" />
          ) : (
            <BarList
              items={perCore.map((value, index) => ({ label: `core ${index}`, value }))}
              formatValue={(v) => v.toFixed(0) + "%"}
              color="#22d3ee"
            />
          )}
        </Panel>

        {/* network + swap + process */}
        <Panel>
          <PanelHead title="Network & process" subtitle="rates + runtime" />
          <div className="grid grid-cols-2 gap-2.5 p-4 text-xs">
            <Metric label="recv / s" value={fmtBytes(hw.network?.recv_per_sec ?? 0) + "/s"} />
            <Metric label="sent / s" value={fmtBytes(hw.network?.sent_per_sec ?? 0) + "/s"} />
            <Metric label="recv total" value={fmtBytes(hw.network?.bytes_recv ?? 0)} />
            <Metric label="sent total" value={fmtBytes(hw.network?.bytes_sent ?? 0)} />
            <Metric label="swap" value={hw.swap ? `${fmtPercent(hw.swap.percent)} · ${fmtBytes(hw.swap.used)}` : "—"} />
            <Metric label="process rss" value={fmtBytes(hw.process?.rss_bytes ?? 0)} />
            <Metric label="threads" value={fmtNumber(hw.process?.threads ?? 0)} />
            <Metric label="pid" value={fmtNumber(hw.process?.pid ?? 0)} />
          </div>
          {hw.cpu?.load_avg && (
            <p className="border-t border-stroke px-4 py-2.5 font-mono text-[11px] text-faint">
              load avg {hw.cpu.load_avg.map((v) => v.toFixed(2)).join(" · ")}
            </p>
          )}
        </Panel>
      </div>

      {/* GPU */}
      <Panel>
        <PanelHead title="GPU" subtitle="nvidia-smi · optional" />
        {gpus.length === 0 ? (
          <EmptyState title="No GPU detected" hint="CPU-only operation is fully supported; local models run on CPU." />
        ) : (
          <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2">
            {gpus.map((gpu) => (
              <div key={gpu.name} className="rounded-lg border border-stroke bg-abyss/50 p-3.5">
                <p className="text-sm font-medium text-ink">{gpu.name}</p>
                <div className="mt-2.5 space-y-2">
                  <BarList
                    items={[
                      { label: "utilization", value: gpu.utilization_percent ?? 0 },
                      { label: "memory", value: gpu.memory_total_mb ? ((gpu.memory_used_mb ?? 0) / gpu.memory_total_mb) * 100 : 0 },
                    ]}
                    formatValue={(v) => v.toFixed(0) + "%"}
                  />
                </div>
                <div className="mt-1 flex gap-4 font-mono text-[11px] text-faint">
                  <span>{gpu.memory_used_mb !== null ? `${fmtNumber(gpu.memory_used_mb)} / ${fmtNumber(gpu.memory_total_mb ?? 0)} MiB` : ""}</span>
                  {gpu.temperature_c !== null && <span>{gpu.temperature_c}°C</span>}
                  {gpu.power_w !== null && <span>{gpu.power_w} W</span>}
                </div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      {/* local models */}
      <Panel>
        <PanelHead title="Local models (Ollama)" subtitle={`${snapshot.local_models.length} active in catalog`} />
        <div className="flex flex-wrap gap-1.5 p-4">
          {snapshot.local_models.length === 0 && <span className="text-xs text-faint">none synced</span>}
          {snapshot.local_models.map((name) => (
            <Badge key={name} tone="success"><span className="font-mono">{name}</span></Badge>
          ))}
        </div>
      </Panel>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
      <p className="text-[10px] uppercase tracking-wider text-faint">{label}</p>
      <p className="mt-0.5 font-mono text-ink">{value}</p>
    </div>
  );
}

function shortLabel(point: HardwareSnapshot, index: number): string {
  const stamp = point.timestamp ?? "";
  const time = stamp.slice(11, 19);
  return time || `#${index}`;
}
