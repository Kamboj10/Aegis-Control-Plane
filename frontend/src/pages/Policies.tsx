import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { RoutingPolicy } from "../lib/types";
import { fmtUsd } from "../lib/format";
import { Badge } from "../components/Badge";
import { Button } from "../components/Button";
import { Field, Input, NumberInput, Select, Textarea, Toggle } from "../components/Field";
import { Modal } from "../components/Modal";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";
import { useAuth } from "../components/useAuth";
import { useToast } from "../components/Toast";

type Strategy = RoutingPolicy["strategy"];

const STRATEGY_META: Record<Strategy, { label: string; hint: string }> = {
  local: { label: "Local", hint: "Always route to Ollama" },
  cloud: { label: "Cloud", hint: "Always route to cloud (local fallback)" },
  auto: { label: "Auto", hint: "Prefer local unless explicit cloud model" },
  cost_aware: { label: "Cost-aware", hint: "Local first; cloud only if price cap allows" },
};

interface PolicyForm {
  name: string;
  description: string;
  priority: string;
  match_pattern: string;
  strategy: Strategy;
  local_model: string;
  cloud_model: string;
  max_cost_per_million: string;
  require_approval: boolean;
  is_active: boolean;
}

const EMPTY_POLICY: PolicyForm = {
  name: "",
  description: "",
  priority: "100",
  match_pattern: "*",
  strategy: "auto",
  local_model: "",
  cloud_model: "",
  max_cost_per_million: "",
  require_approval: false,
  is_active: true,
};

function strategyTone(strategy: string) {
  switch (strategy) {
    case "local":
      return "success" as const;
    case "cloud":
      return "violet" as const;
    case "cost_aware":
      return "warning" as const;
    default:
      return "info" as const;
  }
}

export default function PoliciesPage() {
  const { isAdmin } = useAuth();
  const { push } = useToast();
  const [policies, setPolicies] = useState<RoutingPolicy[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editTarget, setEditTarget] = useState<RoutingPolicy | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<RoutingPolicy | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setPolicies(await api.listPolicies(true));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load policies");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleActive(policy: RoutingPolicy) {
    setBusyId(policy.id);
    try {
      await api.updatePolicy(policy.id, { is_active: !policy.is_active });
      await load();
    } catch (err) {
      push({ tone: "error", title: "Update failed", message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusyId(null);
    }
  }

  async function remove(policy: RoutingPolicy) {
    setBusyId(policy.id);
    try {
      const result = await api.deletePolicy(policy.id);
      push({ tone: "success", title: "Policy deactivated", message: result.message });
      setConfirmDelete(null);
      await load();
    } catch (err) {
      push({ tone: "error", title: "Delete failed", message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusyId(null);
    }
  }

  const stats = useMemo(() => {
    return {
      active: policies.filter((p) => p.is_active).length,
      approvals: policies.filter((p) => p.require_approval).length,
      total: policies.length,
    };
  }, [policies]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-2xl text-xs leading-relaxed text-faint">
          Policies are evaluated in <span className="text-muted">priority order (lower = first)</span> against the requested model using
          glob patterns (<span className="font-mono text-muted">*</span>, <span className="font-mono text-muted">?</span>,
          <span className="font-mono text-muted"> [seq]</span>). Explicit <span className="font-mono text-muted">local/</span> or
          <span className="font-mono text-muted"> cloud/</span> model prefixes take precedence. First match wins.
        </p>
        {isAdmin && (
          <Button size="sm" variant="primary" onClick={() => setCreateOpen(true)}>
            <Icon.Plus width={14} height={14} /> New policy
          </Button>
        )}
      </div>

      <div className="grid grid-cols-3 gap-3">
        <Panel className="p-3.5">
          <p className="panel-title">Total</p>
          <p className="mt-1 font-mono text-xl font-semibold text-ink">{stats.total}</p>
        </Panel>
        <Panel className="p-3.5">
          <p className="panel-title">Active</p>
          <p className="mt-1 font-mono text-xl font-semibold text-lime">{stats.active}</p>
        </Panel>
        <Panel className="p-3.5">
          <p className="panel-title">Require approval</p>
          <p className="mt-1 font-mono text-xl font-semibold text-amber">{stats.approvals}</p>
        </Panel>
      </div>

      <Panel>
        <PanelHead title="Routing policy chain" subtitle="first match wins · local↔cloud fallback always applied" />
        {loading ? (
          <LoadingBlock label="Loading policies…" />
        ) : error ? (
          <ErrorBlock message={error} onRetry={() => void load()} />
        ) : policies.length === 0 ? (
          <EmptyState title="No policies" hint="Default policies are seeded on first start." />
        ) : (
          <div className="overflow-x-auto">
            <table className="table min-w-[1000px]">
              <thead>
                <tr>
                  <th className="w-16">Prio</th>
                  <th>Name</th>
                  <th>Match</th>
                  <th>Strategy</th>
                  <th>Targets</th>
                  <th className="text-right">Cost cap</th>
                  <th>Approval</th>
                  <th>Active</th>
                  {isAdmin && <th className="text-right">Actions</th>}
                </tr>
              </thead>
              <tbody>
                {policies.map((policy) => (
                  <tr key={policy.id} className={!policy.is_active ? "opacity-50" : undefined}>
                    <td className="font-mono text-xs text-faint">{policy.priority}</td>
                    <td>
                      <p className="font-medium text-ink">{policy.name}</p>
                      {policy.description && <p className="max-w-[220px] truncate text-[11px] text-faint">{policy.description}</p>}
                    </td>
                    <td>
                      <code className="rounded border border-stroke bg-abyss/70 px-1.5 py-0.5 font-mono text-xs text-signal">
                        {policy.match_pattern}
                      </code>
                    </td>
                    <td>
                      <Badge tone={strategyTone(policy.strategy)}>{STRATEGY_META[policy.strategy].label}</Badge>
                    </td>
                    <td className="font-mono text-[11px] text-muted">
                      {policy.local_model && <span className="block">L {policy.local_model}</span>}
                      {policy.cloud_model && <span className="block">C {policy.cloud_model}</span>}
                      {!policy.local_model && !policy.cloud_model && <span className="text-faint">router defaults</span>}
                    </td>
                    <td className="text-right font-mono text-xs text-muted">
                      {policy.max_cost_per_million === null ? "—" : `${fmtUsd(policy.max_cost_per_million, 2)}/M`}
                    </td>
                    <td>{policy.require_approval ? <Badge tone="warning">HITL</Badge> : <span className="text-xs text-faint">no</span>}</td>
                    <td>
                      {isAdmin ? (
                        <Toggle checked={policy.is_active} onChange={() => void toggleActive(policy)} disabled={busyId === policy.id} label="Toggle active" />
                      ) : policy.is_active ? (
                        <Badge tone="success">on</Badge>
                      ) : (
                        <Badge tone="neutral">off</Badge>
                      )}
                    </td>
                    {isAdmin && (
                      <td>
                        <div className="flex items-center justify-end gap-1.5">
                          <Button size="sm" variant="quiet" onClick={() => setEditTarget(policy)}>Edit</Button>
                          <Button size="sm" variant="danger" onClick={() => setConfirmDelete(policy)}>Delete</Button>
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <PolicyModal
        mode="create"
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onSaved={() => {
          setCreateOpen(false);
          void load();
        }}
      />
      <PolicyModal
        key={editTarget?.id ?? "none"}
        mode="edit"
        open={editTarget !== null}
        target={editTarget}
        onClose={() => setEditTarget(null)}
        onSaved={() => {
          setEditTarget(null);
          void load();
        }}
      />
      <Modal
        open={confirmDelete !== null}
        title="Deactivate policy?"
        onClose={() => setConfirmDelete(null)}
        footer={
          <>
            <Button variant="quiet" onClick={() => setConfirmDelete(null)}>Cancel</Button>
            <Button variant="danger" loading={busyId === confirmDelete?.id} onClick={() => confirmDelete && void remove(confirmDelete)}>
              Deactivate
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">
          Policy <span className="font-medium text-ink">{confirmDelete?.name}</span> will be soft-deleted (kept for audit, no longer
          evaluated). Re-activate later from the edit dialog.
        </p>
      </Modal>
    </div>
  );
}

// ------------------------------------------------------------------ modal
function PolicyModal({
  mode,
  open,
  target,
  onClose,
  onSaved,
}: {
  mode: "create" | "edit";
  open: boolean;
  target?: RoutingPolicy | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { push } = useToast();
  const [form, setForm] = useState<PolicyForm>(EMPTY_POLICY);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    if (target) {
      setForm({
        name: target.name,
        description: target.description ?? "",
        priority: String(target.priority),
        match_pattern: target.match_pattern,
        strategy: target.strategy,
        local_model: target.local_model ?? "",
        cloud_model: target.cloud_model ?? "",
        max_cost_per_million: target.max_cost_per_million === null ? "" : String(target.max_cost_per_million),
        require_approval: target.require_approval,
        is_active: target.is_active,
      });
    } else {
      setForm(EMPTY_POLICY);
    }
    setFormError(null);
  }, [open, target]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (form.name.trim().length < 2) {
      setFormError("Name must be at least 2 characters.");
      return;
    }
    setSubmitting(true);
    const payload = {
      name: form.name.trim(),
      description: form.description.trim() || null,
      priority: Number(form.priority) || 100,
      match_pattern: form.match_pattern.trim() || "*",
      strategy: form.strategy,
      local_model: form.local_model.trim() || null,
      cloud_model: form.cloud_model.trim() || null,
      max_cost_per_million: form.max_cost_per_million ? Number(form.max_cost_per_million) : null,
      require_approval: form.require_approval,
      is_active: form.is_active,
    };
    try {
      if (mode === "create") await api.createPolicy(payload);
      else if (target) await api.updatePolicy(target.id, payload);
      push({ tone: "success", title: mode === "create" ? "Policy created" : "Policy updated", message: payload.name });
      onSaved();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal open={open} title={mode === "create" ? "New routing policy" : `Edit ${target?.name ?? ""}`} onClose={onClose} widthClass="max-w-lg">
      <form id="policy-form" onSubmit={submit} className="space-y-3.5">
        <div className="grid grid-cols-[1fr_110px] gap-3">
          <Field label="Name">
            <Input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. local-first" />
          </Field>
          <Field label="Priority" hint="lower first">
            <NumberInput min={0} max={10000} value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })} />
          </Field>
        </div>
        <Field label="Description">
          <Textarea rows={2} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Match pattern" hint="glob on model name">
            <Input className="font-mono" value={form.match_pattern} onChange={(e) => setForm({ ...form, match_pattern: e.target.value })} placeholder="*" />
          </Field>
          <Field label="Strategy">
            <Select value={form.strategy} onChange={(e) => setForm({ ...form, strategy: e.target.value as Strategy })}>
              {(Object.keys(STRATEGY_META) as Strategy[]).map((value) => (
                <option key={value} value={value}>{STRATEGY_META[value].label}</option>
              ))}
            </Select>
          </Field>
        </div>
        <p className="-mt-1 text-[11px] text-faint">{STRATEGY_META[form.strategy].hint}</p>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Local model override" hint="blank → requested model">
            <Input className="font-mono" value={form.local_model} onChange={(e) => setForm({ ...form, local_model: e.target.value })} placeholder="llama3.1" />
          </Field>
          <Field label="Cloud model override">
            <Input className="font-mono" value={form.cloud_model} onChange={(e) => setForm({ ...form, cloud_model: e.target.value })} placeholder="gpt-4o-mini" />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Cost cap (USD / M tokens)" hint="block cloud above this price">
            <NumberInput min={0} step="0.01" value={form.max_cost_per_million} onChange={(e) => setForm({ ...form, max_cost_per_million: e.target.value })} />
          </Field>
          <Field label="Active">
            <div className="pt-1.5">
              <Toggle checked={form.is_active} onChange={(v) => setForm({ ...form, is_active: v })} label="Active" />
            </div>
          </Field>
        </div>
        <label className="flex items-center justify-between gap-3 rounded-lg border border-stroke bg-abyss/50 px-3 py-2.5">
          <span>
            <span className="block text-xs font-medium text-ink">Require approval</span>
            <span className="block text-[11px] text-faint">Matching requests create a HITL ticket before execution</span>
          </span>
          <Toggle checked={form.require_approval} onChange={(v) => setForm({ ...form, require_approval: v })} label="Require approval" />
        </label>
        {formError && <p className="text-xs text-danger" role="alert">{formError}</p>}
      </form>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="quiet" onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="policy-form" loading={submitting}>
          {mode === "create" ? "Create policy" : "Save changes"}
        </Button>
      </div>
    </Modal>
  );
}
