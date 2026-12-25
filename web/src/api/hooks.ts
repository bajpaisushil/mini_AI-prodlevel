import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, data, type Schemas } from "./client";

export const usePipelines = () => useQuery({ queryKey: ["pipelines"], queryFn: () => data(api.GET("/api/pipelines")) });
export const useUsers = () => useQuery({ queryKey: ["users"], queryFn: () => data(api.GET("/api/users")) });
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: () => data(api.GET("/api/health")), refetchInterval: 30_000 });
export const useDocuments = () => useQuery({ queryKey: ["documents"], queryFn: () => data(api.GET("/api/documents")) });

export const useJob = () =>
  useQuery({ queryKey: ["job"], queryFn: () => data(api.GET("/api/job")), refetchInterval: (query) => (query.state.data?.running ? 2000 : 15_000), retry: false });

export type Kind = Schemas["RunView"]["kind"];

/** Runs of one kind, newest first. Refreshes by itself while anything is running. */
export function useRuns(kind?: Kind) {
  const running = useJob().data?.running;
  return useQuery({
    queryKey: ["runs", kind],
    queryFn: () => data(api.GET("/api/runs", { params: { query: { kind, limit: 100 } } })),
    refetchInterval: running ? 3000 : false,
  });
}

/** When a run ends, everything that was measured may have changed. */
export function useRefreshAfterRuns() {
  const client = useQueryClient();
  const running = useJob().data?.running ?? false;
  const before = useRef(running);
  useEffect(() => {
    if (before.current && !running) void client.invalidateQueries();
    before.current = running;
  }, [client, running]);
}

export const useRun = (id: string | undefined, live = false) =>
  useQuery({
    queryKey: ["run", id],
    queryFn: () => data(api.GET("/api/runs/{run_id}", { params: { path: { run_id: id! } } })),
    enabled: Boolean(id),
    refetchInterval: live ? 3000 : false,
  });

export const useMetrics = (hours: number) =>
  useQuery({ queryKey: ["metrics", hours], queryFn: () => data(api.GET("/api/metrics", { params: { query: { hours } } })), refetchInterval: 15_000 });

export function useStartRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Schemas["NewRun"]> & Pick<Schemas["NewRun"], "kind">) => data(api.POST("/api/runs", { body: { fresh: false, ...body } })),
    onSuccess: () => client.invalidateQueries({ queryKey: ["job"] }),
  });
}
