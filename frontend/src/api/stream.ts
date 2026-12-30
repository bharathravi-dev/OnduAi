import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, send } from "./client";

export interface RunEvent {
  seq: number;
  type: string;
  status: string;
  message: string;
  timestamp: string;
  agentId: string | null;
  taskId: string | null;
  completed: number;
  total: number;
  opportunityId?: string;
}
export type Connection = "connecting" | "live" | "reconnecting" | "ended" | "failed";

/** Splits a server-sent event stream into events. Text may be cut at any point between chunks. */
export class EventParser {
  private rest = "";

  push(text: string): RunEvent[] {
    const blocks = (this.rest + text).replaceAll("\r\n", "\n").split("\n\n");
    this.rest = blocks.pop() ?? "";
    return blocks.flatMap((block) => {
      const fields = new Map<string, string>();
      for (const line of block.split("\n")) {
        const at = line.indexOf(":");
        if (at > 0) fields.set(line.slice(0, at), line.slice(at + 1).trimStart());
      }
      const seq = Number(fields.get("id"));
      const data = fields.get("data");
      if (!Number.isSafeInteger(seq) || seq < 1 || !data) return []; // a heartbeat
      return [{ ...JSON.parse(data), seq, type: fields.get("event") ?? "PROGRESS" } as RunEvent];
    });
  }
}

const wait = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(timer), resolve()), { once: true });
  });

/** Reads events until the run ends. After a lost connection it asks only for what it has not seen. */
export async function follow(
  path: string,
  signal: AbortSignal,
  onEvents: (events: RunEvent[]) => void,
  onConnection: (state: Connection) => void,
  pause = 1000,
): Promise<void> {
  let last = 0;
  let failures = 0;
  while (!signal.aborted) {
    try {
      const response = await send(path, { signal, lastEventId: last });
      onConnection("live");
      const reader = (response.body as ReadableStream<Uint8Array>).getReader();
      const decoder = new TextDecoder();
      const parser = new EventParser();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        failures = 0;
        const fresh = parser.push(decoder.decode(value, { stream: true })).filter((event) => event.seq > last);
        if (!fresh.length) continue;
        last = Math.max(...fresh.map((event) => event.seq));
        onEvents(fresh);
        if (fresh.some((event) => event.type === "RUN_FINISHED")) {
          onConnection("ended");
          void reader.cancel().catch(() => undefined);
          return;
        }
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        onConnection("failed");
        return;
      }
    }
    if (signal.aborted) return;
    onConnection("reconnecting");
    await wait(Math.min(pause * 2 ** failures++, 15_000), signal);
  }
}

export function useRunStream(runId: string) {
  const client = useQueryClient();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connection, setConnection] = useState<Connection>("connecting");
  useEffect(() => {
    const stop = new AbortController();
    let refresh: ReturnType<typeof setTimeout> | undefined;
    const onEvents = (fresh: RunEvent[]) => {
      setEvents((seen) => [...seen, ...fresh]);
      if (fresh.some((event) => event.type === "RUN_FINISHED")) {
        clearTimeout(refresh);
        void client.invalidateQueries();
      } else {
        // Many events arrive together. One read of the run covers them.
        refresh ??= setTimeout(() => {
          refresh = undefined;
          void client.invalidateQueries({ queryKey: [`/executions/${runId}`] });
        }, 400);
      }
    };
    void follow(`/executions/${runId}/stream`, stop.signal, onEvents, setConnection);
    return () => {
      stop.abort();
      clearTimeout(refresh);
    };
  }, [client, runId]);
  return { events, connection };
}
