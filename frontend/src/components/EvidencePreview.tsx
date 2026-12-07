import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { ErrorBox, Spinner } from "./ui";

interface Link { url: string; preview_url: string; expires_at: string; mime_type: string; page_count: number | null }

/** Short-lived signed links are fetched on demand; the bearer token never goes into an <img> URL. */
export function EvidencePreview({ evidenceId, page }: { evidenceId: string; page?: number | null }) {
  const q = useQuery({ queryKey: ["evidence-link", evidenceId], queryFn: () => api<Link>(`/evidence/${evidenceId}/access-link`), staleTime: 120_000 });
  if (q.isLoading) return <div className="preview" style={{ alignItems: "center" }}><Spinner /></div>;
  if (q.error || !q.data) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  const src = q.data.preview_url + (page ? `${q.data.preview_url.includes("?") ? "&" : "?"}page=${page}` : "");
  return (
    <div>
      <div className="preview"><img src={src} alt="Uploaded payment evidence" /></div>
      <div className="small" style={{ marginTop: 6 }}><a href={q.data.url} target="_blank" rel="noreferrer">Open original file</a></div>
    </div>
  );
}
