import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { useAuth } from "./auth";
import type { Account, Category, MetaConfig } from "./types";

export const useWs = () => useAuth().membership?.workspace_id ?? "none";
export function useAccounts(includeArchived = false) {
  const ws = useWs();
  return useQuery({ queryKey: ["accounts", ws, includeArchived], queryFn: () => api<Account[]>("/accounts", { query: { include_archived: includeArchived } }), enabled: ws !== "none" });
}
export function useCategories(includeArchived = false) {
  const ws = useWs();
  return useQuery({ queryKey: ["categories", ws, includeArchived], queryFn: () => api<Category[]>("/categories", { query: { include_archived: includeArchived } }), enabled: ws !== "none" });
}
export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<MetaConfig>("/meta/config"), staleTime: 3_600_000 });
}
