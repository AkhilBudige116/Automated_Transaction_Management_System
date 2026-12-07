import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { newKey, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAccounts, useMeta } from "../lib/hooks";
import { fmtBytes } from "../lib/format";
import type { Evidence, Job } from "../lib/types";
import { Alert, Badge, Empty, errMsg, Field, PageHeader } from "../components/ui";
import { ApiError } from "../lib/api";

interface UploadResponse { items: { filename: string; evidence: Evidence | null; job: Job | null; duplicate_of_evidence_id: string | null; error: { code: string; message: string } | null }[] }
interface Row { id: string; file: File; pct: number; state: "waiting" | "uploading" | "done" | "error"; message?: string; jobId?: string; duplicate?: boolean; key: string }

export default function Upload() {
  const { canWrite } = useAuth(); const qc = useQueryClient();
  const accounts = useAccounts(); const meta = useMeta();
  const [account, setAccount] = useState(""); const [rows, setRows] = useState<Row[]>([]); const [over, setOver] = useState(false); const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const acct = account || accounts.data?.[0]?.id || "";
  if (!canWrite) return <><PageHeader title="Upload" /><Alert kind="info">Your role is read-only. Editors and owners can upload payment evidence.</Alert></>;

  const exts = meta.data?.allowed_extensions ?? [".jpg", ".jpeg", ".png", ".webp", ".pdf"]; const maxMb = meta.data?.max_upload_mb ?? 10;
  const add = (files: FileList | File[]) => {
    const next: Row[] = [];
    for (const f of Array.from(files)) {
      const ext = "." + (f.name.split(".").pop() ?? "").toLowerCase();
      let message: string | undefined;
      if (!exts.includes(ext)) message = `Unsupported type. Allowed: ${exts.join(", ")}`;
      else if (f.size > maxMb * 1048576) message = `Larger than ${maxMb} MB`;
      else if (f.size === 0) message = "File is empty";
      next.push({ id: newKey(), file: f, pct: 0, state: message ? "error" : "waiting", message, key: newKey() });
    }
    setRows((r) => [...r, ...next]);
  };
  const patch = (id: string, p: Partial<Row>) => setRows((r) => r.map((x) => (x.id === id ? { ...x, ...p } : x)));
  const start = async () => {
    setBusy(true);
    for (const r of rows.filter((x) => x.state === "waiting")) {
      patch(r.id, { state: "uploading" });
      const form = new FormData(); form.append("account_id", acct); form.append("files", r.file);
      try {
        const res = await upload<UploadResponse>("/evidence/upload", form, (pct) => patch(r.id, { pct }), r.key);
        const it = res.items[0];
        if (it?.error) patch(r.id, { state: "error", message: it.error.message });
        else patch(r.id, { state: "done", pct: 100, jobId: it?.job?.id, duplicate: !!it?.duplicate_of_evidence_id });
      } catch (e) { patch(r.id, { state: "error", message: e instanceof ApiError ? e.message : errMsg(e) }); }
    }
    qc.invalidateQueries(); setBusy(false);
  };
  const waiting = rows.filter((r) => r.state === "waiting").length;
  return (
    <>
      <PageHeader title="Upload payment evidence" sub="Screenshots and PDFs are read by OCR. Nothing is posted until you review and confirm it." />
      {!accounts.isLoading && !accounts.data?.length ? <div className="card"><Empty title="Create an account first"><Link to="/accounts">Go to accounts</Link></Empty></div> : (
        <div className="stack">
          <div className="card stack">
            <Field label="Post to account"><select value={acct} onChange={(e) => setAccount(e.target.value)} style={{ maxWidth: 320 }}>{accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name} ({a.currency})</option>)}</select></Field>
            <div className={`drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); }}>
              <p><strong>Drag files here</strong> or</p>
              <button className="btn" onClick={() => input.current?.click()}>Choose files</button>
              <input ref={input} data-testid="file-input" type="file" multiple hidden accept={exts.join(",")} onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
              <p className="small muted">{exts.join(" ")} · up to {maxMb} MB each · PDFs up to {meta.data?.max_pdf_pages ?? 10} pages</p>
            </div>
          </div>
          {rows.length > 0 && (
            <div className="card"><div className="tbl"><table><thead><tr><th>File</th><th>Size</th><th style={{ width: 220 }}>Status</th></tr></thead><tbody>
              {rows.map((r) => <tr key={r.id}><td>{r.file.name}</td><td>{fmtBytes(r.file.size)}</td><td>
                {r.state === "waiting" && <Badge>Ready</Badge>}
                {r.state === "uploading" && <div className="bar" role="progressbar" aria-valuenow={r.pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${r.pct}%` }} /></div>}
                {r.state === "done" && <><Badge kind="ok">Uploaded</Badge> {r.duplicate && <Badge kind="warn">Duplicate file</Badge>} {r.jobId && <Link to={`/review/${r.jobId}`}>Review</Link>}</>}
                {r.state === "error" && <span className="debit small">{r.message}</span>}</td></tr>)}</tbody></table></div>
              <div className="row between" style={{ marginTop: 12 }}><button className="btn" disabled={busy} onClick={() => setRows([])}>Clear list</button>
                <span className="row">{rows.some((r) => r.state === "done") && <Link className="btn" to="/review">Go to review queue</Link>}<button className="btn primary" disabled={busy || !waiting || !acct} onClick={start}>{busy ? "Uploading…" : `Upload ${waiting} file${waiting === 1 ? "" : "s"}`}</button></span></div></div>)}
        </div>)}
    </>
  );
}
