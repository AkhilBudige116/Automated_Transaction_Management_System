import { Link } from "react-router-dom";
import type { DuplicateCandidate } from "../lib/types";
import { fmtDate, money } from "../lib/format";
import { Badge } from "./ui";

export function DuplicateList({ items, onLink }: { items: DuplicateCandidate[]; onLink?: (id: string) => void }) {
  return (
    <div style={{ margin: "8px 0" }}>
      {items.map((d) => (
        <div className="dup" key={d.transaction_id}>
          <div className="row between">
            <span><Badge kind={d.level === "exact" || d.level === "high" ? "bad" : "warn"}>{d.level}</Badge> <strong className="num">{money(d.transaction.amount, d.transaction.currency)}</strong> {d.transaction.direction.toLowerCase()} · {fmtDate(d.transaction.transaction_date_local)} · {d.transaction.account_name}</span>
            <span className="row"><Link to={`/transactions/${d.transaction_id}`} target="_blank">Open</Link>{onLink && <button type="button" className="btn sm" onClick={() => onLink(d.transaction_id)}>Attach as evidence to this</button>}</span>
          </div>
          <div className="small muted">{d.transaction.counterparty ?? "—"}{d.transaction.reference_id ? ` · UTR ${d.transaction.reference_id}` : ""}</div>
          <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>{d.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
        </div>
      ))}
    </div>
  );
}
