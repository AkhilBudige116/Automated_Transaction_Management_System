import type { TokenResponse } from "./types";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown, public requestId?: string) {
    super(message);
  }
  /** field -> message map for 422 validation errors */
  get fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    if (this.code === "validation_error" && Array.isArray(this.details)) {
      for (const d of this.details as { field?: string; message?: string }[]) if (d.field) out[d.field.replace(/^body\./, "")] = d.message ?? "Invalid";
    }
    return out;
  }
}

const safe = {
  get(k: string): string | null { try { return localStorage.getItem(k); } catch { return null; } },
  set(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* storage unavailable */ } },
  del(k: string) { try { localStorage.removeItem(k); } catch { /* storage unavailable */ } },
};

// Access token lives in memory only; the rotating refresh token is persisted so a reload keeps the session.
let accessToken: string | null = null;
let onAuthLost: (() => void) | null = null;

export const session = {
  get refreshToken() { return safe.get("atms.refresh"); },
  get workspaceId() { return safe.get("atms.workspace"); },
  setWorkspace(id: string | null) { id ? safe.set("atms.workspace", id) : safe.del("atms.workspace"); },
  setTokens(t: Pick<TokenResponse, "access_token" | "refresh_token">) { accessToken = t.access_token; safe.set("atms.refresh", t.refresh_token); },
  clear() { accessToken = null; safe.del("atms.refresh"); },
  get hasAccessToken() { return !!accessToken; },
  onAuthLost(fn: () => void) { onAuthLost = fn; },
};

export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);

let refreshing: Promise<boolean> | null = null;
async function refresh(): Promise<boolean> {
  const rt = session.refreshToken;
  if (!rt) return false;
  refreshing ??= (async () => {
    try {
      const r = await fetch("/api/v1/auth/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: rt }) });
      if (!r.ok) return false;
      session.setTokens(await r.json());
      return true;
    } catch { return false; } finally { setTimeout(() => { refreshing = null; }, 0); }
  })();
  return refreshing;
}

export type Query = Record<string, string | number | boolean | null | undefined>;
export function qs(q?: Query): string {
  if (!q) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

interface Opts { method?: string; query?: Query; body?: unknown; form?: FormData; idempotencyKey?: string; noAuth?: boolean; noWorkspace?: boolean; raw?: boolean; signal?: AbortSignal }

async function parseError(r: Response): Promise<ApiError> {
  let body: any = null;
  try { body = await r.json(); } catch { /* not json */ }
  const e = body?.error;
  return new ApiError(r.status, e?.code ?? `http_${r.status}`, e?.message ?? r.statusText ?? "Request failed", e?.details, e?.request_id);
}

async function send(path: string, o: Opts, retry = true): Promise<Response> {
  const headers: Record<string, string> = {};
  if (!o.noAuth && accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (!o.noWorkspace && session.workspaceId) headers["X-Workspace-Id"] = session.workspaceId;
  if (o.idempotencyKey) headers["Idempotency-Key"] = o.idempotencyKey;
  let body: BodyInit | undefined;
  if (o.form) body = o.form;
  else if (o.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(o.body); }
  let r: Response;
  try {
    r = await fetch(`/api/v1${path}${qs(o.query)}`, { method: o.method ?? "GET", headers, body, signal: o.signal });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "network_error", "Cannot reach the server. Check your connection and try again.");
  }
  if (r.status === 401 && retry && !o.noAuth && (await refresh())) return send(path, o, false);
  if (r.status === 401 && !o.noAuth) { session.clear(); onAuthLost?.(); }
  if (!r.ok) throw await parseError(r);
  return r;
}

export async function api<T = unknown>(path: string, o: Opts = {}): Promise<T> {
  const r = await send(path, o);
  if (r.status === 204 || r.status === 202 && !r.headers.get("content-length")) return undefined as T;
  const ct = r.headers.get("content-type") ?? "";
  return (ct.includes("json") ? await r.json() : undefined) as T;
}

/** Fetch a binary file (XLSX/JSON export) with auth and trigger a browser download. */
export async function download(path: string, query?: Query, fallbackName = "download"): Promise<string> {
  const r = await send(path, { query });
  const cd = r.headers.get("content-disposition") ?? "";
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
  const name = m ? decodeURIComponent(m[1]) : fallbackName;
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return name;
}

/** Upload with progress (fetch has no upload progress, so XHR). */
export function upload<T>(path: string, form: FormData, onProgress?: (pct: number) => void, idempotencyKey?: string): Promise<T> {
  const doIt = (retry: boolean): Promise<T> => new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/v1${path}`);
    if (accessToken) x.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    if (session.workspaceId) x.setRequestHeader("X-Workspace-Id", session.workspaceId);
    if (idempotencyKey) x.setRequestHeader("Idempotency-Key", idempotencyKey);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(Math.round((e.loaded / e.total) * 100)); };
    x.onerror = () => reject(new ApiError(0, "network_error", "Upload failed: cannot reach the server."));
    x.onload = async () => {
      if (x.status === 401 && retry && (await refresh())) return doIt(false).then(resolve, reject);
      let body: any = null;
      try { body = JSON.parse(x.responseText); } catch { /* not json */ }
      if (x.status >= 200 && x.status < 300) return resolve(body as T);
      const e = body?.error;
      reject(new ApiError(x.status, e?.code ?? `http_${x.status}`, e?.message ?? "Upload failed", e?.details, e?.request_id));
    };
    x.send(form);
  });
  return doIt(true);
}

export async function restoreSession(): Promise<boolean> {
  if (session.hasAccessToken) return true;
  return refresh();
}
