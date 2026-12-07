import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, restoreSession, session } from "./api";
import type { Membership, Role, TokenResponse, User } from "./types";

interface AuthState {
  ready: boolean; user: User | null; memberships: Membership[]; membership: Membership | null;
  role: Role | null; isOwner: boolean; canWrite: boolean; canExport: boolean;
  login(email: string, password: string): Promise<void>;
  adopt(t: TokenResponse): Promise<void>;
  logout(): Promise<void>;
  switchWorkspace(id: string): void;
}
const Ctx = createContext<AuthState>(null as never);
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [memberships, setMemberships] = useState<Membership[]>([]);
  const [wsId, setWsId] = useState<string | null>(session.workspaceId);

  const loadMe = useCallback(async () => {
    const me = await api<{ user: User; memberships: Membership[] }>("/auth/me", { noWorkspace: true });
    setUser(me.user); setMemberships(me.memberships);
    const stored = session.workspaceId;
    const pick = me.memberships.find((m) => m.workspace_id === stored) ?? me.memberships[0];
    session.setWorkspace(pick?.workspace_id ?? null); setWsId(pick?.workspace_id ?? null);
  }, []);

  useEffect(() => {
    session.onAuthLost(() => { setUser(null); setMemberships([]); qc.clear(); });
    (async () => { try { if (await restoreSession()) await loadMe(); } catch { /* signed out */ } setReady(true); })();
  }, [loadMe, qc]);

  const adopt = useCallback(async (t: TokenResponse) => { session.setTokens(t); qc.clear(); await loadMe(); }, [loadMe, qc]);
  const login = useCallback(async (email: string, password: string) => {
    const t = await api<TokenResponse>("/auth/login", { method: "POST", body: { email, password }, noAuth: true, noWorkspace: true });
    await adopt(t);
  }, [adopt]);
  const logout = useCallback(async () => {
    const rt = session.refreshToken;
    try { if (rt) await api("/auth/logout", { method: "POST", body: { refresh_token: rt }, noWorkspace: true }); } catch { /* best effort */ }
    session.clear(); setUser(null); setMemberships([]); qc.clear();
  }, [qc]);
  const switchWorkspace = useCallback((id: string) => { session.setWorkspace(id); setWsId(id); qc.clear(); }, [qc]);

  const value = useMemo<AuthState>(() => {
    const membership = memberships.find((m) => m.workspace_id === wsId) ?? memberships[0] ?? null;
    const role = membership?.role ?? null;
    return {
      ready, user, memberships, membership, role, isOwner: role === "owner", canWrite: role === "owner" || role === "editor",
      canExport: !!membership && (role !== "viewer" || membership.can_export), login, adopt, logout, switchWorkspace,
    };
  }, [ready, user, memberships, wsId, login, adopt, logout, switchWorkspace]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
