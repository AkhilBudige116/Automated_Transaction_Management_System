import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, money, titleCase } from "../lib/format";
import type { AuditEvent, Transaction } from "../lib/types";
import { Alert, Badge, Confirm, dirBadge, ErrorBox, errMsg, Field, Loading, PageHeader, useToast } from "../components/ui";
import TxnForm from "../components/TxnForm";
import { EvidencePreview } from "../components/EvidencePreview";

const KEYS = ["amount", "direction", "transaction_date", "counterparty", "payment_mode", "reference_id", "provider_transaction_id", "category_id", "description", "status"];
function diff(e: AuditEvent): string[] {
  const b = (e.before ?? {}) as Record<string, unknown>; const a = (e.after ?? {}) as Record<string, unknown>;
  return KEYS.filter((k) => k in a && JSON.stringify(a[k]) !== JSON.stringify(b[k])).map((k) => (e.before ? `${titleCase(k)}: ${String(b[k] ?? "—")} → ${String(a[k] ?? "—")}` : `${titleCase(k)}: ${String(a[k] ?? "—")}`));
}

export default function TransactionDetail() {
  const { id = "" } = useParams(); const nav = useNavigate(); const qc = useQueryClient(); const toast = useToast(); const { canWrite } = useAuth();
  const t = useQuery({ queryKey: ["txn", id], queryFn: () => api<Transaction>(`/transactions/${id}`) });
  const audit = useQuery({ queryKey: ["txn-audit", id], queryFn: () => api<AuditEvent[]>(`/transactions/${id}/audit`) });
  const [editing, setEditing] = useState(false); const [reversing, setReversing] = useState(false); const [reason, setReason] = useState(""); const [key] = useState(newKey);
  const [ev, setEv] = useState<{ id: string; page: number | null } | null>(null);
  const reverse = useMutation({
    mutationFn: () => api<{ original: Transaction; reversal: Transaction }>(`/transactions/${id}/reverse`, { method: "POST", body: { reason }, idempotencyKey: key }),
    onSuccess: (r) => { qc.invalidateQueries(); toast("Transaction reversed — a compensating entry was posted"); setReversing(false); nav(`/transactions/${r.reversal.id}`); },
    onError: (e) => toast(errMsg(e), "bad"),
  });
  if (t.isLoading) return <Loading />;
  if (t.error || !t.data) return <ErrorBox error={t.error} retry={() => t.refetch()} />;
  const x = t.data; const locked = x.status === "REVERSED" || !!x.reversal_of_id;
  const row = (k: string, v: React.ReactNode) => <tr><th style={{ width: 170 }}>{k}</th><td>{v ?? "—"}</td></tr>;
  return (
    <>
      <PageHeader title={`${x.direction === "CREDIT" ? "+" : "−"} ${money(x.amount, x.currency)}`} sub={<><Link to={`/ledger?account=${x.account_id}`}>{x.account_name}</Link> · {fmtDate(x.transaction_date_local)}</>} actions={<>
        {canWrite && !locked && <button className="btn" onClick={() => setEditing(true)}>Edit</button>}
        {canWrite && x.status === "POSTED" && !x.reversal_of_id && <button className="btn danger" onClick={() => setReversing(true)}>Reverse</button>}
        <button className="btn" onClick={() => nav(-1)}>Back</button></>} />
      {x.status === "REVERSED" && <Alert kind="warn">This transaction was reversed. {x.reversed_by_id && <Link to={`/transactions/${x.reversed_by_id}`}>View the reversing entry</Link>}</Alert>}
      {x.reversal_of_id && <Alert kind="info">This entry reverses <Link to={`/transactions/${x.reversal_of_id}`}>another transaction</Link>. Reversal entries cannot be edited.</Alert>}
      <div className="grid g2">
        <div className="card"><h2>Details</h2><table><tbody>
          {row("Direction", dirBadge(x.direction))}{row("Date", <>{fmtDate(x.transaction_date_local)}{x.time_known && ` ${x.transaction_time_local}`}</>)}
          {row("Counterparty", x.counterparty)}{row("Payment mode", x.payment_mode)}{row("UTR / RRN", x.reference_id)}{row("Provider transaction ID", x.provider_transaction_id)}{row("Category", x.category_name)}
          {row("Description", x.description)}{row("Status", <Badge kind={x.status === "POSTED" ? "ok" : "warn"}>{x.status}</Badge>)}{row("Source", x.source)}
          {row("Running balance", x.running_balance && money(x.running_balance, x.currency))}{row("Created", fmtDateTime(x.created_at))}{row("Version", x.version)}</tbody></table></div>
        <div className="stack">
          <div className="card"><h2>Evidence</h2>{!x.evidence.length ? <div className="muted">No evidence attached.</div> : x.evidence.map((e) => <div key={e.evidence_id + (e.page_number ?? "")} className="row between"><span>{e.original_name}{e.page_number ? ` · page ${e.page_number}` : ""}</span><button className="btn sm" onClick={() => setEv({ id: e.evidence_id, page: e.page_number })}>View</button></div>)}
            {ev && <div style={{ marginTop: 10 }}><EvidencePreview evidenceId={ev.id} page={ev.page} /></div>}</div>
          <div className="card"><h2>History</h2>{audit.isLoading ? <Loading /> : audit.error ? <ErrorBox error={audit.error} /> : (
            <ul className="timeline">{audit.data?.map((e) => <li key={e.id}><strong>{titleCase(e.action.replace(".", " "))}</strong> <span className="muted small">by {e.actor_name ?? "system"} · {fmtDateTime(e.created_at)}</span>
              {diff(e).map((l) => <div className="small" key={l}>{l}</div>)}{e.reason && <div className="small muted">Reason: {e.reason}</div>}</li>)}</ul>)}</div>
        </div>
      </div>
      {editing && <TxnForm txn={x} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); toast("Transaction updated"); }} />}
      {reversing && <Confirm title="Reverse transaction" confirmLabel="Reverse" danger busy={reverse.isPending} onClose={() => setReversing(false)} onConfirm={() => reason.trim().length >= 3 && reverse.mutate()}>
        <p>A compensating entry is posted so both rows stay in the ledger and net to zero. Nothing is deleted.</p>
        <Field label="Reason (required)"><input autoFocus value={reason} onChange={(e) => setReason(e.target.value)} /></Field></Confirm>}
    </>
  );
}
