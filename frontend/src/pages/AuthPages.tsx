import { useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { TokenResponse } from "../lib/types";
import { Alert, errMsg, Field } from "../components/ui";

const Frame = ({ title, children }: { title: string; children: ReactNode }) => (
  <div className="auth"><div className="card stack"><div><div className="brand" style={{ color: "var(--brand)", padding: 0 }}>◆ Ledgerly</div><h1>{title}</h1></div>{children}</div></div>
);
const policy = "At least 10 characters, with a letter and a digit.";

export function LoginPage() {
  const { login, user, ready } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [email, setEmail] = useState(""); const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const reg = useQuery({ queryKey: ["reg"], queryFn: () => api<{ registration_open: boolean }>("/auth/registration-status", { noAuth: true, noWorkspace: true }) });
  if (ready && user) return <Navigate to={(loc.state as any)?.from ?? "/"} replace />;
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await login(email, password); nav((loc.state as any)?.from ?? "/", { replace: true }); }
    catch (x) { setErr(x instanceof ApiError && x.status === 401 ? "Incorrect email or password." : errMsg(x)); } finally { setBusy(false); }
  };
  return (
    <Frame title="Sign in">
      <form className="stack" onSubmit={submit}>
        {err && <Alert kind="bad">{err}</Alert>}
        <Field label="Email"><input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Password"><input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        <button className="btn primary" disabled={busy} style={{ width: "100%", justifyContent: "center" }}>{busy ? "Signing in…" : "Sign in"}</button>
        <div className="row between small"><Link to="/forgot-password">Forgot password?</Link><Link to="/signup">Create account / Sign up</Link></div>
        {reg.data && !reg.data.registration_open && <div className="small muted">Open registration is closed. Use an invitation from a workspace owner.</div>}
      </form>
    </Frame>
  );
}

export function RegisterPage() {
  const { adopt } = useAuth();
  const nav = useNavigate();
  const [f, setF] = useState({ full_name: "", email: "", password: "", confirm_password: "", workspace_name: "My Workspace" });
  const [err, setErr] = useState<string | null>(null); const [fe, setFe] = useState<Record<string, string>>({}); const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null); setFe({});
    try { await adopt(await api<TokenResponse>("/auth/register", { method: "POST", body: f, noAuth: true, noWorkspace: true })); nav("/", { replace: true }); }
    catch (x) { if (x instanceof ApiError) setFe(x.fieldErrors); setErr(errMsg(x)); } finally { setBusy(false); }
  };
  return (
    <Frame title="Create your Ledgerly account">
      <form className="stack" onSubmit={submit}>
        {err && <Alert kind="bad">{err}</Alert>}
        <Field label="Your name" error={fe.full_name}><input required value={f.full_name} onChange={set("full_name")} /></Field>
        <Field label="Email" error={fe.email}><input type="email" required autoComplete="username" value={f.email} onChange={set("email")} /></Field>
        <Field label={`Password — ${policy}`} error={fe.password}><input type="password" required minLength={10} autoComplete="new-password" value={f.password} onChange={set("password")} /></Field>
        <Field label="Confirm password" error={fe.confirm_password}><input type="password" required minLength={10} autoComplete="new-password" value={f.confirm_password} onChange={set("confirm_password")} /></Field>
        <Field label="Workspace name" error={fe.workspace_name}><input required value={f.workspace_name} onChange={set("workspace_name")} /></Field>
        <button className="btn primary" disabled={busy}>{busy ? "Creating…" : "Create account"}</button>
        <Link to="/login" className="btn link">Back to sign in</Link>
      </form>
    </Frame>
  );
}

export function ForgotPage() {
  const [email, setEmail] = useState(""); const [done, setDone] = useState(false); const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(null);
    try { await api("/auth/password-reset/request", { method: "POST", body: { email }, noAuth: true, noWorkspace: true }); setDone(true); } catch (x) { setErr(errMsg(x)); }
  };
  return (
    <Frame title="Reset password">
      {done ? <Alert kind="ok">If that email has an account, a reset link has been sent. It expires shortly and works once.</Alert> : (
        <form className="stack" onSubmit={submit}>{err && <Alert kind="bad">{err}</Alert>}
          <Field label="Email"><input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <button className="btn primary">Send reset link</button></form>)}
      <Link to="/login">Back to sign in</Link>
    </Frame>
  );
}

export function ResetPage() {
  const [sp] = useSearchParams(); const nav = useNavigate();
  const [token, setToken] = useState(sp.get("token") ?? ""); const [pw, setPw] = useState(""); const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(null);
    try { await api("/auth/password-reset/confirm", { method: "POST", body: { token, new_password: pw }, noAuth: true, noWorkspace: true }); nav("/login", { replace: true }); } catch (x) { setErr(errMsg(x)); }
  };
  return (
    <Frame title="Choose a new password">
      <form className="stack" onSubmit={submit}>{err && <Alert kind="bad">{err}</Alert>}
        {!sp.get("token") && <Field label="Reset token"><input required value={token} onChange={(e) => setToken(e.target.value)} /></Field>}
        <Field label={`New password — ${policy}`}><input type="password" required minLength={10} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <button className="btn primary">Set password</button></form>
    </Frame>
  );
}

export function AcceptInvitePage() {
  const [sp] = useSearchParams(); const nav = useNavigate(); const { adopt } = useAuth();
  const [token, setToken] = useState(sp.get("token") ?? ""); const [pw, setPw] = useState(""); const [name, setName] = useState(""); const [err, setErr] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setErr(null);
    try { await adopt(await api<TokenResponse>("/auth/accept-invite", { method: "POST", body: { token, password: pw, full_name: name || undefined }, noAuth: true, noWorkspace: true })); nav("/", { replace: true }); } catch (x) { setErr(errMsg(x)); }
  };
  return (
    <Frame title="Accept invitation">
      <form className="stack" onSubmit={submit}>{err && <Alert kind="bad">{err}</Alert>}
        {!sp.get("token") && <Field label="Invitation token"><input required value={token} onChange={(e) => setToken(e.target.value)} /></Field>}
        <Field label="Your name (optional)"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label={`Password — ${policy}`}><input type="password" required minLength={10} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <button className="btn primary">Join workspace</button></form>
    </Frame>
  );
}
