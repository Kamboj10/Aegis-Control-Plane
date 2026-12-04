import { api } from "./api";
import type { CopilotResponse } from "./types";

export interface CopilotAttachment { name: string; kind?: string; content?: string; url?: string; mime?: string; }

export interface ChatTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  response?: CopilotResponse;
  at: number;
}

interface CopilotState {
  turns: ChatTurn[];
  sending: boolean;
  input: string;
}

type Push = (t: { tone?: "info" | "success" | "warning" | "error"; title: string; message?: string }) => void;

let state: CopilotState = { turns: [], sending: false, input: "" };
let counter = 0;
export const SESSION_ID = `copilot-${(globalThis.crypto?.randomUUID?.() ?? Date.now().toString())}`;
const listeners = new Set<() => void>();

function emit() { listeners.forEach((l) => l()); }
function set(patch: Partial<CopilotState>) { state = { ...state, ...patch }; emit(); }

export const copilotStore = {
  subscribe(l: () => void) { listeners.add(l); return () => listeners.delete(l); },
  getState() { return state; },
  setInput(input: string) { set({ input }); },
  clear() { set({ turns: [], sending: false, input: "" }); },

  async send(message: string, push?: Push, attachments: CopilotAttachment[] = []) {
    const trimmed = message.trim();
    if ((!trimmed && attachments.length === 0) || state.sending) return;
    const userTurn: ChatTurn = { id: ++counter, role: "user", content: trimmed, at: Date.now() };
    const history = [...state.turns, userTurn].slice(-8).map((t) => ({ role: t.role, content: t.content }));
    // Mark sending first; never block on component mounted state. Safe across tab switches.
    set({ sending: true, input: "", turns: [...state.turns, userTurn] });
    try {
      const response = await api.copilotChat(trimmed || 'See attached.', { transcript: history, session_id: SESSION_ID, attachments });
      const assistant: ChatTurn = { id: ++counter, role: "assistant", content: response.reply, response, at: Date.now() };
      set({ sending: false, turns: [...state.turns, assistant] });
      if (response.tickets.length > 0) {
        push?.({ tone: "warning", title: "Approval required", message: `${response.tickets.length} HITL ticket(s) created. Review in Approvals.` });
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Copilot request failed";
      const assistant: ChatTurn = { id: ++counter, role: "assistant", content: `⚠ ${msg}`, at: Date.now() };
      set({ sending: false, turns: [...state.turns, assistant] });
      push?.({ tone: "error", title: "Copilot error", message: msg });
    }
  },
};
