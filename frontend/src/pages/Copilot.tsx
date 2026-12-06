import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { Ticket, ToolInfo, ToolResult } from "../lib/types";
import { copilotStore, type ChatTurn, type CopilotAttachment } from "../lib/copilotStore";
import { fmtMs, prettyJson } from "../lib/format";
import { Badge, riskTone, statusTone } from "../components/Badge";
import { Button } from "../components/Button";
import { Panel, PanelHead } from "../components/Panel";
import { Icon } from "../components/icons";
import { InfoButton } from "../components/InfoButton";
import { useToast } from "../components/Toast";


const SUGGESTIONS = [
  "Give me a system status summary",
  "List all routing policies and flag risky ones",
  "Which local models are available?",
  "Trigger a registry sync",
  "Show recent blocked requests in the audit log",
  "Create a new operator key named research-bot (requires my approval)",
  "Route cloud/* through cloud with cost-aware policy (requires my approval)",
  "How does HITL approval work here?",
];

const STATUS_TONE: Record<ToolResult["status"], "success" | "danger" | "warning" | "violet" | "neutral"> = {
  success: "success",
  error: "danger",
  denied: "danger",
  pending_approval: "warning",
  planned: "violet",
};

export default function CopilotPage() {
  const { push } = useToast();
  const navigate = useNavigate();
  // Chat state lives in a global store so switching tabs does NOT cancel in-flight chats.
  const { turns, sending, input } = useSyncExternalStore(copilotStore.subscribe, copilotStore.getState);
  const setInput = copilotStore.setInput;
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [toolsOpen, setToolsOpen] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [attachments, setAttachments] = useState<CopilotAttachment[]>([]);

  useEffect(() => {
    api.copilotTools().then(setTools).catch(() => setTools([]));
  }, []);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [turns, sending]);

  const pendingCount = useMemo(() => turns.reduce((count, turn) => count + (turn.response?.tickets.length ?? 0), 0), [turns]);

  const send = (message: string) => { void copilotStore.send(message, push, attachments); setAttachments([]); };

  async function onFiles(list: FileList | null) {
  if (!list || list.length === 0) return;
  const arr = Array.from(list).slice(0, 10);
  for (const f of arr) {
    const name = f.name;
    const isPdf = f.type === "application/pdf" || name.toLowerCase().endsWith(".pdf");
    const isText = /\.(txt|md|csv|json)$/i.test(name);
    try {
      if (isPdf || isText) {
        const ex = await api.extractFile(f);
        const tag = isPdf ? `${name} • ${ex.page_count} pages • Local Model Assigned` : `${name} • Local Model Assigned`;
        setAttachments((cur) => [...cur, { name: tag, kind: "document", mime: f.type || (isPdf ? "application/pdf" : "text/plain"), content: ex.extracted_text.slice(0, 20000) }].slice(0, 10));
      } else {
        let content = "";
        try { content = await f.text(); } catch { content = ""; }
        setAttachments((cur) => [...cur, { name, mime: f.type || "application/octet-stream", kind: f.type || "file", content: content.slice(0, 20000) }].slice(0, 10));
      }
    } catch {
      setAttachments((cur) => [...cur, { name: name + " (extract failed)", kind: "file", mime: f.type || "", content: "" }].slice(0, 10));
    }
  }
  if (fileInputRef.current) fileInputRef.current.value = '';
}

function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void send(input);
    }
  }

  return (
    <div className="grid h-[calc(100vh-9rem)] grid-cols-1 gap-4 xl:grid-cols-[1fr_320px]">
      {/* ---------------------------------------------------------- chat pane */}
      <Panel className="flex min-h-0 flex-col">
        <PanelHead
          title="AI Administrator Copilot"
          subtitle="LLM-first planner · strict JSON · read-only tools run automatically · privileged actions → HITL tickets"
          actions={
            <>
              {pendingCount > 0 && (
                <Button size="sm" variant="ghost" onClick={() => navigate("/approvals")}>
                  <Badge tone="warning">{pendingCount}</Badge> review
                </Button>
              )}
              {turns.length > 0 && (
                <Button size="sm" variant="quiet" onClick={() => copilotStore.clear()}>Clear</Button>
              )}
            </>
          }
        />

        <div ref={scrollRef} className="scroll-area flex-1 space-y-4 px-4 py-4">
          {turns.length === 0 && !sending && (
            <div className="mx-auto max-w-xl py-8 text-center">
              <div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-xl border border-signal/30 bg-signal/10">
                <Icon.Copilot width={24} height={24} className="text-signal" />
              </div>
              <h3 className="text-sm font-semibold text-ink">Ask anything about your control plane</h3>
              <p className="mt-1.5 text-xs leading-relaxed text-faint">
                The copilot inspects live state, drafts actions, and queues privileged changes for your approval. Try one of these:
              </p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    onClick={() => void send(suggestion)}
                    className="rounded-full border border-stroke bg-abyss/60 px-3 py-1.5 text-xs text-muted transition-colors hover:border-signal/40 hover:text-signal"
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          )}

          {turns.map((turn) =>
            turn.role === "user" ? (
              <div key={turn.id} className="flex justify-end">
                <div className="max-w-[85%] rounded-2xl rounded-br-md border border-signal/25 bg-signal/10 px-4 py-2.5 text-sm text-ink">
                  {turn.content}
                </div>
              </div>
            ) : (
              <AssistantTurn key={turn.id} turn={turn} />
            ),
          )}

          {sending && (
            <div className="flex items-center gap-2.5 text-xs text-muted">
              <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-stroke border-t-signal" />
              planning…
            </div>
          )}
        </div>

        {/* composer */}
        <div className="border-t border-stroke p-3">
          <div className="flex items-end gap-2 rounded-xl border border-stroke bg-abyss/70 p-2 focus-within:border-signal/50">
            <button type="button" aria-label="Attach files" title="Attach files or other things" onClick={() => fileInputRef.current?.click()} className="mb-1 grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-stroke bg-abyss/60 text-muted transition-colors hover:border-signal/40 hover:text-signal">
              <Icon.Plus width={15} height={15} />
            </button>
            <InfoButton
              className="mb-1.5"
              label="Attach files info"
              description="Attach files or other things. PDFs and text files are extracted locally; up to 10 attachments can be added."
            />
            <input ref={fileInputRef} type="file" multiple accept=".pdf,.txt,.md,.csv,.json,image/*,application/pdf,text/*" className="hidden" onChange={(e) => void onFiles(e.target.files)} />
            <textarea
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={onKeyDown}
              rows={2}
              maxLength={4000}
              placeholder="Ask the copilot… (Ctrl/⌘ + Enter to send)"
              className="max-h-40 min-h-[2.5rem] flex-1 resize-none bg-transparent px-2 py-1.5 text-sm text-ink outline-none placeholder:text-faint"
            />
            <Button variant="primary" size="sm" loading={sending} disabled={!input.trim() && attachments.length === 0} onClick={() => void send(input)}>
              <Icon.Send width={14} height={14} /> Send
            </Button>
          </div>
          {attachments.length > 0 && (
  <div className="mb-1 flex flex-wrap gap-1.5">
    {attachments.map((a, i) => (
      <span key={i} className="inline-flex items-center gap-1 rounded-lg border border-stroke bg-abyss/60 px-2 py-1 text-[11px] text-muted">
        {a.name}
        <button type="button" aria-label="Remove attachment" onClick={() => setAttachments((cur) => cur.filter((_, j) => j !== i))} className="text-faint hover:text-danger">x</button>
      </span>
    ))}
  </div>
)}
<p className="mt-1.5 px-1 text-[10px] text-faint">
            Privileged tools (keys, budgets, policies) never execute directly — they create approval tickets.
          </p>
        </div>
      </Panel>

      {/* ------------------------------------------------------- tools drawer */}
      <Panel className="flex min-h-0 flex-col">
        <button type="button" onClick={() => setToolsOpen((open) => !open)} className="panel-head w-full text-left xl:pointer-events-none">
          <span className="panel-title">Tool catalog</span>
          <Badge tone="neutral">{tools.length}</Badge>
        </button>
        <div className={`scroll-area flex-1 ${toolsOpen ? "block" : "hidden xl:block"}`}>
          {tools.length === 0 ? (
            <p className="px-4 py-8 text-center text-xs text-faint">No tools available</p>
          ) : (
            <div className="space-y-2 p-3">
              {tools.map((tool) => (
                <div key={tool.name} className="rounded-lg border border-stroke bg-abyss/50 p-3">
                  <div className="flex items-start justify-between gap-2">
                    <code className="font-mono text-xs font-medium text-signal">{tool.name}</code>
                    {tool.requires_approval ? <Badge tone="warning">HITL</Badge> : <Badge tone="success">auto</Badge>}
                  </div>
                  <p className="mt-1.5 text-[11px] leading-relaxed text-muted">{tool.description}</p>
                  <div className="mt-2 flex items-center gap-1.5">
                    <Badge tone="neutral" className="text-[10px]">{tool.permission}</Badge>
                    <Badge tone={riskTone(tool.risk_level)} className="text-[10px]">{tool.risk_level}</Badge>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </Panel>
    </div>
  );
}

function AssistantTurn({ turn }: { turn: ChatTurn }) {
  const response = turn.response;
  return (
    <div className="flex justify-start">
      <div className="max-w-[92%] space-y-3">
        <div className="rounded-2xl rounded-bl-md border border-stroke bg-panel/80 px-4 py-3">
          <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[10px] text-faint">
            {response && (
              <>
                <Badge tone={response.provider === "cloud" ? "violet" : "success"}>{response.provider}</Badge>
                <span className="font-mono">{response.model}</span>
                <span>·</span>
                <span>{fmtMs(response.latency_ms)}</span>
              </>
            )}
          </div>
          <div className="whitespace-pre-wrap text-sm leading-relaxed text-ink">{turn.content}</div>
        </div>

        {response && response.plan.length > 0 && (
          <div className="rounded-xl border border-stroke bg-abyss/50 p-3">
            <p className="panel-title mb-2">Plan</p>
            <ol className="space-y-1.5">
              {response.plan.map((step, index) => (
                <li key={index} className="flex items-start gap-2 text-xs">
                  <span className="mt-0.5 font-mono text-faint">{index + 1}.</span>
                  <code className="font-mono text-signal">{step.tool}</code>
                  <span className="text-muted">{step.rationale ?? ""}</span>
                  {step.requires_approval && <Badge tone="warning" className="ml-auto">approval</Badge>}
                </li>
              ))}
            </ol>
          </div>
        )}

        {response && response.tool_results.length > 0 && (
          <div className="space-y-2">
            {response.tool_results.map((result, index) => (
              <ToolResultCard key={index} result={result} />
            ))}
          </div>
        )}

        {response && response.tickets.length > 0 && (
          <div className="space-y-2">
            {response.tickets.map((ticket) => (
              <TicketCard key={ticket.id} ticket={ticket} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ToolResultCard({ result }: { result: ToolResult }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-xl border border-stroke bg-abyss/50 p-3">
      <button type="button" onClick={() => setOpen((value) => !value)} className="flex w-full items-center justify-between gap-2 text-left">
        <span className="flex items-center gap-2">
          <code className="font-mono text-xs text-ink">{result.tool}</code>
          <Badge tone={STATUS_TONE[result.status]}>{result.status}</Badge>
        </span>
        <span className="text-faint">{open ? "▾" : "▸"}</span>
      </button>
      {result.error && <p className="mt-1.5 text-xs text-danger">{result.error}</p>}
      {open && (
        <pre className="mt-2 max-h-56 overflow-auto rounded-lg border border-stroke bg-void/60 p-2.5 font-mono text-[10px] leading-relaxed text-muted">
          {prettyJson(result.output)}
        </pre>
      )}
    </div>
  );
}

function TicketCard({ ticket }: { ticket: Ticket }) {
  return (
    <div className="rounded-xl border border-amber/30 bg-amber/5 p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-amber">Approval ticket created</span>
        <Badge tone={statusTone(ticket.status)}>{ticket.status}</Badge>
      </div>
      <p className="mt-1 text-xs text-ink">{ticket.title}</p>
      <p className="mt-0.5 font-mono text-[10px] text-faint">
        {ticket.action_type} · risk {ticket.risk_level} · id {ticket.id.slice(0, 18)}…
      </p>
    </div>
  );
}



