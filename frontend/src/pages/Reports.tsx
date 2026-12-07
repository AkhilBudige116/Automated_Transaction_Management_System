import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, download } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useWs } from "../lib/hooks";
import { fmtMonth, money, monthBounds, thisMonth } from "../lib/format";
import { Empty, ErrorBox, errMsg, Field, Loading, PageHeader, useToast } from "../components/ui";

interface Month { month: string; opening_balance: string; credits: string; debits: string; net: string; closing_balance: string; transaction_count: number }
interface Report {
  date_from: string; date_to: string; timezone: string;
  accounts: { account_id: string; account_name: string; currency: string; opening_balance: string; total_credits: string; total_debits: string; net: string; closing_balance: string; months: Month[] }[];
  categories: { category_id: string | null; category_name: string; category_type: string | null; currency: string; credits: string; debits: string; net: string; transaction_count: number }[];
}

export default function Reports() {
  const ws = useWs(); const toast = useToast(); const { canExport } = useAuth(); const accounts = useAccounts();
  const b = monthBounds(thisMonth());
  const [from, setFrom] = useState(b.from); const [to, setTo] = useState(b.to); const [account, setAccount] = useState("");
  const q = useQuery({ queryKey: ["report", ws, from, to, account], queryFn: () => api<Report>("/reports/monthly", { query: { date_from: from, date_to: to, account_id: account } }), enabled: !!from && !!to && from <= to });
  const exp = async () => { try { await download("/exports/monthly-summary", { date_from: from, date_to: to, account_id: account }, "monthly-summary.xlsx"); toast("Report downloaded"); } catch (e) { toast(errMsg(e), "bad"); } };
  return (
    <>
      <PageHeader title="Monthly reports" sub="Totals reconcile exactly with each account ledger for the same period." actions={canExport && <button className="btn" onClick={exp} disabled={!q.data}>Export Excel</button>} />
      <div className="card"><div className="filters">
        <Field label="From"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To"><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
        <Field label="Account"><select value={account} onChange={(e) => setAccount(e.target.value)}><option value="">All accounts</option>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
      </div>{from > to && <div className="alert bad">“From” must not be after “To”.</div>}</div>
      <div className="stack" style={{ marginTop: 14 }}>
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : q.data && (!q.data.accounts.length ? <div className="card"><Empty title="No accounts in this selection" /></div> : (<>
          {q.data.accounts.map((a) => (
            <div className="card" key={a.account_id}><h2>{a.account_name} <span className="muted small">{a.currency}</span></h2>
              <div className="tbl"><table><thead><tr><th>Month</th><th className="num">Opening</th><th className="num">Credits</th><th className="num">Debits</th><th className="num">Net</th><th className="num">Closing</th><th className="num">Txns</th></tr></thead><tbody>
                {a.months.map((m) => <tr key={m.month}><td>{fmtMonth(m.month)}</td><td className="num">{money(m.opening_balance, a.currency)}</td><td className="num credit">{money(m.credits, a.currency)}</td><td className="num debit">{money(m.debits, a.currency)}</td><td className="num">{money(m.net, a.currency, { sign: true })}</td><td className="num">{money(m.closing_balance, a.currency)}</td><td className="num">{m.transaction_count}</td></tr>)}
                <tr className="balance-row"><td>Period total</td><td className="num">{money(a.opening_balance, a.currency)}</td><td className="num credit">{money(a.total_credits, a.currency)}</td><td className="num debit">{money(a.total_debits, a.currency)}</td><td className="num">{money(a.net, a.currency, { sign: true })}</td><td className="num">{money(a.closing_balance, a.currency)}</td><td /></tr></tbody></table></div></div>))}
          <div className="card"><h2>By category</h2>{!q.data.categories.length ? <Empty title="No transactions in this period" /> : <div className="tbl"><table><thead><tr><th>Category</th><th>Currency</th><th className="num">Credits</th><th className="num">Debits</th><th className="num">Net</th><th className="num">Txns</th></tr></thead><tbody>
            {q.data.categories.map((c) => <tr key={(c.category_id ?? "none") + c.currency}><td>{c.category_name}</td><td>{c.currency}</td><td className="num credit">{money(c.credits, c.currency)}</td><td className="num debit">{money(c.debits, c.currency)}</td><td className="num">{money(c.net, c.currency, { sign: true })}</td><td className="num">{c.transaction_count}</td></tr>)}</tbody></table></div>}</div></>))}
      </div>
    </>
  );
}
