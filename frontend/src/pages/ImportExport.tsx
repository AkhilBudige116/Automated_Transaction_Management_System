import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, download, newKey, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useWs } from "../lib/hooks";
import { fmtDateTime, money } from "../lib/format";
import type { DuplicateCandidate, Paged } from "../lib/types";
import { Alert, Badge, Empty, ErrorBox, errMsg, Field, Loading, PageHeader, Pager, useToast } from "../components/ui";
import { DuplicateList } from "../components/Duplicates";

interface ImportInfo { id: string; status: string; filename: string; row_count: number; columns: string[]; sample_rows: unknown[][]; suggested_mapping: Record<string, string | null> }
interface PreviewRow { row_number: number; status: "valid" | "error" | "duplicate"; errors: string[]; data: Record<string, string | null>; duplicates: DuplicateCandidate[] }
interface Preview { valid_count: number; error_count: number; duplicate_count: number; truncated: boolean; rows: PreviewRow[] }
interface Hist { id: string; type: string; status: string; filename: string | null; row_count: number | null; error_summary: string | null; created_at: string }

const FIELDS: [string, string][] = [["transaction_date", "Date *"], ["description", "Description"], ["counterparty", "Counterparty"], ["payment_mode", "Payment mode"], ["reference_id", "Reference ID"], ["category", "Category"], ["credit", "Credit column"], ["debit", "Debit column"], ["amount", "Amount column"], ["direction", "Direction column"]];

function Import() {
  const { canWrite } = useAuth(); const toast = useToast(); const qc = useQueryClient(); const accounts = useAccounts();
  const [account, setAccount] = useState(""); const [info, setInfo] = useState<ImportInfo | null>(null); const [mapping, setMapping] = useState<Record<string, string | null>>({});
  const [pv, setPv] = useState<Preview | null>(null); const [incl, setIncl] = useState<Set<number>>(new Set()); const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ imported: number; skipped_duplicates: number; skipped_errors: number } | null>(null); const [key] = useState(newKey);
  const acct = account || accounts.data?.[0]?.id || "";
  const reset = () => { setInfo(null); setPv(null); setResult(null); setIncl(new Set()); setErr(null); };
  const pick = async (file: File) => {
    reset(); setBusy(true);
    try { const fd = new FormData(); fd.append("account_id", acct); fd.append("file", file); const r = await upload<ImportInfo>("/imports", fd); setInfo(r); setMapping(r.suggested_mapping); }
    catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  const preview = useMutation({ mutationFn: () => api<Preview>(`/imports/${info!.id}/preview`, { method: "POST", body: { mapping } }), onSuccess: (r) => { setPv(r); setErr(null); }, onError: (e) => setErr(errMsg(e)) });
  const commit = useMutation({
    mutationFn: () => api<{ imported: number; skipped_duplicates: number; skipped_errors: number }>(`/imports/${info!.id}/commit`, { method: "POST", idempotencyKey: key, body: { mapping, include_duplicate_rows: Array.from(incl) } }),
    onSuccess: (r) => { setResult(r); setPv(null); qc.invalidateQueries(); toast(`${r.imported} transactions imported`); }, onError: (e) => setErr(errMsg(e)),
  });
  if (!canWrite) return <Alert kind="info">Importing requires the editor or owner role.</Alert>;
  const cur = accounts.data?.find((a) => a.id === acct)?.currency ?? "INR";
  const hasAmt = (mapping.credit || mapping.debit) || (mapping.amount);
  return (
    <div className="stack">
      {err && <Alert kind="bad">{err}</Alert>}
      {result && <Alert kind="ok">Imported <strong>{result.imported}</strong> transactions. Skipped {result.skipped_duplicates} duplicates and {result.skipped_errors} rows with errors. {result.skipped_errors > 0 && info && <button className="btn link" onClick={() => download(`/imports/${info.id}/errors`, undefined, "import-errors.xlsx").catch((e) => toast(errMsg(e), "bad"))}>Download error report</button>} <button className="btn link" onClick={reset}>Import another file</button></Alert>}
      {!info && !result && (
        <div className="card stack"><h2>1. Choose account and file</h2>
          <Field label="Import into"><select value={acct} onChange={(e) => setAccount(e.target.value)} style={{ maxWidth: 300 }}>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
          <Field label="Excel file (.xlsx)"><input type="file" data-testid="import-file" accept=".xlsx" disabled={busy || !acct} onChange={(e) => e.target.files?.[0] && pick(e.target.files[0])} /></Field>
          <div className="small muted">Need a layout? <button className="btn link" onClick={() => download("/imports/template", undefined, "ledger-template.xlsx").catch((e) => toast(errMsg(e), "bad"))}>Download the template</button>. Macros and formulas are rejected. Nothing is posted until you confirm the preview.</div>
          {busy && <div className="muted">Reading file…</div>}</div>)}
      {info && !result && (
        <div className="card stack"><div className="row between"><h2>2. Map columns — {info.filename} ({info.row_count} rows)</h2><button className="btn sm" onClick={reset}>Start over</button></div>
          <div className="grid g3">{FIELDS.map(([k, l]) => <Field key={k} label={l}><select value={mapping[k] ?? ""} onChange={(e) => { setMapping({ ...mapping, [k]: e.target.value || null }); setPv(null); }}><option value="">— not mapped —</option>{info.columns.map((c) => <option key={c}>{c}</option>)}</select></Field>)}</div>
          <div className="small muted">Use either Credit + Debit columns, or Amount (signed, or with a Direction column).</div>
          <div><button className="btn primary" disabled={!mapping.transaction_date || !hasAmt || preview.isPending} onClick={() => preview.mutate()}>{preview.isPending ? "Checking…" : "Preview import"}</button></div></div>)}
      {pv && info && (
        <div className="card stack"><h2>3. Review and import</h2>
          <div className="row"><Badge kind="ok">{pv.valid_count} valid</Badge><Badge kind="warn">{pv.duplicate_count} possible duplicates</Badge><Badge kind="bad">{pv.error_count} errors</Badge>{pv.truncated && <span className="small muted">Showing the first rows only</span>}
            {pv.error_count > 0 && <button className="btn link" onClick={() => download(`/imports/${info.id}/errors`, undefined, "import-errors.xlsx").catch((e) => toast(errMsg(e), "bad"))}>Error report</button>}</div>
          <div className="tbl"><table><thead><tr><th>Row</th><th>Status</th><th>Date</th><th>Description</th><th className="num">Credit</th><th className="num">Debit</th><th>Notes</th></tr></thead><tbody>
            {pv.rows.map((r) => <tr key={r.row_number}><td>{r.row_number}</td><td><Badge kind={r.status === "valid" ? "ok" : r.status === "error" ? "bad" : "warn"}>{r.status}</Badge></td><td>{r.data.transaction_date ?? ""}</td><td>{r.data.description ?? r.data.counterparty ?? ""}</td>
              <td className="num">{r.data.direction === "CREDIT" ? money(r.data.amount, cur) : ""}</td><td className="num">{r.data.direction === "DEBIT" ? money(r.data.amount, cur) : ""}</td>
              <td>{r.errors.map((e) => <div className="debit small" key={e}>{e}</div>)}{r.status === "duplicate" && <><DuplicateList items={r.duplicates.slice(0, 1)} /><label className="row small"><input type="checkbox" checked={incl.has(r.row_number)} onChange={(e) => { const n = new Set(incl); e.target.checked ? n.add(r.row_number) : n.delete(r.row_number); setIncl(n); }} />Import anyway</label></>}</td></tr>)}</tbody></table></div>
          <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn primary" disabled={commit.isPending || pv.valid_count + incl.size === 0} onClick={() => commit.mutate()}>{commit.isPending ? "Importing…" : `Import ${pv.valid_count + incl.size} transactions`}</button></div></div>)}
    </div>
  );
}

function Export() {
  const { canExport, isOwner } = useAuth(); const toast = useToast(); const accounts = useAccounts();
  const [account, setAccount] = useState(""); const [from, setFrom] = useState(""); const [to, setTo] = useState(""); const [busy, setBusy] = useState("");
  const run = async (label: string, path: string, query: Record<string, string>, name: string) => { setBusy(label); try { await download(path, query, name); toast("Download started"); } catch (e) { toast(errMsg(e), "bad"); } finally { setBusy(""); } };
  if (!canExport) return <Alert kind="info">You do not have export permission. Ask an owner to enable it for your account.</Alert>;
  const acct = account || accounts.data?.[0]?.id || "";
  return (
    <div className="grid g2">
      <div className="card stack"><h2>Account ledger</h2><div className="grid g2">
        <Field label="Account"><select value={acct} onChange={(e) => setAccount(e.target.value)}>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field><span />
        <Field label="From"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field><Field label="To"><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field></div>
        <div><button className="btn primary" disabled={!acct || !!busy} onClick={() => run("l", "/exports/ledger", { account_id: acct, date_from: from, date_to: to }, "ledger.xlsx")}>{busy === "l" ? "Preparing…" : "Download ledger (.xlsx)"}</button></div>
        <div className="small muted">Includes opening and closing balances and a running balance column.</div></div>
      <div className="card stack"><h2>Monthly summary</h2><div className="grid g2"><Field label="From"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field><Field label="To"><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field></div>
        <div><button className="btn primary" disabled={!!busy || !from || !to} onClick={() => run("m", "/exports/monthly-summary", { date_from: from, date_to: to, account_id: account }, "monthly-summary.xlsx")}>{busy === "m" ? "Preparing…" : "Download summary (.xlsx)"}</button></div></div>
      {isOwner && <div className="card stack"><h2>Full workspace data</h2><p className="muted">All records as JSON (no evidence files). Audited.</p><div><button className="btn" disabled={!!busy} onClick={() => run("d", "/workspaces/current/data-export", {}, "workspace-data.json")}>Download JSON</button></div></div>}
    </div>
  );
}

function History() {
  const ws = useWs(); const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["history", ws, page], queryFn: () => api<Paged<Hist>>("/imports-exports", { query: { page, page_size: 20 } }) });
  if (q.isLoading) return <Loading />; if (q.error) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  if (!q.data?.items.length) return <div className="card"><Empty title="No imports or exports yet" /></div>;
  return <div className="card"><div className="tbl"><table><thead><tr><th>When</th><th>Type</th><th>File</th><th>Status</th><th className="num">Rows</th><th>Notes</th></tr></thead><tbody>
    {q.data.items.map((h) => <tr key={h.id}><td>{fmtDateTime(h.created_at)}</td><td>{h.type}</td><td>{h.filename}</td><td><Badge>{h.status}</Badge></td><td className="num">{h.row_count ?? ""}</td><td className="small">{h.error_summary}</td></tr>)}</tbody></table></div>
    <Pager page={q.data.page} pageSize={q.data.page_size} total={q.data.total} onPage={setPage} /></div>;
}

export default function ImportExport() {
  const [tab, setTab] = useState("import");
  return (
    <>
      <PageHeader title="Import / Export" />
      <div className="tabs" role="tablist">{[["import", "Import from Excel"], ["export", "Export"], ["history", "History"]].map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "import" ? <Import /> : tab === "export" ? <Export /> : <History />}
    </>
  );
}
