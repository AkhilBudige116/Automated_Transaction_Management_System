import { useCallback, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useCategories, useMeta, useWs } from "../lib/hooks";
import { fmtDateTime, titleCase } from "../lib/format";
import type { AuditEvent, Category, Member, Paged, Role, WorkspaceDetail } from "../lib/types";
import { Alert, Badge, Empty, ErrorBox, errMsg, Field, Loading, Modal, PageHeader, Pager, useToast } from "../components/ui";

function Profile() {
  const { user, membership } = useAuth(); const toast = useToast();
  const [cur, setCur] = useState(""); const [pw, setPw] = useState(""); const [err, setErr] = useState<string | null>(null);
  const m = useMutation({ mutationFn: () => api("/auth/change-password", { method: "POST", body: { current_password: cur, new_password: pw } }), onSuccess: () => { toast("Password changed"); setCur(""); setPw(""); setErr(null); }, onError: (e) => setErr(errMsg(e)) });
  return (
    <div className="grid g2">
      <div className="card"><h2>Your account</h2><p><strong>{user?.full_name}</strong><br />{user?.email}</p><p className="muted">Role in {membership?.workspace_name}: <Badge kind="brand">{membership?.role}</Badge>{membership?.role === "viewer" && <> · export {membership.can_export ? "allowed" : "not allowed"}</>}</p></div>
      <form className="card stack" onSubmit={(e: FormEvent) => { e.preventDefault(); m.mutate(); }}><h2>Change password</h2>{err && <Alert kind="bad">{err}</Alert>}
        <Field label="Current password"><input type="password" required autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
        <Field label="New password (10+ characters, letter and digit)"><input type="password" required minLength={10} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <div><button className="btn primary" disabled={m.isPending}>Update password</button></div></form>
    </div>
  );
}

function Categories() {
  const { canWrite } = useAuth(); const toast = useToast(); const qc = useQueryClient();
  const q = useCategories(true); const [name, setName] = useState(""); const [type, setType] = useState("expense");
  const add = useMutation({ mutationFn: () => api("/categories", { method: "POST", body: { name, type } }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["categories"] }); setName(""); toast("Category added"); }, onError: (e) => toast(errMsg(e), "bad") });
  const upd = useMutation({ mutationFn: (v: { id: string; status: string }) => api(`/categories/${v.id}`, { method: "PATCH", body: { status: v.status } }), onSuccess: () => qc.invalidateQueries({ queryKey: ["categories"] }), onError: (e) => toast(errMsg(e), "bad") });
  return (
    <div className="card stack">
      {canWrite && <form className="row" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}><Field label="New category"><input required value={name} onChange={(e) => setName(e.target.value)} maxLength={120} /></Field>
        <Field label="Type"><select value={type} onChange={(e) => setType(e.target.value)}>{["income", "expense", "transfer", "other"].map((t) => <option key={t}>{t}</option>)}</select></Field><button className="btn primary" style={{ alignSelf: "end" }} disabled={add.isPending}>Add</button></form>}
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : <div className="tbl"><table><thead><tr><th>Name</th><th>Type</th><th>Status</th><th /></tr></thead><tbody>
        {q.data?.map((c: Category) => <tr key={c.id}><td>{c.name}</td><td>{c.type}</td><td><Badge kind={c.status === "active" ? "ok" : undefined}>{c.status}</Badge></td><td>{canWrite && <button className="btn sm" onClick={() => upd.mutate({ id: c.id, status: c.status === "active" ? "archived" : "active" })}>{c.status === "active" ? "Archive" : "Restore"}</button>}</td></tr>)}</tbody></table></div>}
    </div>
  );
}

function WorkspaceTab() {
  const ws = useWs(); const qc = useQueryClient(); const toast = useToast(); const meta = useMeta();
  const q = useQuery({ queryKey: ["workspace", ws], queryFn: () => api<WorkspaceDetail>("/workspaces/current") });
  const [f, setF] = useState<{ name: string; timezone: string; base_currency: string; retention_days: string; evidence_retention_days: string } | null>(null);
  const [confirmName, setConfirmName] = useState(""); const [err, setErr] = useState<string | null>(null);
  const w = q.data; if (w && !f) setF({ name: w.name, timezone: w.timezone, base_currency: w.base_currency, retention_days: String(w.retention_days ?? ""), evidence_retention_days: String(w.evidence_retention_days ?? "") });
  const save = useMutation({
    mutationFn: () => api("/workspaces/current", { method: "PATCH", body: { name: f!.name, timezone: f!.timezone, base_currency: f!.base_currency, retention_days: f!.retention_days ? Number(f!.retention_days) : null, evidence_retention_days: f!.evidence_retention_days ? Number(f!.evidence_retention_days) : null } }),
    onSuccess: () => { qc.invalidateQueries(); toast("Workspace updated"); setErr(null); }, onError: (e) => setErr(errMsg(e)),
  });
  const del = useMutation({ mutationFn: () => api("/workspaces/current/deletion-request", { method: "POST", body: { confirm_name: confirmName } }), onSuccess: () => { qc.invalidateQueries(); toast("Deletion requested"); }, onError: (e) => toast(errMsg(e), "bad") });
  if (q.isLoading || !f) return <Loading />; if (q.error) return <ErrorBox error={q.error} />;
  return (
    <div className="stack">
      <form className="card stack" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}><h2>Workspace</h2>{err && <Alert kind="bad">{err}</Alert>}
        <div className="grid g2"><Field label="Name"><input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Timezone (IANA)"><input required value={f.timezone} onChange={(e) => setF({ ...f, timezone: e.target.value })} placeholder="Asia/Kolkata" /></Field>
          <Field label="Base currency"><select value={f.base_currency} onChange={(e) => setF({ ...f, base_currency: e.target.value })}>{(meta.data?.currencies ?? [f.base_currency]).map((c) => <option key={c}>{c}</option>)}</select></Field><span />
          <Field label="Record retention (days, blank = keep)"><input type="number" min={30} value={f.retention_days} onChange={(e) => setF({ ...f, retention_days: e.target.value })} /></Field>
          <Field label="Evidence retention (days, blank = keep)"><input type="number" min={30} value={f.evidence_retention_days} onChange={(e) => setF({ ...f, evidence_retention_days: e.target.value })} /></Field></div>
        <div><button className="btn primary" disabled={save.isPending}>Save workspace</button></div></form>
      <div className="card stack"><h2>Danger zone</h2>{w?.deletion_requested_at ? <Alert kind="warn">Deletion was requested on {fmtDateTime(w.deletion_requested_at)}.</Alert> : <>
        <p className="muted">Request deletion of this workspace and its data. Type the workspace name to confirm.</p>
        <div className="row"><input style={{ maxWidth: 280, marginTop: 0 }} aria-label="Workspace name to confirm" value={confirmName} onChange={(e) => setConfirmName(e.target.value)} /><button className="btn danger" disabled={confirmName !== w?.name || del.isPending} onClick={() => del.mutate()}>Request deletion</button></div></>}</div>
    </div>
  );
}

function Members() {
  const ws = useWs(); const qc = useQueryClient(); const toast = useToast(); const { user } = useAuth();
  const q = useQuery({ queryKey: ["members", ws], queryFn: () => api<Member[]>("/workspaces/current/members") });
  const [inv, setInv] = useState(false); const [f, setF] = useState({ email: "", full_name: "", role: "viewer" as Role, can_export: false }); const [err, setErr] = useState<string | null>(null);
  const closeInvite = useCallback(() => setInv(false), []);
  const [created, setCreated] = useState<{ invite_token: string; invite_url: string } | null>(null);
  const invite = useMutation({
    mutationFn: () => api<{ invite_token: string; invite_url: string }>("/workspaces/current/members", { method: "POST", body: { ...f, can_export: f.role === "viewer" ? f.can_export : undefined } }),
    onSuccess: (r) => { setCreated(r); qc.invalidateQueries({ queryKey: ["members"] }); setErr(null); }, onError: (e) => setErr(errMsg(e)),
  });
  const upd = useMutation({ mutationFn: (v: { id: string; body: Record<string, unknown> }) => api(`/workspaces/current/members/${v.id}`, { method: "PATCH", body: v.body }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["members"] }); toast("Member updated"); }, onError: (e) => toast(errMsg(e), "bad") });
  const link = created ? `${window.location.origin}/accept-invite?token=${encodeURIComponent(created.invite_token)}` : "";
  return (
    <div className="card stack">
      <div className="row between"><h2>Members</h2><button className="btn primary" onClick={() => { setInv(true); setCreated(null); setErr(null); }}>Invite member</button></div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : <div className="tbl"><table><thead><tr><th>Name</th><th>Role</th><th>Status</th><th>Export</th><th>Last sign-in</th><th /></tr></thead><tbody>
        {q.data?.map((m) => <tr key={m.user_id}><td>{m.full_name}<div className="small muted">{m.email}</div></td>
          <td><select aria-label={`Role for ${m.email}`} value={m.role} disabled={m.user_id === user?.id} onChange={(e) => upd.mutate({ id: m.user_id, body: { role: e.target.value } })} style={{ marginTop: 0 }}><option>owner</option><option>editor</option><option>viewer</option></select></td>
          <td><Badge kind={m.status === "active" ? "ok" : m.status === "invited" ? "warn" : undefined}>{m.status}</Badge></td>
          <td>{m.role === "viewer" ? <input type="checkbox" aria-label={`Export for ${m.email}`} checked={m.can_export} onChange={(e) => upd.mutate({ id: m.user_id, body: { can_export: e.target.checked } })} /> : "✓"}</td>
          <td className="small">{m.last_login_at ? fmtDateTime(m.last_login_at) : "never"}</td>
          <td>{m.user_id !== user?.id && m.status !== "invited" && <button className="btn sm" onClick={() => upd.mutate({ id: m.user_id, body: { status: m.status === "active" ? "inactive" : "active" } })}>{m.status === "active" ? "Deactivate" : "Reactivate"}</button>}</td></tr>)}</tbody></table></div>}
      {inv && <Modal title="Invite a member" onClose={closeInvite}>
        {created ? <div className="stack"><Alert kind="ok">Invitation created. Share this link privately — it is shown only once and works one time.</Alert><input readOnly aria-label="Invitation link" value={link} onFocus={(e) => e.target.select()} /><div className="row"><button className="btn" onClick={() => navigator.clipboard?.writeText(link).then(() => toast("Copied"))}>Copy link</button><button className="btn primary" onClick={() => setInv(false)}>Done</button></div></div> : (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); invite.mutate(); }}>{err && <Alert kind="bad">{err}</Alert>}
            <Field label="Full name"><input required value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
            <Field label="Email"><input type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
            <Field label="Role"><select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Role })}><option value="viewer">Viewer — read only</option><option value="editor">Editor — upload, review, edit</option><option value="owner">Owner — full control</option></select></Field>
            {f.role === "viewer" && <label className="row"><input type="checkbox" checked={f.can_export} onChange={(e) => setF({ ...f, can_export: e.target.checked })} />Allow exporting data</label>}
            <div className="row" style={{ justifyContent: "flex-end" }}><button type="button" className="btn" onClick={() => setInv(false)}>Cancel</button><button className="btn primary" disabled={invite.isPending}>Create invitation</button></div></form>)}</Modal>}
    </div>
  );
}

function Audit() {
  const ws = useWs(); const [page, setPage] = useState(1); const [action, setAction] = useState(""); const [entity, setEntity] = useState("");
  const q = useQuery({ queryKey: ["audit", ws, page, action, entity], queryFn: () => api<Paged<AuditEvent>>("/audit-events", { query: { page, page_size: 25, action, entity_type: entity } }) });
  return (
    <div className="card stack"><h2>Audit log</h2>
      <div className="row"><Field label="Action contains"><input value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }} placeholder="e.g. transaction" /></Field><Field label="Entity type"><input value={entity} onChange={(e) => { setEntity(e.target.value); setPage(1); }} placeholder="e.g. account" /></Field></div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : !q.data?.items.length ? <Empty title="No events" /> : <><div className="tbl"><table><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Entity</th><th>Reason</th></tr></thead><tbody>
        {q.data.items.map((e) => <tr key={e.id}><td className="small">{fmtDateTime(e.created_at)}</td><td>{e.actor_name ?? "system"}</td><td>{titleCase(e.action.replace(".", " "))}</td><td className="small">{e.entity_type}{e.entity_id ? ` ${e.entity_id.slice(0, 8)}` : ""}</td><td className="small">{e.reason}</td></tr>)}</tbody></table></div>
        <Pager page={q.data.page} pageSize={q.data.page_size} total={q.data.total} onPage={setPage} /></>}
    </div>
  );
}

export default function Settings() {
  const { isOwner } = useAuth(); const [tab, setTab] = useState("profile");
  const tabs: [string, string][] = [["profile", "Profile"], ["categories", "Categories"], ...(isOwner ? [["workspace", "Workspace"], ["members", "Members"], ["audit", "Audit log"]] as [string, string][] : [])];
  return (
    <>
      <PageHeader title={isOwner ? "Settings" : "Profile"} />
      <div className="tabs" role="tablist">{tabs.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "profile" ? <Profile /> : tab === "categories" ? <Categories /> : tab === "workspace" ? <WorkspaceTab /> : tab === "members" ? <Members /> : <Audit />}
    </>
  );
}
