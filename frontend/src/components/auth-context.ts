import { createContext } from "react";
import type { Role, TenantKey } from "../lib/types";

export interface AuthContextValue {
  session: TenantKey | null;
  loading: boolean;
  role: Role | null;
  isAdmin: boolean;
  canOperate: boolean;
  canAudit: boolean;
  login: (key: string) => Promise<TenantKey>;
  logout: () => void;
  refresh: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);
