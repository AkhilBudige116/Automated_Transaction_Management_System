import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useMeta } from "../lib/hooks";
import { fmtDate, money, parseAmount, today } from "../lib/format";
import type { Account } from "../lib/types";
import { Alert, Badge, Empty, ErrorBox, errMsg, Field, Loading, Modal, PageHeader, useToast } from "../components/ui";

const TYPES = ["bank", "cash", "wallet", "upi", "card", "other"];

function AccountForm({ acct, onClose }: { acct?: Account; onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast(); const { isOwner } = useAuth(); const meta = useMeta();
  const [f, setF] = useState({ name: acct?.name ?? "", account_type: acct?.account_type ?? "bank", currency: acct?.currency ?? "INR", opening_balance: acct?.opening_balance ?? "0.00", opening_balance_date: acct?.opening_balance_date ?? today(), reason: "" });
  const [err, setErr] = useState<string | null>(null); const [fe, setFe] = useState<Record<string, string>>({});
  const obChanged = !!acct && (f.opening_balance !== acct.opening_balance || f.opening_balance_date !== acct.opening_balance_date);
  const m = useMutation({
    mutationFn: async () => {
      const ob = parseAmount(f.opening_balance.replace(/^-/, ""));
      if (!ob) throw new ApiError(422, "validation_error", "Opening balance must be a number with at most 2 decimals.", [{ field: "opening_balance", message: "Invalid amount" }]);
      const opening_balance = f.opening_balance.trim().startsWith("-") ? `-${ob}` : ob;
      if (!acct) return api("/accounts", { method: "POST", body: { name: f.name, account_type: f.account_type, currency: f.currency, opening_balance, opening_balance_date: f.opening_balance_date } });
      const body: Record<string, unknown> = { name: f.name, account_type: f.account_type };
      if (obChanged) Object.assign(body, { opening_balance, opening_balance_date: f.opening_balance_date, reason: f.reason });
      return api(`/accounts/${acct.id}`, { method: "PATCH", body });
    },
    onSuccess: () => { qc.invalidateQueries(); toast(acct ? "Account updated" : "Account created"); onClose(); },
    onError: (e) => { if (e instanceof ApiError) setFe(e.fieldErrors); setErr(errMsg(e)); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); setErr(null); setFe({}); m.mutate(); };
  return (
    <Modal title={acct ? "Edit account" : "New account"} onClose={onClose}>
      <form className="stack" onSubmit={submit}>
        {err && <Alert kind="bad">{err}</Alert>}
        <Field label="Name" error={fe.name}><input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div className="grid g2">
          <Field label="Type"><select value={f.account_type} onChange={(e) => setF({ ...f, account_type: e.target.value })}>{TYPES.map((t) => <option key={t}>{t}</option>)}</select></Field>
          <Field label="Currency"><select disabled={!!acct} value={f.currency} onChange={(e) => setF({ ...f, currency: e.target.value })}>{(meta.data?.currencies ?? ["INR"]).map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Opening balance" error={fe.opening_balance}><input inputMode="decimal" disabled={!!acct && !isOwner} value={f.opening_balance} onChange={(e) => setF({ ...f, opening_balance: e.target.value })} /></Field>
          <Field label="Opening balance date" error={fe.opening_balance_date}><input type="date" disabled={!!acct && !isOwner} required value={f.opening_balance_date} onChange={(e) => setF({ ...f, opening_balance_date: e.target.value })} /></Field>
        </div>
        {obChanged && <><Alert kind="warn">Changing the opening balance re-computes every running balance. This is audited and needs a reason.</Alert><Field label="Reason" error={fe.reason}><input required minLength={3} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field></>}
        <div className="row" style={{ justifyContent: "flex-end" }}><button type="button" className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={m.isPending}>{m.isPending ? "Saving…" : "Save"}</button></div>
      </form>
    </Modal>
  );
}

export default function Accounts() {
  const { canWrite, isOwner } = useAuth(); const toast = useToast(); const qc = useQueryClient();
  const [showArchived, setShowArchived] = useState(false);
  const q = useAccounts(showArchived);
  const [edit, setEdit] = useState<Account | "new" | null>(null);
  const archive = useMutation({
    mutationFn: (a: Account) => api(`/accounts/${a.id}`, { method: "PATCH", body: { status: a.status === "active" ? "archived" : "active" } }),
    onSuccess: () => { qc.invalidateQueries(); toast("Account updated"); }, onError: (e) => toast(errMsg(e), "bad"),
  });
  return (
    <>
      <PageHeader title="Accounts" sub="Every account keeps its own ledger and running balance." actions={<>
        <label className="row small"><input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />Show archived</label>
        {canWrite && <button className="btn primary" onClick={() => setEdit("new")}>+ New account</button>}</>} />
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : !q.data?.length ? (
        <div className="card"><Empty title="No accounts yet">{canWrite ? "Create your first account with its opening balance to start a ledger." : "Ask an editor or owner to create an account."}</Empty></div>
      ) : (
        <div className="grid g3">
          {q.data.map((a) => (
            <div className="card stack" key={a.id}>
              <div className="row between"><strong>{a.name}</strong><span className="row">{a.status === "archived" && <Badge>Archived</Badge>}<Badge kind="brand">{a.account_type}</Badge></span></div>
              <div><div className="muted small">Current balance</div><div className="num" style={{ fontSize: 24, fontWeight: 700, textAlign: "left" }}>{money(a.current_balance, a.currency)}</div></div>
              <div className="small muted">Opening {money(a.opening_balance, a.currency)} on {fmtDate(a.opening_balance_date)} · {a.transaction_count} transactions</div>
              <div className="row"><Link className="btn sm" to={`/ledger?account=${a.id}`}>Open ledger</Link>
                {canWrite && <button className="btn sm" onClick={() => setEdit(a)}>Edit</button>}
                {isOwner && <button className="btn sm" onClick={() => archive.mutate(a)}>{a.status === "active" ? "Archive" : "Restore"}</button>}</div>
            </div>
          ))}
        </div>
      )}
      {edit && <AccountForm acct={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} />}
    </>
  );
}
