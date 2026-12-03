import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, setToken } from "../lib/api";
import type { Role, TenantKey, TenantKeyCreated } from "../lib/types";
import { fmtDate, fmtUsd, timeAgo } from "../lib/format";
import { Badge, roleTone } from "../components/Badge";
import { Button } from "../components/Button";
import { CopyButton } from "../components/CopyButton";
import { Field, Input, NumberInput, Select, Textarea, Toggle } from "../components/Field";
import { Modal } from "../components/Modal";
import { Panel, PanelHead, LoadingBlock, ErrorBlock, EmptyState } from "../components/Panel";
import { Icon } from "../components/icons";
import { useAuth } from "../components/useAuth";
import { useToast } from "../components/Toast";

interface KeyFormState {
  name: string;
  role: Role;
  rpm_limit: string;
  daily_budget_usd: string;
  notes: string;
}

const EMPTY_FORM: KeyFormState = {
  name: "",
  role: "operator",
  rpm_limit: "",
  daily_budget_usd: "",
  notes: "",
};

export default function KeysPage() {
  const { isAdmin, session } = useAuth();
  const { push } = useToast();
  const [keys, setKeys] = useState<TenantKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [includeRevoked, setIncludeRevoked] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<TenantKey | null>(null);
  const [revealed, setRevealed] = useState<TenantKeyCreated | null>(null);
  const [revealedTitle, setRevealedTitle] = useState("");
  const [confirmAction, setConfirmAction] = useState<{ kind: "revoke" | "rotate"; key: TenantKey } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await api.listKeys(true);
      setKeys(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load keys");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    return keys.filter((key) => {
      if (!includeRevoked && key.revoked_at) return false;
      if (!term) return true;
      return (
        key.name.toLowerCase().includes(term) ||
        key.key_prefix.toLowerCase().includes(term) ||
        key.role.toLowerCase().includes(term)
      );
    });
  }, [keys, search, includeRevoked]);

  async function toggleActive(key: TenantKey) {
    setBusyId(key.id);
    try {
      await api.updateKey(key.id, { is_active: !key.is_active });
      push({ tone: "success", title: key.is_active ? "Key deactivated" : "Key reactivated", message: key.name });
      await load();
    } catch (err) {
      push({ tone: "error", title: "Update failed", message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusyId(null);
    }
  }

  async function runConfirm() {
    if (!confirmAction) return;
    setBusyId(confirmAction.key.id);
    try {
      if (confirmAction.kind === "revoke") {
        const result = await api.revokeKey(confirmAction.key.id);
        push({ tone: "success", title: "Key revoked", message: result.message });
      } else {
        const result = await api.rotateKey(confirmAction.key.id);
        // Capture and reveal the new secret FIRST, before any further
        // authenticated call, and never let a 401 clear it.
        setRevealed(result);
        setRevealedTitle("Key rotated - new secret issued");
        // If we rotated our own key, switch the session to the new secret so
        // subsequent calls don't 401/log us out.
        if (result.id === session?.id) {
          setToken(result.api_key);
        }
        push({ tone: "success", title: "Key rotated", message: "Previous secret no longer works. Copy the new key now." });
      }
      setConfirmAction(null);
      // Don't await: a stray 401 must not tear down the revealed-secret modal.
      void load();
    } catch (err) {
      push({ tone: "error", title: "Action failed", message: err instanceof ApiError ? err.detail : String(err) });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-4">
      {/* ------------------------------------------------------------ toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-[220px] flex-1 items-center gap-2 rounded-lg border border-stroke bg-panel/60 px-3 py-2">
          <Icon.Search width={15} height={15} className="text-faint" />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Filter by name, prefix, role…"
            className="w-full bg-transparent text-sm text-ink outline-none placeholder:text-faint"
            aria-label="Filter keys"
          />
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-muted">
            <Toggle checked={includeRevoked} onChange={setIncludeRevoked} label="Show revoked" />
            show revoked
          </label>
          <Button size="sm" variant="quiet" onClick={() => void load()}>
            <Icon.Refresh width={14} height={14} /> Refresh
          </Button>
          {isAdmin && (
            <Button size="sm" variant="primary" onClick={() => setCreateOpen(true)}>
              <Icon.Plus width={14} height={14} /> New key
            </Button>
          )}
        </div>
      </div>

      {/* -------------------------------------------------------------- table */}
      <Panel>
        <PanelHead title="Tenant keys" subtitle={`${filtered.length} shown · HMAC-SHA256 hashed at rest · sk-aegis-…`} />
        {loading ? (
          <LoadingBlock label="Loading keys…" />
        ) : error ? (
          <ErrorBlock message={error} onRetry={() => void load()} />
        ) : filtered.length === 0 ? (
          <EmptyState title="No keys match" hint="Adjust your filter or mint a new key." />
        ) : (
          <div className="overflow-x-auto">
            <table className="table min-w-[1000px]">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Prefix</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th className="text-right">RPM</th>
                  <th className="text-right">Budget</th>
                  <th className="text-right">Spent</th>
                  <th>Last used</th>
                  {isAdmin && <th className="text-right">Actions</th>}
                </tr>
              </thead>
              <tbody>
                {filtered.map((key) => {
                  const revoked = Boolean(key.revoked_at);
                  const remaining = key.budget_remaining;
                  return (
                    <tr key={key.id} className={revoked || !key.is_active ? "opacity-55" : undefined}>
                      <td>
                        <p className="font-medium text-ink">{key.name}</p>
                        {key.notes && <p className="max-w-[220px] truncate text-[11px] text-faint">{key.notes}</p>}
                        <p className="font-mono text-[10px] text-faint">created {fmtDate(key.created_at)}</p>
                      </td>
                      <td className="font-mono text-xs text-muted">{key.key_prefix}</td>
                      <td>
                        <Badge tone={roleTone(key.role)} className="capitalize">{key.role}</Badge>
                      </td>
                      <td>
                        {revoked ? (
                          <Badge tone="danger">revoked</Badge>
                        ) : key.is_active ? (
                          <Badge tone="success">active</Badge>
                        ) : (
                          <Badge tone="warning">inactive</Badge>
                        )}
                      </td>
                      <td className="text-right font-mono text-xs text-muted">{key.rpm_limit}</td>
                      <td className="text-right font-mono text-xs text-muted">
                        {key.daily_budget_usd === null ? "∞" : fmtUsd(key.daily_budget_usd)}
                        {remaining !== null && key.daily_budget_usd !== null && (
                          <span className={`block text-[10px] ${remaining <= 0 ? "text-danger" : "text-faint"}`}>
                            {fmtUsd(remaining)} left
                          </span>
                        )}
                      </td>
                      <td className="text-right font-mono text-xs text-ink">{fmtUsd(key.spent_usd, 4)}</td>
                      <td className="whitespace-nowrap text-xs text-faint">{timeAgo(key.last_used_at)}</td>
                      {isAdmin && (
                        <td>
                          <div className="flex items-center justify-end gap-1.5">
                            <Button size="sm" variant="quiet" onClick={() => setEditTarget(key)} disabled={revoked}>
                              Edit
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              loading={busyId === key.id}
                              disabled={revoked}
                              onClick={() => void toggleActive(key)}
                            >
                              {key.is_active ? "Disable" : "Enable"}
                            </Button>
                            <Button size="sm" variant="ghost" disabled={revoked} onClick={() => setConfirmAction({ kind: "rotate", key })}>
                              Rotate
                            </Button>
                            <Button size="sm" variant="danger" disabled={revoked} onClick={() => setConfirmAction({ kind: "revoke", key })}>
                              Revoke
                            </Button>
                          </div>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {/* ------------------------------------------------------------- modals */}
      <CreateKeyModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(created) => {
          setCreateOpen(false);
          setRevealed(created);
          setRevealedTitle("Key created — copy it now");
          void load();
        }}
      />
      <EditKeyModal
        key={editTarget?.id ?? "none"}
        target={editTarget}
        onClose={() => setEditTarget(null)}
        onSaved={() => {
          setEditTarget(null);
          void load();
        }}
      />
      <RevealedKeyModal key={revealed?.id ?? "none"} revealed={revealed} title={revealedTitle} onClose={() => setRevealed(null)} />
      <Modal
        open={confirmAction !== null}
        title={confirmAction?.kind === "revoke" ? "Revoke key?" : "Rotate key?"}
        onClose={() => setConfirmAction(null)}
        footer={
          <>
            <Button variant="quiet" onClick={() => setConfirmAction(null)}>Cancel</Button>
            <Button
              variant={confirmAction?.kind === "revoke" ? "danger" : "primary"}
              loading={busyId === confirmAction?.key.id}
              onClick={() => void runConfirm()}
            >
              {confirmAction?.kind === "revoke" ? "Revoke permanently" : "Rotate & reissue"}
            </Button>
          </>
        }
      >
        {confirmAction?.kind === "revoke" ? (
          <p className="text-sm text-muted">
            Revoking <span className="font-medium text-ink">{confirmAction.key.name}</span> immediately invalidates its secret and
            all gateway access. This cannot be undone.
          </p>
        ) : (
          <p className="text-sm text-muted">
            Rotating <span className="font-medium text-ink">{confirmAction?.key.name}</span> invalidates the current secret and
            issues a fresh <span className="font-mono">sk-aegis-…</span> key. The new secret is shown once.
          </p>
        )}
      </Modal>
    </div>
  );
}

// ------------------------------------------------------------- create modal
function CreateKeyModal({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (key: TenantKeyCreated) => void }) {
  const { push } = useToast();
  const [form, setForm] = useState<KeyFormState>(EMPTY_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setForm(EMPTY_FORM);
      setFormError(null);
    }
  }, [open]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (form.name.trim().length < 2) {
      setFormError("Name must be at least 2 characters.");
      return;
    }
    setSubmitting(true);
    try {
      const created = await api.createKey({
        name: form.name.trim(),
        role: form.role,
        rpm_limit: form.rpm_limit ? Number(form.rpm_limit) : null,
        daily_budget_usd: form.daily_budget_usd ? Number(form.daily_budget_usd) : null,
        notes: form.notes.trim() || null,
      });
      push({ tone: "success", title: "Key created", message: created.name });
      onCreated(created);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Failed to create key");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal open={open} title="Mint gateway key" subtitle="Plaintext secret is returned exactly once." onClose={onClose} widthClass="max-w-md">
      <form id="create-key-form" onSubmit={submit} className="space-y-3.5">
        <Field label="Name" hint="Unique human-readable label">
          <Input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. ci-runner" />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Role">
            <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
              <option value="viewer">viewer</option>
              <option value="auditor">auditor</option>
              <option value="operator">operator</option>
              <option value="admin">admin</option>
            </Select>
          </Field>
          <Field label="RPM limit" hint="blank → server default">
            <NumberInput min={1} value={form.rpm_limit} onChange={(e) => setForm({ ...form, rpm_limit: e.target.value })} placeholder="120" />
          </Field>
        </div>
        <Field label="Daily budget (USD)" hint="blank → unlimited">
          <NumberInput min={0} step="0.01" value={form.daily_budget_usd} onChange={(e) => setForm({ ...form, daily_budget_usd: e.target.value })} placeholder="25.00" />
        </Field>
        <Field label="Notes">
          <Textarea rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} placeholder="owner, purpose…" />
        </Field>
        {formError && <p className="text-xs text-danger" role="alert">{formError}</p>}
      </form>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="quiet" onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="create-key-form" loading={submitting}>
          <Icon.Key width={14} height={14} /> Mint key
        </Button>
      </div>
    </Modal>
  );
}

// --------------------------------------------------------------- edit modal
function EditKeyModal({ target, onClose, onSaved }: { target: TenantKey | null; onClose: () => void; onSaved: () => void }) {
  const { push } = useToast();
  const [form, setForm] = useState<KeyFormState>(EMPTY_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (target) {
      setForm({
        name: target.name,
        role: target.role,
        rpm_limit: String(target.rpm_limit),
        daily_budget_usd: target.daily_budget_usd === null ? "" : String(target.daily_budget_usd),
        notes: target.notes ?? "",
      });
      setFormError(null);
    }
  }, [target]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!target) return;
    setFormError(null);
    setSubmitting(true);
    try {
      await api.updateKey(target.id, {
        name: form.name.trim(),
        role: form.role,
        rpm_limit: form.rpm_limit ? Number(form.rpm_limit) : undefined,
        daily_budget_usd: form.daily_budget_usd ? Number(form.daily_budget_usd) : null,
        notes: form.notes.trim() || null,
      });
      push({ tone: "success", title: "Key updated", message: target.name });
      onSaved();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Modal open={target !== null} title={`Edit ${target?.name ?? "key"}`} subtitle={target?.key_prefix} onClose={onClose} widthClass="max-w-md">
      <form id="edit-key-form" onSubmit={submit} className="space-y-3.5">
        <Field label="Name">
          <Input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Role">
            <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
              <option value="viewer">viewer</option>
              <option value="auditor">auditor</option>
              <option value="operator">operator</option>
              <option value="admin">admin</option>
            </Select>
          </Field>
          <Field label="RPM limit">
            <NumberInput min={1} required value={form.rpm_limit} onChange={(e) => setForm({ ...form, rpm_limit: e.target.value })} />
          </Field>
        </div>
        <Field label="Daily budget (USD)" hint="blank → unlimited">
          <NumberInput min={0} step="0.01" value={form.daily_budget_usd} onChange={(e) => setForm({ ...form, daily_budget_usd: e.target.value })} />
        </Field>
        <Field label="Notes">
          <Textarea rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
        </Field>
        {formError && <p className="text-xs text-danger" role="alert">{formError}</p>}
      </form>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="quiet" onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="edit-key-form" loading={submitting}>Save changes</Button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------- revealed secret
function RevealedKeyModal({ revealed, title, onClose }: { revealed: TenantKeyCreated | null; title: string; onClose: () => void }) {
  return (
    <Modal open={revealed !== null} title={title} onClose={onClose} widthClass="max-w-lg">
      {revealed && (
        <div className="space-y-4">
          <div className="rounded-lg border border-amber/30 bg-amber/5 px-3 py-2.5 text-xs leading-relaxed text-amber">
            <span className="font-semibold">Store this secret now.</span> Aegis stores only an HMAC-SHA256 hash — the plaintext key
            cannot be retrieved again. Close this dialog and it is gone.
          </div>
          <div>
            <label className="field-label">API key</label>
            <div className="flex items-stretch gap-2">
              <code className="input flex-1 select-all overflow-x-auto whitespace-nowrap font-mono text-xs text-signal">
                {revealed.api_key}
              </code>
              <CopyButton value={revealed.api_key} label="Copy key" />
            </div>
          </div>
          <dl className="grid grid-cols-2 gap-2 text-xs">
            <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
              <dt className="text-faint">Tenant</dt>
              <dd className="mt-0.5 font-medium text-ink">{revealed.name}</dd>
            </div>
            <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
              <dt className="text-faint">Role</dt>
              <dd className="mt-0.5 font-medium capitalize text-ink">{revealed.role}</dd>
            </div>
            <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
              <dt className="text-faint">RPM</dt>
              <dd className="mt-0.5 font-mono text-ink">{revealed.rpm_limit}</dd>
            </div>
            <div className="rounded-lg border border-stroke bg-abyss/60 p-2.5">
              <dt className="text-faint">Daily budget</dt>
              <dd className="mt-0.5 font-mono text-ink">{revealed.daily_budget_usd === null ? "∞" : fmtUsd(revealed.daily_budget_usd)}</dd>
            </div>
          </dl>
          <div>
            <label className="field-label">Usage</label>
            <pre className="overflow-x-auto rounded-lg border border-stroke bg-abyss/70 p-3 font-mono text-[11px] leading-relaxed text-muted">{`Authorization: Bearer ${revealed.api_key}`}</pre>
          </div>
        </div>
      )}
      <div className="mt-4 flex justify-end">
        <Button variant="primary" onClick={onClose}>I've stored it</Button>
      </div>
    </Modal>
  );
}

