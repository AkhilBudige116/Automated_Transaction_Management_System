import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useWs } from "../lib/hooks";
import { fmtDateTime } from "../lib/format";
import type { Notification } from "../lib/types";
import { Badge, Empty, ErrorBox, errMsg, Loading, PageHeader, useToast } from "../components/ui";

export default function Notifications() {
  const ws = useWs(); const qc = useQueryClient(); const toast = useToast();
  const q = useQuery({ queryKey: ["notifications", ws, "all"], queryFn: () => api<Notification[]>("/notifications"), refetchInterval: 15000 });
  const readAll = useMutation({ mutationFn: () => api("/notifications/read-all", { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }), onError: (e) => toast(errMsg(e), "bad") });
  return (
    <>
      <PageHeader title="Notifications" actions={<button className="btn" onClick={() => readAll.mutate()} disabled={!q.data?.some((n) => !n.read)}>Mark all as read</button>} />
      <div className="card">{q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : !q.data?.length ? <Empty title="You're all caught up" /> : (
        <div>{q.data.map((n) => <div key={n.id} className="row between" style={{ padding: "10px 0", borderBottom: "1px solid var(--line)" }}>
          <div><strong>{n.title}</strong> {!n.read && <Badge kind="brand">New</Badge>}<div className="muted">{n.message}</div><div className="small muted">{fmtDateTime(n.created_at)}</div></div>
          {n.job_id && <Link className="btn sm" to={`/review/${n.job_id}`}>Open</Link>}</div>)}</div>)}</div>
    </>
  );
}
