import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ApiError } from "../lib/api";

type ToastKind = "ok" | "bad";
const ToastCtx = createContext<(msg: string, kind?: ToastKind) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<{ id: number; msg: string; kind: ToastKind }[]>([]);
  const push = useCallback((msg: string, kind: ToastKind = "ok") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, msg, kind }]);
    setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), 5000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast ${t.kind === "bad" ? "bad" : ""}`}>{t.msg}</div>)}
      </div>
    </ToastCtx.Provider>
  );
}

export const errMsg = (e: unknown): string => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "Something went wrong");

export function Spinner({ label = "Loading" }: { label?: string }) {
  return <span className="row" role="status"><span className="spin" aria-hidden /> <span className="muted">{label}…</span></span>;
}
export const Loading = () => <div className="empty"><Spinner /></div>;
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><strong>{title}</strong>{children && <div style={{ marginTop: 6 }}>{children}</div>}</div>;
}
export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="alert bad" role="alert">
      {errMsg(error)} {retry && <button className="btn sm" onClick={retry}>Retry</button>}
    </div>
  );
}
export const Alert = ({ kind = "info", children }: { kind?: "info" | "warn" | "bad" | "ok"; children: ReactNode }) => <div className={`alert ${kind}`} role={kind === "bad" ? "alert" : undefined}>{children}</div>;
export const Badge = ({ kind, children }: { kind?: "ok" | "warn" | "bad" | "brand"; children: ReactNode }) => <span className={`badge ${kind ?? ""}`}>{children}</span>;

export function Field({ label, error, children, className = "" }: { label: ReactNode; error?: string; children: ReactNode; className?: string }) {
  return <label className={`f ${error ? "invalid" : ""} ${className}`}>{label}{children}{error && <span className="err">{error}</span>}</label>;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("input,select,textarea,button")?.focus();
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("keydown", k); prev?.focus?.(); };
  }, [onClose]);
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={id} ref={ref} style={wide ? { maxWidth: 820 } : undefined}>
        <div className="row between"><h2 id={id}>{title}</h2><button className="btn sm" onClick={onClose} aria-label="Close">✕</button></div>
        {children}
      </div>
    </div>
  );
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="pager">
      <span className="muted small">{total === 0 ? "No results" : `${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} of ${total}`}</span>
      <span className="row">
        <button className="btn sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
        <span className="small">Page {page} / {pages}</span>
        <button className="btn sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
      </span>
    </div>
  );
}

export function PageHeader({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return <div className="top"><div><h1>{title}</h1>{sub && <div className="muted">{sub}</div>}</div><div className="row">{actions}</div></div>;
}

export function Confirm({ title, children, confirmLabel, danger, busy, onConfirm, onClose }: { title: string; children: ReactNode; confirmLabel: string; danger?: boolean; busy?: boolean; onConfirm: () => void; onClose: () => void }) {
  return (
    <Modal title={title} onClose={onClose}>
      <div className="stack">{children}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className={`btn ${danger ? "danger" : "primary"}`} disabled={busy} onClick={onConfirm}>{busy ? "Working…" : confirmLabel}</button>
        </div>
      </div>
    </Modal>
  );
}

export const dirBadge = (d: string) => <Badge kind={d === "CREDIT" ? "ok" : d === "DEBIT" ? "bad" : undefined}>{d === "CREDIT" ? "Credit" : d === "DEBIT" ? "Debit" : "Unknown"}</Badge>;
