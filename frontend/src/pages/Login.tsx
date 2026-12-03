import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../components/useAuth";
import { Button } from "../components/Button";
import { Icon } from "../components/icons";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [reveal, setReveal] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(key);
      navigate("/", { replace: true });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Authentication failed";
      setError(message.includes("start") ? message : `${message}. Check the key and try again.`);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="relative flex min-h-full items-center justify-center overflow-hidden px-4 py-10">
      {/* scanline + glow backdrop */}
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute left-1/2 top-1/2 h-[520px] w-[520px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-signal/10 blur-3xl" />
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_120%,rgba(34,211,238,0.10),transparent_55%)]" />
      </div>

      <div className="relative w-full max-w-md animate-rise">
        <div className="panel overflow-hidden">
          <div className="relative border-b border-stroke px-6 py-6 text-center">
            <div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-xl border border-signal/30 bg-signal/10">
              <Icon.Shield width={24} height={24} className="text-signal" />
            </div>
            <p className="text-[10px] uppercase tracking-[0.3em] text-signal">Aegis Control Plane</p>
            <h1 className="mt-1.5 text-xl font-semibold tracking-tight text-ink">Mission Control</h1>
            <p className="mt-1.5 text-xs text-muted">Authenticate with a zero-trust gateway key</p>
          </div>

          <form onSubmit={onSubmit} className="space-y-4 px-6 py-6">
            <div>
              <label htmlFor="key" className="field-label">Aegis API key</label>
              <div className="relative">
                <input
                  id="key"
                  type={reveal ? "text" : "password"}
                  autoComplete="off"
                  spellCheck={false}
                  required
                  autoFocus
                  value={key}
                  onChange={(event) => setKey(event.target.value)}
                  placeholder="sk-aegis-…"
                  className="input pr-16 font-mono"
                  aria-invalid={Boolean(error)}
                />
                <button
                  type="button"
                  onClick={() => setReveal((value) => !value)}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-md px-2 py-1 text-[11px] text-faint transition-colors hover:bg-raised hover:text-ink"
                >
                  {reveal ? "Hide" : "Show"}
                </button>
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed text-faint">
                Only keys minted by Aegis-CP are accepted (<span className="font-mono text-muted">sk-aegis-</span> + high-entropy
                secret). Keys are hashed at rest; this value is sent solely as a bearer token for this session.
              </p>
            </div>

            {error && (
              <div className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger" role="alert">
                {error}
              </div>
            )}

            <Button type="submit" variant="primary" size="md" loading={submitting} className="w-full">
              <Icon.Bolt width={15} height={15} />
              Connect to control plane
            </Button>
          </form>

          <div className="flex items-center justify-between border-t border-stroke px-6 py-3 font-mono text-[10px] text-faint">
            <span>OpenAI-compatible · /v1</span>
            <span>zero-trust RBAC · HITL</span>
          </div>
        </div>

        <p className="mt-4 text-center text-[11px] leading-relaxed text-faint">
          First run? A bootstrap admin key is minted on startup. With <span className="font-mono">ADMIN_BOOTSTRAP_KEY</span> set it
          uses that value; otherwise read <span className="font-mono">.aegis_bootstrap_key</span> in the backend directory.
        </p>
      </div>
    </div>
  );
}
