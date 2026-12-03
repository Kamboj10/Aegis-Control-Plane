import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { KnowledgeEntry, ModelRecord, RegistryStatus } from "../lib/types";
import { fmtBytes, fmtCompact, fmtDate, timeAgo } from "../lib/format";
import { Badge } from "../components/Badge";
import { Button } from "../components/Button";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";
import { useAuth } from "../components/useAuth";
import { useToast } from "../components/Toast";

type ProviderFilter = "all" | "local" | "cloud";

export default function RegistryPage() {
  const { canOperate } = useAuth();
  const { push } = useToast();
  const [models, setModels] = useState<ModelRecord[]>([]);
  const [knowledge, setKnowledge] = useState<KnowledgeEntry[]>([]);
  const [status, setStatus] = useState<RegistryStatus | null>(null);
  const [provider, setProvider] = useState<ProviderFilter>("all");
  const [includeInactive, setIncludeInactive] = useState(false);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openCategory, setOpenCategory] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [modelRows, knowledgeRows, statusRow] = await Promise.all([
        api.listModels(undefined, includeInactive),
        api.listKnowledge(),
        api.registryStatus(),
      ]);
      setModels(modelRows);
      setKnowledge(knowledgeRows);
      setStatus(statusRow);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load registry");
    } finally {
      setLoading(false);
    }
  }, [includeInactive]);

  useEffect(() => {
    void load();
  }, [load]);

  async function syncNow() {
    setSyncing(true);
    try {
      const result = await api.triggerSync();
      push({
        tone: result.errors.length ? "warning" : "success",
        title: "Registry synchronized",
        message: `${result.local_models} local · ${result.cloud_models} cloud · ${result.knowledge_entries} knowledge · ${result.duration_ms.toFixed(0)} ms${result.errors.length ? ` · ${result.errors.length} errors` : ""}`,
      });
      await load();
    } catch (err) {
      push({ tone: "error", title: "Sync failed", message: err instanceof Error ? err.message : String(err) });
    } finally {
      setSyncing(false);
    }
  }

  const filteredModels = useMemo(() => {
    const term = search.trim().toLowerCase();
    return models.filter((model) => {
      if (provider !== "all" && model.provider !== provider) return false;
      if (!term) return true;
      return (
        model.name.toLowerCase().includes(term) ||
        (model.family ?? "").toLowerCase().includes(term) ||
        model.capabilities.some((cap) => cap.toLowerCase().includes(term))
      );
    });
  }, [models, provider, search]);

  const knowledgeByCategory = useMemo(() => {
    const groups = new Map<string, KnowledgeEntry[]>();
    for (const entry of knowledge) {
      const list = groups.get(entry.category) ?? [];
      list.push(entry);
      groups.set(entry.category, list);
    }
    return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [knowledge]);

  return (
    <div className="space-y-4">
      {/* status strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Panel className="p-3.5">
          <p className="panel-title">Local models</p>
          <p className="mt-1 font-mono text-xl font-semibold text-signal">{status?.local_models ?? "—"}</p>
        </Panel>
        <Panel className="p-3.5">
          <p className="panel-title">Cloud models</p>
          <p className="mt-1 font-mono text-xl font-semibold text-violet">{status?.cloud_models ?? "—"}</p>
        </Panel>
        <Panel className="p-3.5">
          <p className="panel-title">Knowledge</p>
          <p className="mt-1 font-mono text-xl font-semibold text-ink">{status?.knowledge_entries ?? "—"}</p>
        </Panel>
        <Panel className="p-3.5">
          <p className="panel-title">Last sync</p>
          <p className="mt-1 font-mono text-sm font-semibold text-muted">
            {status?.last_sync_age_seconds !== null && status?.last_sync_age_seconds !== undefined
              ? `${Math.round(status.last_sync_age_seconds)}s ago`
              : "never"}
          </p>
          <p className="mt-0.5 text-[10px] text-faint">every {status?.sync_interval_minutes ?? "—"} min</p>
        </Panel>
      </div>

      <Panel>
        <PanelHead
          title="Model catalog"
          subtitle="synced from Ollama /api/tags + cloud /models"
          actions={
            <>
              <div className="flex rounded-lg border border-stroke bg-abyss/60 p-0.5 text-xs">
                {(["all", "local", "cloud"] as ProviderFilter[]).map((value) => (
                  <button
                    key={value}
                    type="button"
                    onClick={() => setProvider(value)}
                    className={`rounded-md px-2.5 py-1 transition-colors ${provider === value ? "bg-signal/15 text-signal" : "text-muted hover:text-ink"}`}
                  >
                    {value}
                  </button>
                ))}
              </div>
              {canOperate && (
                <Button size="sm" variant="primary" loading={syncing} onClick={() => void syncNow()}>
                  <Icon.Refresh width={14} height={14} /> Sync now
                </Button>
              )}
            </>
          }
        />
        <div className="flex flex-wrap items-center gap-3 border-b border-stroke px-4 py-2.5">
          <div className="flex min-w-[200px] flex-1 items-center gap-2 rounded-lg border border-stroke bg-abyss/60 px-3 py-1.5">
            <Icon.Search width={14} height={14} className="text-faint" />
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Filter models…"
              className="w-full bg-transparent text-xs text-ink outline-none placeholder:text-faint"
            />
          </div>
          <label className="flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} className="accent-signal" />
            include inactive
          </label>
        </div>

        {loading ? (
          <LoadingBlock label="Reading catalog…" />
        ) : error ? (
          <ErrorBlock message={error} onRetry={() => void load()} />
        ) : filteredModels.length === 0 ? (
          <EmptyState
            title="Catalog is empty"
            hint="Pull a model with `ollama pull llama3.1` then sync, or configure cloud credentials."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="table min-w-[900px]">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Provider</th>
                  <th>Family</th>
                  <th>Params</th>
                  <th>Quant</th>
                  <th className="text-right">Context</th>
                  <th className="text-right">Size</th>
                  <th>Capabilities</th>
                  <th>Last seen</th>
                </tr>
              </thead>
              <tbody>
                {filteredModels.map((model) => (
                  <tr key={model.id} className={!model.is_active ? "opacity-50" : undefined}>
                    <td>
                      <p className="font-mono text-xs font-medium text-ink">{model.name}</p>
                      {model.display_name && model.display_name !== model.name && (
                        <p className="text-[11px] text-faint">{model.display_name}</p>
                      )}
                      <p className="max-w-[200px] truncate text-[10px] text-faint" title={model.digest ?? ""}>
                        {model.digest ? `digest ${model.digest.slice(0, 16)}…` : ""}
                      </p>
                    </td>
                    <td>
                      <Badge tone={model.provider === "local" ? "success" : "violet"}>{model.provider}</Badge>
                    </td>
                    <td className="text-xs text-muted">{model.family ?? "—"}</td>
                    <td className="font-mono text-xs text-muted">{model.parameter_size ?? "—"}</td>
                    <td className="font-mono text-xs text-muted">{model.quantization ?? "—"}</td>
                    <td className="text-right font-mono text-xs text-muted">{model.context_length ? fmtCompact(model.context_length) : "—"}</td>
                    <td className="text-right font-mono text-xs text-muted">{model.size_bytes ? fmtBytes(model.size_bytes) : "—"}</td>
                    <td>
                      <div className="flex max-w-[200px] flex-wrap gap-1">
                        {model.capabilities.length === 0 && <span className="text-[11px] text-faint">—</span>}
                        {model.capabilities.slice(0, 4).map((cap) => (
                          <Badge key={cap} tone="neutral" className="px-1.5 py-0 text-[10px]">{cap}</Badge>
                        ))}
                      </div>
                    </td>
                    <td className="whitespace-nowrap text-xs text-faint">{timeAgo(model.last_seen_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {/* knowledge */}
      <Panel>
        <PanelHead title="Administrative knowledge" subtitle="versioned runbooks consumed by the copilot planner" />
        {knowledgeByCategory.length === 0 ? (
          <EmptyState title="No knowledge entries" />
        ) : (
          <div className="divide-y divide-stroke/60">
            {knowledgeByCategory.map(([category, entries]) => (
              <div key={category}>
                <button
                  type="button"
                  onClick={() => setOpenCategory(openCategory === category ? null : category)}
                  className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-raised/40"
                >
                  <span className="flex items-center gap-2.5">
                    <Badge tone="info">{category}</Badge>
                    <span className="text-sm text-ink">{entries.length} entr{entries.length === 1 ? "y" : "ies"}</span>
                  </span>
                  <span className={`text-faint transition-transform ${openCategory === category ? "rotate-180" : ""}`}>▾</span>
                </button>
                {openCategory === category && (
                  <div className="space-y-3 bg-abyss/40 px-4 pb-4 pt-1">
                    {entries.map((entry) => (
                      <div key={entry.id} className="rounded-lg border border-stroke bg-panel/60 p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <p className="text-sm font-medium text-ink">{entry.title}</p>
                          <span className="font-mono text-[10px] text-faint">
                            {entry.source} · v{entry.version} · {fmtDate(entry.updated_at)}
                          </span>
                        </div>
                        <p className="mt-1 font-mono text-[10px] text-faint">{entry.key}</p>
                        <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-muted">{entry.content}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
