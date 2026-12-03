import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, clearToken, setToken, UNAUTHORIZED_EVENT } from "../lib/api";
import type { Role, TenantKey } from "../lib/types";
import { AuthContext, type AuthContextValue } from "./auth-context";

const ROLE_RANK: Record<string, number> = { viewer: 0, auditor: 1, operator: 2, admin: 3 };

export function roleAtLeast(role: string | undefined, minimum: string): boolean {
  return (ROLE_RANK[role ?? ""] ?? 0) >= (ROLE_RANK[minimum] ?? 999);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<TenantKey | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const logout = useCallback(() => {
    clearToken();
    setSession(null);
  }, []);

  const login = useCallback(async (key: string): Promise<TenantKey> => {
    const trimmed = key.trim();
    if (!trimmed.startsWith("sk-aegis-")) {
      throw new Error("Keys must start with 'sk-aegis-'.");
    }
    setToken(trimmed);
    try {
      const identity = await api.me();
      setSession(identity);
      return identity;
    } catch (error) {
      clearToken();
      setSession(null);
      throw error;
    }
  }, []);

  const refresh = useCallback(async () => {
    try {
      const identity = await api.me();
      setSession(identity);
    } catch {
      setSession(null);
      clearToken();
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const identity = await api.me();
        if (!cancelled) setSession(identity);
      } catch {
        if (!cancelled) setSession(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const handler = () => {
      // Only auto-logout if we currently believe we're authenticated;
      // failed verify on mount handles the rest.
      setSession((current) => {
        if (current) {
          clearToken();
          return null;
        }
        return current;
      });
    };
    window.addEventListener(UNAUTHORIZED_EVENT, handler);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, handler);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      loading,
      role: (session?.role ?? null) as Role | null,
      isAdmin: roleAtLeast(session?.role, "admin"),
      canOperate: roleAtLeast(session?.role, "operator"),
      canAudit: roleAtLeast(session?.role, "auditor"),
      login,
      logout,
      refresh,
    }),
    [session, loading, login, logout, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
