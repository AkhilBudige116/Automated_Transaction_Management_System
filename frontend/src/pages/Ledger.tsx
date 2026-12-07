import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { api, download } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useCategories, useMeta, useWs } from "../lib/hooks";
import { fmtDate, money } from "../lib/format";
import type { Account, Paged, Transaction } from "../lib/types";
import { Badge, Empty, ErrorBox, Field, Loading, PageHeader, Pager, useToast, errMsg } from "../components/ui";
import TxnForm from "../components/TxnForm";

interface LedgerRes extends Paged<Transaction> { account: Account; date_from: string | null; date_to: string | null; opening_balance: string; closing_balance: string; total_credits: string; total_debits: string }

export default function Ledger() {
  const ws = useWs(); const nav = useNavigate(); const toast = useToast(); const { canWrite, canExport } = useAuth();
  const [sp, setSp] = useSearchParams();
  const accounts = useAccounts(); const cats = useCategories(); const meta = useMeta();
  const accountId = sp.get("account") ?? accounts.data?.[0]?.id ?? "";
  const get = (k: string) => sp.get(k) ?? "";
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); v ? n.set(k, v) : n.delete(k); if (k !== "page") n.delete("page"); setSp(n, { replace: true }); };
  const [qText, setQText] = useState(get("q"));
  const [adding, setAdding] = useState(false);
  const page = Number(get("page") || 1);
  const params = { date_from: get("from"), date_to: get("to"), q: get("q"), direction: get("direction"), category_id: get("category"), payment_mode: get("mode"), amount_min: get("min"), amount_max: get("max"), status: get("status"), order: get("order") || "asc", page, page_size: 50 };
  const q = useQuery({ queryKey: ["ledger", ws, accountId, params], queryFn: () => api<LedgerRes>(`/accounts/${accountId}/ledger`, { query: params }), enabled: !!accountId, placeholderData: keepPreviousData });
  const d = q.data; const cur = d?.account.currency ?? "INR";
  const exportXlsx = async () => {
    try { await download("/exports/ledger", { account_id: accountId, date_from: get("from"), date_to: get("to"), category_id: get("category"), direction: get("direction"), q: get("q") }, "ledger.xlsx"); toast("Export downloaded"); }
    catch (e) { toast(errMsg(e), "bad"); }
  };
  return (
    <>
      <PageHeader title="Ledger" sub="Running balance is calculated from the opening balance; filters never change it." actions={<>
        {canExport && <button className="btn" onClick={exportXlsx} disabled={!accountId}>Export Excel</button>}
        {canWrite && <button className="btn primary" onClick={() => setAdding(true)} disabled={!accountId}>+ Add transaction</button>}</>} />
      <div className="card">
        <form className="filters" onSubmit={(e) => { e.preventDefault(); set("q", qText); }} role="search">
          <Field label="Account"><select value={accountId} onChange={(e) => set("account", e.target.value)}>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
          <Field label="From"><input type="date" value={get("from")} onChange={(e) => set("from", e.target.value)} /></Field>
          <Field label="To"><input type="date" value={get("to")} onChange={(e) => set("to", e.target.value)} /></Field>
          <Field label="Direction"><select value={get("direction")} onChange={(e) => set("direction", e.target.value)}><option value="">All</option><option value="CREDIT">Credit</option><option value="DEBIT">Debit</option></select></Field>
          <Field label="Category"><select value={get("category")} onChange={(e) => set("category", e.target.value)}><option value="">All</option>{cats.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Payment mode"><select value={get("mode")} onChange={(e) => set("mode", e.target.value)}><option value="">All</option>{meta.data?.payment_modes.map((m) => <option key={m}>{m}</option>)}</select></Field>
          <Field label="Min amount"><input inputMode="decimal" value={get("min")} onChange={(e) => set("min", e.target.value)} /></Field>
          <Field label="Max amount"><input inputMode="decimal" value={get("max")} onChange={(e) => set("max", e.target.value)} /></Field>
          <Field label="Status"><select value={get("status")} onChange={(e) => set("status", e.target.value)}><option value="">All</option><option value="POSTED">Posted</option><option value="REVERSED">Reversed</option></select></Field>
          <Field label="Order"><select value={get("order") || "asc"} onChange={(e) => set("order", e.target.value)}><option value="asc">Oldest first</option><option value="desc">Newest first</option></select></Field>
          <Field label="Search"><input type="search" placeholder="Name, reference, amount…" value={qText} onChange={(e) => setQText(e.target.value)} /></Field>
          <div className="row"><button className="btn">Search</button><button type="button" className="btn" onClick={() => { setQText(""); setSp(accountId ? { account: accountId } : {}); }}>Clear</button></div>
        </form>
        {!accounts.isLoading && !accounts.data?.length ? <Empty title="No accounts yet">Create an account first.</Empty> : q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : d && (
          <>
            <div className="row between small" style={{ marginBottom: 8 }}>
              <span>Opening <strong className="num">{money(d.opening_balance, cur)}</strong> · Credits <strong className="credit num">{money(d.total_credits, cur)}</strong> · Debits <strong className="debit num">{money(d.total_debits, cur)}</strong> · Closing <strong className="num">{money(d.closing_balance, cur)}</strong></span>
              {q.isFetching && <span className="muted">Updating…</span>}
            </div>
            <div className="tbl"><table aria-label="Ledger">
              <thead><tr><th>Date</th><th>Description</th><th>Reference</th><th>Mode</th><th>Category</th><th className="num">Credit</th><th className="num">Debit</th><th className="num">Balance</th></tr></thead>
              <tbody>
                <tr className="balance-row"><td colSpan={7}>Opening balance{d.date_from ? ` · ${fmtDate(d.date_from)}` : ""}</td><td className="num">{money(d.opening_balance, cur)}</td></tr>
                {!d.items.length && <tr><td colSpan={8}><Empty title="No transactions match" /></td></tr>}
                {d.items.map((t) => (
                  <tr key={t.id} className={`clickable ${t.status === "REVERSED" ? "reversed" : ""}`} onClick={() => nav(`/transactions/${t.id}`)}>
                    <td>{fmtDate(t.transaction_date_local)}{t.time_known && <div className="small muted">{t.transaction_time_local}</div>}</td>
                    <td>{t.counterparty ?? t.description ?? "—"}{t.reversal_of_id && <> <Badge kind="warn">reversal</Badge></>}{t.source === "EVIDENCE" && <> <Badge kind="brand">scan</Badge></>}{t.counterparty && t.description && <div className="small muted">{t.description}</div>}</td>
                    <td className="small">{t.reference_id ?? ""}</td><td className="small">{t.payment_mode ?? ""}</td><td className="small">{t.category_name ?? ""}</td>
                    <td className="num credit">{money(t.credit, t.currency)}</td><td className="num debit">{money(t.debit, t.currency)}</td><td className="num"><strong>{money(t.running_balance, t.currency)}</strong></td>
                  </tr>))}
                <tr className="balance-row"><td colSpan={7}>Closing balance{d.date_to ? ` · ${fmtDate(d.date_to)}` : ""}</td><td className="num">{money(d.closing_balance, cur)}</td></tr>
              </tbody></table></div>
            <Pager page={d.page} pageSize={d.page_size} total={d.total} onPage={(p) => set("page", String(p))} />
          </>)}
      </div>
      {adding && <TxnForm defaultAccountId={accountId} onClose={() => setAdding(false)} onSaved={(t) => { setAdding(false); toast("Transaction posted"); nav(`/transactions/${t.id}`); }} />}
    </>
  );
}
