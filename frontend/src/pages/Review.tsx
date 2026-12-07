import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, newKey } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useCategories, useMeta, useWs } from "../lib/hooks";
import { fmtDateTime, money, parseAmount, titleCase } from "../lib/format";
import type { Direction, DuplicateCandidate, Job, Paged } from "../lib/types";
import { Alert, Badge, Confirm, Empty, ErrorBox, errMsg, Field, Loading, PageHeader, Pager, Spinner, useToast } from "../components/ui";
import { DuplicateList } from "../components/Duplicates";
import { EvidencePreview } from "../components/EvidencePreview";

const OPEN = ["READY_FOR_REVIEW", "NEEDS_REVIEW", "FAILED", "QUEUED", "PROCESSING"];
const statusBadge = (j: Job) => {
  if (j.status === "FAILED") return <Badge kind="bad">Failed</Badge>;
  if (j.status === "QUEUED" || j.status === "PROCESSING") return <Badge>Processing</Badge>;
  if (j.status === "CONFIRMED") return <Badge kind="ok">Posted</Badge>;
  if (j.status === "REJECTED") return <Badge>Rejected</Badge>;
  return j.review_level === "ready" ? <Badge kind="ok">Ready</Badge> : j.review_level === "manual_correction" ? <Badge kind="bad">Manual correction</Badge> : <Badge kind="warn">Needs review</Badge>;
};

function Queue() {
  const ws = useWs(); const [tab, setTab] = useState("open"); const [page, setPage] = useState(1);
  const status = tab === "open" ? OPEN.join(",") : tab === "done" ? "CONFIRMED,REJECTED" : tab;
  const q = useQuery({ queryKey: ["jobs", ws, status, page], queryFn: () => api<Paged<Job>>("/processing-jobs", { query: { status, page, page_size: 25 } }), refetchInterval: 5000, placeholderData: keepPreviousData });
  const nav = useNavigate();
  return (
    <>
      <PageHeader title="Review queue" sub="Check what the OCR read against the original before anything reaches the ledger." actions={<Link className="btn primary" to="/upload">Upload more</Link>} />
      <div className="card">
        <div className="tabs" role="tablist">{[["open", "To review"], ["FAILED", "Failed"], ["done", "Completed"]].map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => { setTab(k); setPage(1); }}>{l}</button>)}</div>
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : !q.data?.items.length ? <Empty title="Nothing here">Uploaded evidence will appear in this list.</Empty> : (
          <><div className="tbl"><table><thead><tr><th>File</th><th>Status</th><th className="num">Amount</th><th>Direction</th><th>Uploaded</th></tr></thead><tbody>
            {q.data.items.map((j) => <tr key={j.id} className="clickable" onClick={() => nav(`/review/${j.id}`)}>
              <td>{j.evidence.original_name}{j.page_number ? <span className="muted small"> · page {j.page_number}</span> : null}</td><td>{statusBadge(j)}{j.duplicates.length > 0 || j.duplicate_evidence.length > 0 ? <> <Badge kind="warn">Possible duplicate</Badge></> : null}</td>
              <td className="num">{j.candidate?.amount ? money(j.candidate.amount, j.candidate.currency ?? "INR") : "—"}</td><td>{j.candidate?.direction_candidate && j.candidate.direction_candidate !== "UNKNOWN" ? titleCase(j.candidate.direction_candidate.toLowerCase()) : "—"}</td><td>{fmtDateTime(j.created_at)}</td></tr>)}</tbody></table></div>
            <Pager page={q.data.page} pageSize={q.data.page_size} total={q.data.total} onPage={setPage} /></>)}
      </div>
    </>
  );
}

const splitDate = (c: Job["candidate"]) => {
  const v = c?.transaction_date ?? ""; return { date: v.slice(0, 10), time: c?.time_known && v.length >= 16 ? v.slice(11, 16) : "" };
};
const normalizedId = (value?: string | null) => (value ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase();

function Detail({ jobId }: { jobId: string }) {
  const qc = useQueryClient(); const nav = useNavigate(); const toast = useToast(); const { canWrite } = useAuth();
  const accounts = useAccounts(); const cats = useCategories(); const meta = useMeta();
  const q = useQuery({ queryKey: ["job", jobId], queryFn: () => api<Job>(`/processing-jobs/${jobId}`), refetchInterval: (s) => (["QUEUED", "PROCESSING"].includes(s.state.data?.status ?? "") ? 1500 : false) });
  const job = q.data;
  const [f, setF] = useState<{ account_id: string; date: string; time: string; amount: string; direction: Direction | ""; counterparty: string; payment_mode: string; reference_id: string; provider_transaction_id: string; category_id: string; description: string } | null>(null);
  const [acks, setAcks] = useState<Set<string>>(new Set()); const [touched, setTouched] = useState<Set<string>>(new Set());
  const [dirOk, setDirOk] = useState(false); const [dupChoice, setDupChoice] = useState<"" | "distinct" | string>("");
  const [err, setErr] = useState<string | null>(null); const [fe, setFe] = useState<Record<string, string>>({}); const [serverDups, setServerDups] = useState<DuplicateCandidate[] | null>(null);
  const [rejecting, setRejecting] = useState(false); const [reason, setReason] = useState(""); const [key] = useState(newKey);

  useEffect(() => {
    if (!job || f) return;
    if (["QUEUED", "PROCESSING"].includes(job.status)) return;
    const c = job.candidate; const { date, time } = splitDate(c);
    setF({ account_id: job.account_id, date, time, amount: c?.amount ?? "", direction: c && c.direction_candidate !== "UNKNOWN" ? c.direction_candidate : "", counterparty: c?.counterparty ?? "", payment_mode: c?.payment_mode ?? "", reference_id: c?.reference_id ?? "", provider_transaction_id: c?.provider_transaction_id ?? "", category_id: job.suggested_category_id ?? "", description: "" });
  }, [job, f]);

  const dups = serverDups ?? job?.duplicates ?? [];
  const flagged = job?.flagged_fields ?? [];
  const unreviewed = flagged.filter((k) => !acks.has(k) && !touched.has(k));
  const decision = dupChoice === "distinct" ? { action: "continue_distinct" } : dupChoice ? { action: "link_evidence", transaction_id: dupChoice } : null;
  const needsDecision = dups.length > 0 || (job?.duplicate_evidence.some((d) => {
    if (d.kind !== "sha256" || !d.linked_transaction_id) return false;
    const incoming = normalizedId(f?.reference_id);
    const existing = normalizedId(d.linked_reference_id);
    return !(incoming && existing && incoming !== existing);
  }) ?? false);
  const amount = f ? parseAmount(f.amount) : null;
  const blockers = useMemo(() => {
    const b: string[] = [];
    if (!f) return b;
    if (!amount || amount === "0.00") b.push("Enter a valid amount"); if (!f.date) b.push("Enter the transaction date"); if (!f.direction) b.push("Choose debit or credit");
    else if (!dirOk) b.push("Confirm the direction"); if (unreviewed.length) b.push(`Check flagged fields: ${unreviewed.map(titleCase).join(", ")}`);
    if (needsDecision && !decision) b.push("Decide how to treat the possible duplicate");
    return b;
  }, [f, amount, dirOk, unreviewed, needsDecision, decision]);

  const confirm = useMutation({
    mutationFn: () => {
      if (!f || !amount || !f.direction) throw new Error("Incomplete form");
      const reviewed = Array.from(new Set([...acks, ...touched, ...flagged.filter((k) => acks.has(k) || touched.has(k))]));
      return api<{ job: Job; transaction: { id: string } }>(`/processing-jobs/${jobId}/confirm`, { method: "POST", idempotencyKey: key, body: {
        account_id: f.account_id, transaction_date: f.time ? `${f.date}T${f.time}:00` : f.date, amount, direction: f.direction, direction_confirmed: dirOk,
        counterparty: f.counterparty || null, payment_mode: f.payment_mode || null, reference_id: f.reference_id || null, provider_transaction_id: f.provider_transaction_id || null, category_id: f.category_id || null, description: f.description || null,
        reviewed_fields: reviewed, duplicate_decision: decision } });
    },
    onSuccess: (r) => { qc.invalidateQueries(); toast("Transaction posted to the ledger"); nav(`/transactions/${r.transaction.id}`); },
    onError: (e) => {
      setErr(null); setFe({});
      if (e instanceof ApiError && e.code === "possible_duplicate") { setServerDups(((e.details as any)?.duplicates ?? []) as DuplicateCandidate[]); setErr("Possible duplicates were found. Choose how to treat them, then confirm again."); }
      else { if (e instanceof ApiError) setFe(e.fieldErrors); setErr(errMsg(e)); }
    },
  });
  const act = useMutation({
    mutationFn: (kind: "retry" | "reject") => api<Job>(`/processing-jobs/${jobId}/${kind}`, { method: "POST", body: kind === "reject" ? { reason: reason || null } : undefined }),
    onSuccess: (_r, kind) => { qc.invalidateQueries(); if (kind === "reject") { toast("Rejected — nothing was posted"); nav("/review"); } else { toast("Re-queued"); setF(null); } },
    onError: (e) => toast(errMsg(e), "bad"),
  });

  if (q.isLoading) return <Loading />;
  if (q.error || !job) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  const c = job.candidate; const conf = c?.field_confidence ?? {}; const snip = c?.evidence ?? {};
  const set = (k: keyof NonNullable<typeof f>, track?: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => { setF({ ...f!, [k]: e.target.value }); if (track) setTouched(new Set(touched).add(track)); };
  const isFlag = (k: string) => flagged.includes(k);
  const hint = (k: string) => <span className="small muted" style={{ fontWeight: 400 }}>{conf[k] !== undefined && <> · OCR confidence {Math.round(conf[k] * 100)}%</>}{snip[k] && <> · read as “{snip[k]}”</>}</span>;
  const acct = accounts.data?.find((a) => a.id === f?.account_id);
  const done = ["CONFIRMED", "REJECTED"].includes(job.status);

  return (
    <>
      <PageHeader title="Review extracted transaction" sub={<>{job.evidence.original_name}{job.page_number ? ` · page ${job.page_number}` : ""} · {statusBadge(job)}</>} actions={<Link className="btn" to="/review">← Queue</Link>} />
      <div className="review">
        <div><EvidencePreview evidenceId={job.evidence.id} page={job.page_number} /></div>
        <div className="card stack">
          {["QUEUED", "PROCESSING"].includes(job.status) && <Alert kind="info"><Spinner label="Reading the document" /></Alert>}
          {job.status === "FAILED" && <Alert kind="bad"><strong>Processing failed.</strong> {job.error_message ?? job.error_code}{canWrite && <div style={{ marginTop: 8 }}><button className="btn" disabled={act.isPending} onClick={() => act.mutate("retry")}>Retry processing</button></div>}</Alert>}
          {job.status === "CONFIRMED" && <Alert kind="ok">Posted to the ledger. {job.transaction_id && <Link to={`/transactions/${job.transaction_id}`}>Open transaction</Link>}</Alert>}
          {job.status === "REJECTED" && <Alert kind="info">This item was rejected. Nothing was posted.</Alert>}
          {job.review_level === "manual_correction" && !done && <Alert kind="bad">The OCR could not read the key fields reliably. Enter them from the image.</Alert>}
          {!done && Array.from(new Set([...(c?.warnings ?? []), ...job.validation_warnings])).map((w) => <Alert kind="warn" key={w}>{w}</Alert>)}
          {job.duplicate_evidence.length > 0 && !done && <Alert kind="warn">Evidence match warning: {job.duplicate_evidence.map((d) => `“${d.original_name}” (${d.kind === "sha256" ? "identical file" : "visually similar"})`).join(", ")}. Similar screenshots alone do not establish a duplicate transaction.</Alert>}
          {f && !done && canWrite && (
            <form className="stack" onSubmit={(e) => { e.preventDefault(); if (!blockers.length) confirm.mutate(); }}>
              {err && <Alert kind="bad">{err}</Alert>}
              {dups.length > 0 && <div><h3>Possible duplicates</h3><DuplicateList items={dups} onLink={(id) => setDupChoice(id)} />
                <label className="row"><input type="radio" name="dup" checked={dupChoice === "distinct"} onChange={() => setDupChoice("distinct")} />This is a different transaction — post it</label>
                {dupChoice && dupChoice !== "distinct" && <div className="small">Evidence will be attached to the existing transaction; nothing new is posted. <button type="button" className="btn link" onClick={() => setDupChoice("")}>Undo</button></div>}</div>}
              {dups.length === 0 && job.duplicate_evidence.length > 0 && <label className="row"><input type="radio" name="dup" checked={dupChoice === "distinct"} onChange={() => setDupChoice("distinct")} />Post it anyway — it is a different transaction</label>}
              <div className="grid g2">
                <Field label="Account"><select value={f.account_id} onChange={set("account_id")}>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
                <Field label={<>Amount{acct ? ` (${acct.currency})` : ""}{hint("amount")}</>} error={fe.amount} className={isFlag("amount") && !touched.has("amount") && !acks.has("amount") ? "flagged" : ""}>
                  <input inputMode="decimal" required className={isFlag("amount") ? "flag" : ""} value={f.amount} onChange={set("amount", "amount")} />
                  {(c?.amount_candidates?.length ?? 0) > 1 && <span className="row small" style={{ marginTop: 4 }}>Other amounts seen: {c!.amount_candidates!.filter((a) => a !== f.amount).map((a) => <button type="button" key={a} className="btn sm" onClick={() => { setF({ ...f, amount: a }); setTouched(new Set(touched).add("amount")); }}>{a}</button>)}</span>}</Field>
                <Field label={<>Date{hint("transaction_date")}</>} error={fe.transaction_date}><input type="date" required className={isFlag("transaction_date") ? "flag" : ""} value={f.date} onChange={set("date", "transaction_date")} /></Field>
                <Field label="Time (if shown)"><input type="time" value={f.time} onChange={set("time")} /></Field>
                <Field label={<>Counterparty{hint("counterparty")}</>}><input className={isFlag("counterparty") ? "flag" : ""} value={f.counterparty} onChange={set("counterparty", "counterparty")} /></Field>
                <Field label={<>Reference / UTR{hint("reference_id")}</>} error={fe.reference_id}><input className={isFlag("reference_id") ? "flag" : ""} value={f.reference_id} onChange={set("reference_id", "reference_id")} /></Field>
                <Field label={<>Payment app transaction ID{hint("provider_transaction_id")}</>}><input className={isFlag("provider_transaction_id") ? "flag" : ""} value={f.provider_transaction_id} onChange={set("provider_transaction_id", "provider_transaction_id")} /></Field>
                <Field label={<>Payment mode{hint("payment_mode")}</>}><input list="rv-modes" value={f.payment_mode} onChange={set("payment_mode", "payment_mode")} /><datalist id="rv-modes">{meta.data?.payment_modes.map((m) => <option key={m} value={m} />)}</datalist></Field>
                <Field label="Category"><select value={f.category_id} onChange={set("category_id")}><option value="">Uncategorised</option>{cats.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
              </div>
              <Field label="Description / note"><textarea rows={2} value={f.description} onChange={set("description")} /></Field>
              <fieldset style={{ border: "1px solid var(--line)", borderRadius: 8 }}><legend className="small"><strong>Direction</strong> — the OCR guessed {c?.direction_candidate?.toLowerCase() ?? "unknown"}</legend>
                <div className="row"><label className="row"><input type="radio" name="dir" checked={f.direction === "DEBIT"} onChange={() => { setF({ ...f, direction: "DEBIT" }); setDirOk(false); }} />Debit (money out)</label>
                  <label className="row"><input type="radio" name="dir" checked={f.direction === "CREDIT"} onChange={() => { setF({ ...f, direction: "CREDIT" }); setDirOk(false); }} />Credit (money in)</label></div>
                <label className="row" style={{ marginTop: 6 }}><input type="checkbox" checked={dirOk} disabled={!f.direction} onChange={(e) => setDirOk(e.target.checked)} />I confirm this is a <strong>{f.direction ? f.direction.toLowerCase() : "…"}</strong> {f.direction === "DEBIT" ? "from" : "to"} {acct?.name ?? "the selected account"}</label></fieldset>
              {flagged.length > 0 && <fieldset style={{ border: "1px solid var(--warn)", borderRadius: 8 }}><legend className="small"><strong>Please verify against the image</strong></legend>
                {flagged.map((k) => <label className="row" key={k}><input type="checkbox" checked={acks.has(k) || touched.has(k)} onChange={(e) => { const n = new Set(acks); e.target.checked ? n.add(k) : n.delete(k); setAcks(n); }} />{titleCase(k)} is correct{k === "payment_status" && c?.payment_status ? ` (read as ${c.payment_status})` : ""}</label>)}</fieldset>}
              {blockers.length > 0 && <div className="small muted">To post: {blockers.join(" · ")}</div>}
              <div className="row between"><button type="button" className="btn danger" onClick={() => setRejecting(true)}>Reject</button><button className="btn primary" disabled={confirm.isPending || blockers.length > 0}>{confirm.isPending ? "Posting…" : dupChoice && dupChoice !== "distinct" ? "Attach evidence to existing" : "Confirm & post"}</button></div>
            </form>)}
          {f && !done && !canWrite && <Alert kind="info">Read-only access: an editor must confirm this item.</Alert>}
        </div>
      </div>
      {rejecting && <Confirm title="Reject this item" confirmLabel="Reject" danger busy={act.isPending} onClose={() => setRejecting(false)} onConfirm={() => act.mutate("reject")}><p>The file stays stored, but no transaction is created.</p><Field label="Reason (optional)"><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field></Confirm>}
    </>
  );
}

export default function Review() {
  const { jobId } = useParams();
  return jobId ? <Detail key={jobId} jobId={jobId} /> : <Queue />;
}
