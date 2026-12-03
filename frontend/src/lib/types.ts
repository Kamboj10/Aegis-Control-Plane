export type Role = "admin" | "operator" | "auditor" | "viewer";
export type RiskLevel = "low" | "medium" | "high" | "critical";
export type ToolStatus = "success" | "error" | "denied" | "pending_approval" | "planned";

export interface TenantKey {
  id: string;
  name: string;
  key_prefix: string;
  role: Role;
  is_active: boolean;
  rpm_limit: number;
  daily_budget_usd: number | null;
  spent_usd: number;
  budget_remaining: number | null;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  notes: string | null;
}

export interface TenantKeyCreated extends TenantKey {
  api_key: string;
}

export interface AuditEntry {
  id: number;
  request_id: string;
  created_at: string;
  tenant_key_id: string | null;
  tenant_name: string | null;
  action: string;
  resource: string | null;
  status: string;
  ip_address: string | null;
  provider: string | null;
  model: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  latency_ms: number;
  risk_score: number;
  detail: Record<string, unknown>;
}

export interface AuditPage {
  items: AuditEntry[];
  total: number;
  limit: number;
  offset: number;
}

export interface RoutingPolicy {
  id: string;
  name: string;
  description: string | null;
  priority: number;
  match_pattern: string;
  strategy: "local" | "cloud" | "auto" | "cost_aware";
  local_model: string | null;
  cloud_model: string | null;
  max_cost_per_million: number | null;
  require_approval: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ModelRecord {
  id: string;
  provider: "local" | "cloud" | string;
  name: string;
  display_name: string | null;
  family: string | null;
  parameter_size: string | null;
  quantization: string | null;
  context_length: number | null;
  size_bytes: number | null;
  digest: string | null;
  capabilities: string[];
  raw_metadata: Record<string, unknown>;
  is_active: boolean;
  last_seen_at: string;
  first_seen_at: string;
}

export interface KnowledgeEntry {
  id: string;
  category: string;
  key: string;
  title: string;
  content: string;
  source: string;
  version: string;
  updated_at: string;
}

export interface SyncResult {
  started_at: string;
  finished_at: string;
  duration_ms: number;
  local_models: number;
  cloud_models: number;
  knowledge_entries: number;
  deactivated: number;
  errors: string[];
  cloud_enabled: boolean;
}

export interface RegistryStatus {
  local_models: number;
  cloud_models: number;
  knowledge_entries: number;
  sync_interval_minutes: number;
  sync_on_startup: boolean;
  last_sync_age_seconds: number | null;
}

export interface PlanStep {
  tool: string;
  arguments: Record<string, unknown>;
  rationale: string | null;
  requires_approval: boolean;
  risk_level: RiskLevel;
}

export interface ToolResult {
  tool: string;
  status: ToolStatus;
  output: unknown;
  error: string | null;
}

export interface ToolInfo {
  name: string;
  description: string;
  permission: string;
  requires_approval: boolean;
  risk_level: string;
  parameters: Record<string, unknown>;
}

export interface Ticket {
  id: string;
  created_at: string;
  expires_at: string;
  tenant_key_id: string | null;
  tenant_name: string | null;
  action_type: string;
  title: string;
  summary: string | null;
  risk_level: string;
  status: string;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  error: string | null;
  source: string;
}

export interface CopilotResponse {
  reply: string;
  plan: PlanStep[];
  tool_results: ToolResult[];
  tickets: Ticket[];
  provider: string;
  model: string;
  latency_ms: number;
}

export interface ProviderStatus {
  name: string;
  healthy: boolean;
  detail: string | null;
  latency_ms: number | null;
  enabled: boolean;
  models: number;
}

export interface TimePoint {
  bucket: string;
  requests: number;
  errors: number;
  cost_usd: number;
  tokens: number;
}

export interface GpuInfo {
  name: string;
  utilization_percent: number | null;
  memory_used_mb: number | null;
  memory_total_mb: number | null;
  temperature_c: number | null;
  power_w: number | null;
  power_limit_w: number | null;
}

export interface HardwareSnapshot {
  timestamp?: string;
  cpu?: {
    percent: number;
    per_core: number[];
    cores_physical: number;
    cores_logical: number;
    load_avg: number[] | null;
  };
  memory?: { total: number; used: number; available: number; percent: number };
  swap?: { total: number; used: number; percent: number };
  disk?: { total: number; used: number; free: number; percent: number };
  network?: {
    bytes_sent: number;
    bytes_recv: number;
    sent_per_sec: number;
    recv_per_sec: number;
  };
  gpu?: GpuInfo[];
  process?: { pid: number; rss_bytes: number; threads: number; uptime_seconds: number };
}

export interface DashboardOverview {
  generated_at: string;
  requests_24h: number;
  errors_24h: number;
  cost_24h_usd: number;
  tokens_24h: number;
  active_keys: number;
  total_keys: number;
  pending_approvals: number;
  catalog_models: number;
  local_requests_24h: number;
  cloud_requests_24h: number;
  blocked_24h: number;
  avg_latency_ms: number;
  providers: ProviderStatus[];
  hardware: HardwareSnapshot;
  timeseries: TimePoint[];
  top_models: Array<{ model: string; requests: number; cost_usd: number }>;
  recent_audit: AuditEntry[];
}

export interface TelemetrySnapshot {
  generated_at: string;
  hardware: HardwareSnapshot;
  history: HardwareSnapshot[];
  providers: ProviderStatus[];
  local_models: string[];
  cloud_enabled: boolean;
}

export interface SystemConfig {
  config: {
    app: string;
    version: string;
    environment: string;
    cloud_enabled: boolean;
    cloud_base_url: string | null;
    cloud_default_model: string | null;
    ollama_base_url: string;
    ollama_default_model: string;
    database: string;
    injection_action: string;
    pii_action: string;
  };
  limits: {
    max_request_tokens: number;
    max_response_tokens: number;
    max_messages_per_request: number;
    default_rpm_limit: number;
    default_daily_budget_usd: number;
    hitl_ticket_ttl_minutes: number;
  };
  security: {
    injection_action: string;
    injection_block_threshold: number;
    pii_action: string;
  };
  roles: Record<string, string[]>;
  tools: ToolInfo[];
}

export interface HealthInfo {
  status: string;
  version: string;
  environment: string;
  database: boolean;
  cloud_enabled: boolean;
  ollama_healthy: boolean;
  uptime_seconds: number;
}

export interface MessageResponse {
  ok: boolean;
  message: string;
}
