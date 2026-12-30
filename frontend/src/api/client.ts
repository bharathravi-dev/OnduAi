/** Calls to the OnduAI API. The token stays in this tab and is never put in an address. */

const TOKEN = "onduai.token";
const listeners = new Set<() => void>();

export const session = {
  token: () => sessionStorage.getItem(TOKEN),
  set(token: string | null) {
    if (token) sessionStorage.setItem(TOKEN, token);
    else sessionStorage.removeItem(TOKEN);
    listeners.forEach((tell) => tell());
  },
  subscribe(tell: () => void) {
    listeners.add(tell);
    return () => void listeners.delete(tell);
  },
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly traceId: string | null = null,
  ) {
    super(message);
  }
}

interface Options {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  json?: unknown;
  form?: FormData;
  /** Send the same key again to repeat a request without doing its work twice. */
  key?: string;
  lastEventId?: number;
  signal?: AbortSignal;
}

export async function send(path: string, options: Options = {}): Promise<Response> {
  const headers = new Headers();
  const token = session.token();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.json !== undefined) headers.set("Content-Type", "application/json");
  if (options.key) headers.set("Idempotency-Key", options.key);
  if (options.lastEventId !== undefined) headers.set("Last-Event-ID", String(options.lastEventId));
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.form ?? (options.json === undefined ? null : JSON.stringify(options.json)),
      signal: options.signal ?? null,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new ApiError(0, "NO_CONNECTION", "The server cannot be reached. Check that it is running, then try again.");
  }
  if (response.ok) return response;
  // Another sign-in may have replaced the token while this request was on its way.
  if (response.status === 401 && token && token === session.token()) session.set(null);
  throw await failure(response);
}

export async function call<T>(path: string, options: Options = {}): Promise<T> {
  return (await (await send(path, options)).json()) as T;
}

async function failure(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as {
    error?: { code: string; message: string; traceId: string };
  } | null;
  if (body?.error) return new ApiError(response.status, body.error.code, body.error.message, body.error.traceId);
  return new ApiError(response.status, "SERVER_ERROR", `The server answered with an error (${response.status}).`);
}

/** A new idempotency key. `crypto.randomUUID` is missing when the page is not on HTTPS or localhost. */
export const newKey = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");

export function query(values: Record<string, string | number | null | undefined>): string {
  const given = Object.entries(values).filter(([, v]) => v !== null && v !== undefined && v !== "");
  return given.length ? `?${new URLSearchParams(given.map(([k, v]) => [k, String(v)]))}` : "";
}
