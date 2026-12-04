import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { SESSION_ID } from "../lib/copilotStore";
import { Panel, PanelHead } from "../components/Panel";
import { Badge } from "../components/Badge";
import { Button } from "../components/Button";

interface HistoryEntry { role: string; content: string; }

export default function HistoryPage() {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setLoading(true); setError(null);
    try { setEntries(await api.copilotHistory(SESSION_ID)); }
    catch (e) { setError(e instanceof Error ? e.message : "failed to load history"); setEntries([]); }
    finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-6">
      <div className="flex items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-ink">History</h1>
          <p className="text-sm text-muted">Copilot conversation memory for this session.</p>
        </div>
        <Button size="sm" variant="quiet" onClick={() => void load()}>Refresh</Button>
      </div>

      <Panel>
        <PanelHead title="Conversation memory" subtitle={`${entries.length} entries · session ${SESSION_ID}`} />
        {error && <div className="px-4 py-3 text-sm text-danger">{error}</div>}
        {loading ? (
          <div className="px-4 py-8 text-sm text-muted">Loading…</div>
        ) : entries.length === 0 ? (
          <div className="px-4 py-8 text-sm text-muted">No conversation history yet. Chat with AI Copilot to build memory.</div>
        ) : (
          <div className="scroll-area max-h-[60vh] space-y-3 overflow-auto px-4 py-4">
            {entries.map((e, i) => (
              <div key={i} className="rounded-xl border border-stroke bg-elevated px-3 py-2 text-sm">
                <div className="mb-1"><Badge tone={e.role === "assistant" ? "violet" : "info"}>{e.role}</Badge></div>
                <div className="whitespace-pre-wrap text-ink">{e.content}</div>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
