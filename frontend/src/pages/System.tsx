import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { HealthInfo, SystemConfig, ToolInfo } from "../lib/types";
import { fmtDuration, prettyJson } from "../lib/format";
import { Badge } from "../components/Badge";
import { CopyButton } from "../components/CopyButton";
import { Panel, PanelHead, LoadingBlock, ErrorBlock } from "../components/Panel";
import { useAuth } from "../components/useAuth";

export default function SystemPage() {
  const { session } = useAuth();
  const [config, setConfig] = useState<SystemConfig | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [cfg, hlt] = await Promise.all([api.systemConfig(), api.health()]);
        if (!cancelled) {
          setConfig(cfg);
          setHealth(hlt);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load system info");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (loading) return <LoadingBlock label="Reading system configuration…" />;
  if (error) return <ErrorBlock message={error} />;
  if (!config) return null;

  const baseUrl = window.location.origin;
  const snippet = `# OpenAI-compatible gateway
export AEGIS_KEY="${"sk-aegis-" + "<your-key>"}"

curl ${baseUrl}/v1/chat/completions \\
  -H "Authorization: Bearer $AEGIS_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "local/${config.config.ollama_default_model}",
    "messages": [{"role":"user","content":"Hello"}],
    "stream": true
  }'`;

  return (
    <div className="space-y-4">
      {/* health strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Status" value={health?.status ?? "—"} ok={health?.status === "ok"} />
        <Stat label="Database" value={health?.database ? "connected" : "down"} ok={health?.database} />
        <Stat label="Ollama" value={health?.ollama_healthy ? "healthy" : "unreachable"} ok={health?.ollama_healthy} />
        <Stat label="Uptime" value={fmtDuration(health?.uptime_seconds ?? 0)} ok />
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* configuration */}
        <Panel>
          <PanelHead title="Runtime configuration" subtitle="secrets are never returned" />
          <table className="table">
            <tbody>
              <Row k="App" v={`${config.config.app} v${config.config.version}`} />
              <Row k="Environment" v={config.config.environment} />
              <Row k="Ollama base URL" v={config.config.ollama_base_url} mono />
              <Row k="Ollama default model" v={config.config.ollama_default_model} mono />
              <Row k="Cloud" v={config.config.cloud_enabled ? "enabled" : "disabled (local-only)"} ok={config.config.cloud_enabled} />
              <Row k="Cloud base URL" v={config.config.cloud_base_url ?? "—"} mono />
              <Row k="Cloud default model" v={config.config.cloud_default_model ?? "—"} mono />
              <Row k="Database" v={config.config.database} mono />
            </tbody>
          </table>
        </Panel>

        {/* security + limits */}
        <Panel>
          <PanelHead title="Zero-trust & limits" subtitle="enforced at the gateway" />
          <table className="table">
            <tbody>
              <Row k="Injection filter" v={config.security.injection_action} />
              <Row k="Injection block threshold" v={String(config.security.injection_block_threshold)} />
              <Row k="PII redaction" v={config.security.pii_action} />
              <Row k="Max request tokens" v={config.limits.max_request_tokens.toLocaleString()} />
              <Row k="Max response tokens" v={config.limits.max_response_tokens.toLocaleString()} />
              <Row k="Max messages" v={String(config.limits.max_messages_per_request)} />
              <Row k="Default RPM" v={String(config.limits.default_rpm_limit)} />
              <Row k="Default daily budget" v={`$${config.limits.default_daily_budget_usd}`} />
              <Row k="HITL ticket TTL" v={`${config.limits.hitl_ticket_ttl_minutes} min`} />
            </tbody>
          </table>
        </Panel>
      </div>

      {/* current identity */}
      <Panel>
        <PanelHead title="Your identity" subtitle="key material is hashed; plaintext never persisted" />
        <table className="table">
          <tbody>
            <Row k="Name" v={session?.name ?? "—"} />
            <Row k="Role" v={session?.role ?? "—"} />
            <Row k="Key prefix" v={session?.key_prefix ?? "—"} mono />
            <Row k="Key id" v={session?.id ?? "—"} mono />
            <Row k="RPM limit" v={String(session?.rpm_limit ?? "—")} />
            <Row k="Spent today" v={`$${(session?.spent_usd ?? 0).toFixed(4)}`} />
          </tbody>
        </table>
      </Panel>

      {/* connect snippet */}
      <Panel>
        <PanelHead
          title="Connect any OpenAI-compatible client"
          subtitle="gateway is wire-compatible; only credentials differ"
          actions={<CopyButton value={snippet} label="Copy snippet" />}
        />
        <pre className="overflow-x-auto rounded-b-xl border-t border-stroke bg-abyss/70 p-4 font-mono text-[11px] leading-relaxed text-muted">{snippet}</pre>
        <div className="border-t border-stroke px-4 py-3 text-[11px] leading-relaxed text-faint">
          Model routing: <code className="text-signal">local/&lt;model&gt;</code> forces Ollama, <code className="text-signal">cloud/&lt;model&gt;</code> forces
          cloud, otherwise policy matching applies. Endpoints: <code className="text-muted">/v1/chat/completions</code>,{" "}
          <code className="text-muted">/v1/embeddings</code>, <code className="text-muted">/v1/models</code> (SSE streaming supported).{" "}
          <a href="/docs" target="_blank" rel="noreferrer" className="link">OpenAPI reference →</a>
        </div>
      </Panel>

      {/* RBAC */}
      <Panel>
        <PanelHead title="Role-based access control" subtitle="capability ladder" />
        <table className="table">
          <thead>
            <tr><th>Role</th><th>Capabilities</th></tr>
          </thead>
          <tbody>
            {Object.entries(config.roles).map(([role, caps]) => (
              <tr key={role}>
                <td className="w-28"><Badge tone="neutral" className="capitalize">{role}</Badge></td>
                <td className="text-xs text-muted">{caps.join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>

      {/* tools */}
      <Panel>
        <PanelHead title="Copilot tool catalog" subtitle={`${config.tools.length} tools · tool firewall`} />
        <div className="grid grid-cols-1 gap-2 p-4 md:grid-cols-2 xl:grid-cols-3">
          {config.tools.map((tool: ToolInfo) => (
            <div key={tool.name} className="rounded-lg border border-stroke bg-abyss/50 p-3">
              <div className="flex items-start justify-between gap-2">
                <code className="font-mono text-xs text-signal">{tool.name}</code>
                {tool.requires_approval ? <Badge tone="warning">HITL</Badge> : <Badge tone="success">auto</Badge>}
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed text-muted">{tool.description}</p>
              <div className="mt-2 flex gap-1.5">
                <Badge tone="neutral" className="text-[10px]">{tool.permission}</Badge>
                <Badge tone={tool.risk_level === "critical" || tool.risk_level === "high" ? "danger" : tool.risk_level === "medium" ? "warning" : "success"} className="text-[10px]">
                  {tool.risk_level}
                </Badge>
              </div>
            </div>
          ))}
        </div>
      </Panel>

      <details className="panel">
        <summary className="cursor-pointer px-4 py-3 text-[11px] font-semibold uppercase tracking-[0.18em] text-muted">Raw /api/system/config</summary>
        <pre className="max-h-96 overflow-auto border-t border-stroke p-4 font-mono text-[11px] leading-relaxed text-muted">{prettyJson(config)}</pre>
      </details>
    </div>
  );
}

function Row({ k, v, mono, ok }: { k: string; v: string; mono?: boolean; ok?: boolean }) {
  return (
    <tr>
      <td className="w-1/3 text-xs text-muted">{k}</td>
      <td className={`text-xs ${mono ? "font-mono" : ""} ${ok === undefined ? "text-ink" : ok ? "text-lime" : "text-faint"}`}>{v}</td>
    </tr>
  );
}

function Stat({ label, value, ok }: { label: string; value: string; ok?: boolean }) {
  return (
    <div className="panel p-3.5">
      <p className="panel-title">{label}</p>
      <div className="mt-1 flex items-center gap-2">
        <span className={`h-2 w-2 rounded-full ${ok ? "bg-lime" : "bg-danger"}`} />
        <span className="truncate font-mono text-sm font-semibold text-ink">{value}</span>
      </div>
    </div>
  );
}
