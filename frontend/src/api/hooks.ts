import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { call, query } from "./client";
import type { Me, Page } from "./types";

/** Reads one address. The address is also its cache key. */
export function useApi<T>(path: string, options: { enabled?: boolean; refetchInterval?: number | false } = {}) {
  return useQuery({ queryKey: [path], queryFn: ({ signal }) => call<T>(path, { signal }), ...options });
}

/** Reads a list page by page. */
export function useList<T>(
  path: string,
  filters: Record<string, string | number | null | undefined> = {},
  refetchInterval: number | false = false,
) {
  return useInfiniteQuery({
    queryKey: [path, filters],
    queryFn: ({ pageParam, signal }) => call<Page<T>>(path + query({ ...filters, cursor: pageParam }), { signal }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.nextCursor,
    refetchInterval,
  });
}

/** Sends a change, then reads everything on screen again. */
export function useChange<In, Out>(change: (input: In) => Promise<Out>, done?: (out: Out) => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: change,
    onSuccess: async (out) => {
      done?.(out);
      await client.invalidateQueries();
    },
  });
}

export function useMe() {
  return useApi<Me>("/me");
}

/** Sales and admins may change things. The server checks this again on every request. */
export function useCanEdit(): boolean {
  const role = useMe().data?.role;
  return role === "ADMIN" || role === "SALES";
}
