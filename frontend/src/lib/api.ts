import type {
  AuditPage,
  CopilotResponse,
  DashboardOverview,
  HealthInfo,
  KnowledgeEntry,
  MessageResponse,
  ModelRecord,
  RegistryStatus,
  RoutingPolicy,
  SyncResult,
  SystemConfig,
  TelemetrySnapshot,
  TenantKey,
  TenantKeyCreated,
  Ticket,
  ToolInfo,
} from "./types";

const TOKEN_KEY = "aegis.token";
export const UNAUTHORIZED_EVENT = "aegis:unauthorized";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token.trim());
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail || `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function extractDetail(body: unknown, fallback: string): string {
  if (typeof body === "string" && body.trim()) return body;
  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    if (typeof record.detail === "string") return record.detail;
    if (Array.isArray(record.detail)) {
      // FastAPI validation error list
      const messages = record.detail
        .map((item) => {
          if (item && typeof item === "object") {
            const loc = Array.isArray((item as { loc?: unknown[] }).loc)
              ? (item as { loc: unknown[] }).loc.slice(1).join(".")
              : "";
            const msg = (item as { msg?: string }).msg ?? "";
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .filter(Boolean);
      if (messages.length) return messages.join("; ");
    }
    if (record.error && typeof record.error === "object") {
      const message = (record.error as { message?: string }).message;
      if (message) return message;
    }
    if (typeof record.message === "string") return record.message;
  }
  return fallback;
}

async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(path, { ...options, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the Aegis-CP server. Is the backend running?");
  }

  if (response.status === 401) {
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
  }

  const raw = await response.text();
  let body: unknown = null;
  if (raw) {
    try {
      body = JSON.parse(raw);
    } catch {
      body = raw;
    }
  }

  if (!response.ok) {
    throw new ApiError(response.status, extractDetail(body, response.statusText || `HTTP ${response.status}`));
  }
  return (body ?? null) as T;
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  // ------------------------------------------------------------- auth/system
  me: () => apiFetch<TenantKey>("/api/system/me"),
  systemConfig: () => apiFetch<SystemConfig>("/api/system/config"),
  health: () => apiFetch<HealthInfo>("/api/system/health"),

  // ------------------------------------------------------------- dashboard
  overview: () => apiFetch<DashboardOverview>("/api/dashboard/overview"),

  // ------------------------------------------------------------- keys
  listKeys: (includeRevoked = true) =>
    apiFetch<TenantKey[]>(`/api/keys${qs({ include_revoked: includeRevoked })}`),
  createKey: (payload: {
    name: string;
    role: string;
    rpm_limit?: number | null;
    daily_budget_usd?: number | null;
    notes?: string | null;
  }) => apiFetch<TenantKeyCreated>("/api/keys", { method: "POST", body: JSON.stringify(payload) }),
  updateKey: (
    keyId: string,
    payload: Partial<{
      name: string;
      role: string;
      is_active: boolean;
      rpm_limit: number | null;
      daily_budget_usd: number | null;
      notes: string | null;
    }>,
  ) => apiFetch<TenantKey>(`/api/keys/${keyId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  rotateKey: (keyId: string) =>
    apiFetch<TenantKeyCreated>(`/api/keys/${keyId}/rotate`, { method: "POST" }),
  revokeKey: (keyId: string) =>
    apiFetch<MessageResponse>(`/api/keys/${keyId}`, { method: "DELETE" }),

  // ------------------------------------------------------------- audit
  listAudit: (params: {
    limit?: number;
    offset?: number;
    action?: string;
    status?: string;
    tenant?: string;
    hours?: number;
    search?: string;
  }) => apiFetch<AuditPage>(`/api/audit${qs(params)}`),

  // ------------------------------------------------------------- policies
  listPolicies: (includeInactive = true) =>
    apiFetch<RoutingPolicy[]>(`/api/policies${qs({ include_inactive: includeInactive })}`),
  createPolicy: (payload: Record<string, unknown>) =>
    apiFetch<RoutingPolicy>("/api/policies", { method: "POST", body: JSON.stringify(payload) }),
  updatePolicy: (policyId: string, payload: Record<string, unknown>) =>
    apiFetch<RoutingPolicy>(`/api/policies/${policyId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deletePolicy: (policyId: string) =>
    apiFetch<MessageResponse>(`/api/policies/${policyId}`, { method: "DELETE" }),

  // ------------------------------------------------------------- registry
  listModels: (provider?: string, includeInactive = false) =>
    apiFetch<ModelRecord[]>(`/api/registry/models${qs({ provider, include_inactive: includeInactive })}`),
  listKnowledge: (category?: string) =>
    apiFetch<KnowledgeEntry[]>(`/api/registry/knowledge${qs({ category })}`),
  registryStatus: () => apiFetch<RegistryStatus>("/api/registry/status"),
  triggerSync: () => apiFetch<SyncResult>("/api/registry/sync", { method: "POST" }),

  // ------------------------------------------------------------- telemetry
  telemetrySnapshot: () => apiFetch<TelemetrySnapshot>("/api/telemetry/snapshot"),
  telemetryProviders: () => apiFetch<import("./types").ProviderStatus[]>("/api/telemetry/providers"),

  // ------------------------------------------------------------- copilot / HITL
  // multipart file -> /api/files/extract (local PDF/txt/md/csv/json text extraction)
  extractFile: async (file: File): Promise<{ filename: string; page_count: number; char_count: number; extracted_text: string; truncated: boolean; model_hint?: string; provider?: string; model?: string }> => {
    const form = new FormData();
    form.append("file", file);
    const token = getToken();
    const res = await fetch("/api/files/extract", {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (!res.ok) { const t = await res.text(); throw new ApiError(res.status, t); }
    return res.json();
  },
  copilotTools: () => apiFetch<ToolInfo[]>("/api/copilot/tools"),
  copilotHistory: (sessionId?: string) =>
    apiFetch<Array<{ role: string; content: string }>>("/api/copilot/history" + qs({ session_id: sessionId ?? null })),
  copilotChat: (message: string, context?: Record<string, unknown>) =>
    apiFetch<CopilotResponse>("/api/copilot/chat", {
      method: "POST",
      body: JSON.stringify({ message, execute_safe_tools: true, context: context ?? null }),
    }),
  listTickets: (status?: string, limit = 100) =>
    apiFetch<Ticket[]>(`/api/hitl/tickets${qs({ status, limit })}`),
  getTicket: (ticketId: string) => apiFetch<Ticket>(`/api/hitl/tickets/${ticketId}`),
  approveTicket: (ticketId: string, note?: string) =>
    apiFetch<Ticket>(`/api/hitl/tickets/${ticketId}/approve`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null, confirm: true }),
    }),
  rejectTicket: (ticketId: string, note?: string) =>
    apiFetch<Ticket>(`/api/hitl/tickets/${ticketId}/reject`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null, confirm: true }),
    }),
  purgeTickets: () => apiFetch<MessageResponse>("/api/hitl/purge", { method: "POST" }),
};
