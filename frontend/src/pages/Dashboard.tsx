import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useAccounts, useWs } from "../lib/hooks";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtMonth, money, thisMonth } from "../lib/format";
import type { Transaction } from "../lib/types";
import { Empty, ErrorBox, Loading, PageHeader } from "../components/ui";

interface Dash {
  month: string; timezone: string;
  accounts: { id: string; name: string; currency: string; opening_balance: string; credits: string; debits: string; net: string; closing_balance: string; current_balance: string }[];
  totals_by_currency: { currency: string; opening_balance: string; credits: string; debits: string; net: string; closing_balance: string }[];
  trend: { month: string; credits: string; debits: string }[];
  recent_transactions: Transaction[]; pending_review_count: number; failed_jobs_count: number;
}

// Bar heights are purely visual; every displayed amount is the server's decimal string.
const px = (v: string) => Number(v);

export default function Dashboard() {
  const ws = useWs(); const nav = useNavigate(); const { canWrite } = useAuth();
  const [month, setMonth] = useState(thisMonth()); const [account, setAccount] = useState("");
  const accounts = useAccounts();
  const q = useQuery({ queryKey: ["dashboard", ws, month, account], queryFn: () => api<Dash>("/dashboard", { query: { month, account_id: account } }) });
  const d = q.data;
  const max = d ? Math.max(1, ...d.trend.flatMap((t) => [px(t.credits), px(t.debits)])) : 1;
  return (
    <>
      <PageHeader title="Dashboard" sub={d ? `${fmtMonth(d.month)} · ${d.timezone}` : undefined} actions={<>
        <select aria-label="Account" value={account} onChange={(e) => setAccount(e.target.value)} style={{ width: 180, marginTop: 0 }}><option value="">All accounts</option>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>
        <input aria-label="Month" type="month" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} style={{ width: 160, marginTop: 0 }} /></>} />
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : d && (
        <div className="stack">
          {(d.pending_review_count > 0 || d.failed_jobs_count > 0) && canWrite && (
            <div className="alert warn row between"><span>{d.pending_review_count > 0 && <><strong>{d.pending_review_count}</strong> extracted transaction(s) waiting for your review. </>}{d.failed_jobs_count > 0 && <><strong>{d.failed_jobs_count}</strong> upload(s) failed processing.</>}</span><Link className="btn sm" to="/review">Open review queue</Link></div>
          )}
          {!d.accounts.length ? <div className="card"><Empty title="No accounts yet"><Link to="/accounts">Create an account</Link> to start recording transactions.</Empty></div> : (
            <>
              <div className="grid g4">
                {d.totals_by_currency.map((t) => (<>
                  <div className="card stat" key={t.currency + "o"}><div className="label">Opening ({t.currency})</div><div className="value num" style={{ textAlign: "left" }}>{money(t.opening_balance, t.currency)}</div></div>
                  <div className="card stat" key={t.currency + "c"}><div className="label">Credits</div><div className="value credit num" style={{ textAlign: "left" }}>{money(t.credits, t.currency)}</div></div>
                  <div className="card stat" key={t.currency + "d"}><div className="label">Debits</div><div className="value debit num" style={{ textAlign: "left" }}>{money(t.debits, t.currency)}</div></div>
                  <div className="card stat" key={t.currency + "x"}><div className="label">Closing</div><div className="value num" style={{ textAlign: "left" }}>{money(t.closing_balance, t.currency)}</div></div></>))}
              </div>
              <div className="grid g2">
                <div className="card"><h2>Last 6 months</h2>
                  <div className="chart" role="img" aria-label="Credits and debits for the last six months">
                    {d.trend.map((t) => (<div className="col" key={t.month} title={`${fmtMonth(t.month)} — credits ${t.credits}, debits ${t.debits}`}>
                      <div className="pair"><i style={{ height: `${(px(t.credits) / max) * 100}%`, background: "var(--ok)" }} /><i style={{ height: `${(px(t.debits) / max) * 100}%`, background: "var(--bad)" }} /></div>
                      <span className="small muted">{fmtMonth(t.month).split(" ")[0]}</span></div>))}
                  </div>
                  <div className="small muted row"><span><span className="credit">■</span> Credits</span><span><span className="debit">■</span> Debits</span></div>
                </div>
                <div className="card"><h2>Accounts</h2><div className="tbl"><table><thead><tr><th>Account</th><th className="num">Credits</th><th className="num">Debits</th><th className="num">Closing</th></tr></thead>
                  <tbody>{d.accounts.map((a) => <tr key={a.id} className="clickable" onClick={() => nav(`/ledger?account=${a.id}`)}><td>{a.name}</td><td className="num credit">{money(a.credits, a.currency)}</td><td className="num debit">{money(a.debits, a.currency)}</td><td className="num"><strong>{money(a.closing_balance, a.currency)}</strong></td></tr>)}</tbody></table></div></div>
              </div>
              <div className="card"><div className="row between"><h2>Recent transactions</h2><Link to="/ledger">View ledger</Link></div>
                {!d.recent_transactions.length ? <Empty title="No transactions yet" /> : (
                  <div className="tbl"><table><thead><tr><th>Date</th><th>Account</th><th>Description</th><th className="num">Credit</th><th className="num">Debit</th></tr></thead>
                    <tbody>{d.recent_transactions.map((t) => <tr key={t.id} className="clickable" onClick={() => nav(`/transactions/${t.id}`)}><td>{fmtDate(t.transaction_date_local)}</td><td>{t.account_name}</td><td>{t.counterparty ?? t.description ?? "—"}</td><td className="num credit">{money(t.credit, t.currency)}</td><td className="num debit">{money(t.debit, t.currency)}</td></tr>)}</tbody></table></div>)}
              </div>
            </>
          )}
        </div>
      )}
    </>
  );
}
