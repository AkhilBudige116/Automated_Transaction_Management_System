import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, newKey } from "../lib/api";
import { useAccounts, useCategories, useMeta } from "../lib/hooks";
import { parseAmount, today } from "../lib/format";
import type { Direction, DuplicateCandidate, Transaction } from "../lib/types";
import { Alert, errMsg, Field, Modal } from "./ui";
import { DuplicateList } from "./Duplicates";

interface Props { txn?: Transaction; defaultAccountId?: string; onClose: () => void; onSaved: (t: Transaction) => void }

export default function TxnForm({ txn, defaultAccountId, onClose, onSaved }: Props) {
  const qc = useQueryClient();
  const accounts = useAccounts(); const cats = useCategories(); const meta = useMeta();
  const [f, setF] = useState({
    account_id: txn?.account_id ?? defaultAccountId ?? "", date: txn?.transaction_date_local ?? today(), time: txn?.time_known ? (txn.transaction_time_local ?? "") : "",
    amount: txn?.amount ?? "", direction: (txn?.direction ?? "DEBIT") as Direction, counterparty: txn?.counterparty ?? "", payment_mode: txn?.payment_mode ?? "",
    reference_id: txn?.reference_id ?? "", provider_transaction_id: txn?.provider_transaction_id ?? "", category_id: txn?.category_id ?? "", description: txn?.description ?? "", reason: "",
  });
  const [fe, setFe] = useState<Record<string, string>>({}); const [err, setErr] = useState<string | null>(null);
  const [dups, setDups] = useState<DuplicateCandidate[] | null>(null);
  const [key] = useState(newKey);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });

  const save = useMutation({
    mutationFn: async (ack: boolean) => {
      const amount = parseAmount(f.amount);
      if (!amount || amount === "0.00") throw new ApiError(422, "validation_error", "Enter an amount greater than zero with at most 2 decimals.", [{ field: "amount", message: "Enter a valid amount (max 2 decimals)" }]);
      const when = f.time ? `${f.date}T${f.time}:00` : f.date;
      const body: Record<string, unknown> = {
        account_id: f.account_id, transaction_date: when, amount, direction: f.direction, counterparty: f.counterparty || null,
        payment_mode: f.payment_mode || null, reference_id: f.reference_id || null, provider_transaction_id: f.provider_transaction_id || null, category_id: f.category_id || null, description: f.description || null, duplicate_acknowledged: ack,
      };
      if (!txn) return api<Transaction>("/transactions", { method: "POST", body, idempotencyKey: ack ? newKey() : key });
      return api<Transaction>(`/transactions/${txn.id}`, { method: "PATCH", body: { ...body, version: txn.version, reason: f.reason } });
    },
    onSuccess: (t) => { qc.invalidateQueries(); onSaved(t); },
    onError: (e) => {
      setErr(null); setFe({});
      if (e instanceof ApiError && e.code === "possible_duplicate") setDups(((e.details as any)?.duplicates ?? []) as DuplicateCandidate[]);
      else { if (e instanceof ApiError) setFe(e.fieldErrors); setErr(errMsg(e)); }
    },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); setDups(null); save.mutate(false); };
  const acct = accounts.data?.find((a) => a.id === f.account_id);

  return (
    <Modal title={txn ? "Edit transaction" : "Add transaction"} onClose={onClose} wide>
      <form className="stack" onSubmit={submit}>
        {err && <Alert kind="bad">{err}</Alert>}
        {dups && (
          <Alert kind="warn"><strong>This looks like a transaction that is already in the ledger.</strong>
            <DuplicateList items={dups} />
            <button type="button" className="btn" disabled={save.isPending} onClick={() => save.mutate(true)}>It is a different transaction — save anyway</button>
          </Alert>
        )}
        <div className="grid g2">
          <Field label="Account" error={fe.account_id}>
            <select required value={f.account_id} onChange={set("account_id")} disabled={!!txn && txn.evidence.length > 0}><option value="">Select…</option>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name} ({a.currency})</option>)}</select>
          </Field>
          <Field label="Direction"><select value={f.direction} onChange={set("direction")}><option value="DEBIT">Debit (money out)</option><option value="CREDIT">Credit (money in)</option></select></Field>
          <Field label={`Amount${acct ? ` (${acct.currency})` : ""}`} error={fe.amount}><input required inputMode="decimal" value={f.amount} onChange={set("amount")} placeholder="0.00" /></Field>
          <Field label="Date" error={fe.transaction_date}><input type="date" required value={f.date} onChange={set("date")} /></Field>
          <Field label="Time (optional)"><input type="time" value={f.time} onChange={set("time")} /></Field>
          <Field label="Payment mode"><input list="modes" value={f.payment_mode} onChange={set("payment_mode")} /><datalist id="modes">{meta.data?.payment_modes.map((m) => <option key={m} value={m} />)}</datalist></Field>
          <Field label="Counterparty"><input value={f.counterparty} onChange={set("counterparty")} maxLength={200} /></Field>
          <Field label="Reference / UTR" error={fe.reference_id}><input value={f.reference_id} onChange={set("reference_id")} maxLength={64} /></Field>
          <Field label="Payment app transaction ID"><input value={f.provider_transaction_id} onChange={set("provider_transaction_id")} maxLength={64} /></Field>
          <Field label="Category"><select value={f.category_id} onChange={set("category_id")}><option value="">Uncategorised</option>{cats.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        </div>
        <Field label="Description"><textarea rows={2} maxLength={1000} value={f.description} onChange={set("description")} /></Field>
        {txn && <Field label="Reason for change (required, kept in the audit trail)" error={fe.reason}><input required minLength={3} value={f.reason} onChange={set("reason")} /></Field>}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={save.isPending}>{save.isPending ? "Saving…" : txn ? "Save changes" : "Post transaction"}</button>
        </div>
      </form>
    </Modal>
  );
}
