import type { InfiniteData, UseInfiniteQueryResult, UseQueryResult } from "@tanstack/react-query";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import type { Page as ApiPage } from "../api/types";
import { type Tone, tone, words } from "../labels";

export function Page(props: { title: string; intro?: ReactNode; back?: [string, string]; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => {
    document.title = `${props.title} · OnduAI`;
  }, [props.title]);
  return (
    <>
      <header className="page-head">
        <div>
          {props.back && (
            <Link className="back" to={props.back[1]}>
              Back to {props.back[0]}
            </Link>
          )}
          <h1>{props.title}</h1>
          {props.intro && <p className="intro">{props.intro}</p>}
        </div>
        {props.actions && <div className="actions">{props.actions}</div>}
      </header>
      {props.children}
    </>
  );
}

export function Section(props: { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section className="sheet" aria-labelledby={id}>
      <div className="section-head">
        <h2 id={id}>{props.title}</h2>
        {props.actions}
      </div>
      {props.note && <p className="note">{props.note}</p>}
      {props.children}
    </section>
  );
}

const SHAPES: Record<Tone, ReactNode> = {
  good: <path d="M3 8.5 6.5 12 13 4.5" fill="none" stroke="currentColor" strokeWidth="2.2" />,
  warn: <path d="M8 2 15 14H1Z M8 6.5v3.5 M8 11.6v1" fill="none" stroke="currentColor" strokeWidth="1.6" />,
  bad: <path d="M3.5 3.5 12.5 12.5 M12.5 3.5 3.5 12.5" stroke="currentColor" strokeWidth="2.2" />,
  busy: <path d="M8 2a6 6 0 1 1-6 6" fill="none" stroke="currentColor" strokeWidth="2.2" />,
  plain: <circle cx="8" cy="8" r="3" fill="currentColor" />,
};

/** A state as a shape and a word, so it never depends on colour alone. */
export function Status({ code, children, as }: { code: string; children?: ReactNode; as?: Tone }) {
  const kind = as ?? tone(code);
  return (
    <span className={`status ${kind}`}>
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
        {SHAPES[kind]}
      </svg>
      {children ?? words(code)}
    </span>
  );
}

export function Problem({ error, retry }: { error: unknown; retry?: () => void }) {
  const known = error instanceof ApiError ? error : null;
  return (
    <div className="problem" role="alert">
      <p>{known?.message ?? "Something went wrong on this screen."}</p>
      {known?.traceId && known.status >= 500 && <p className="small">Reference for support: {known.traceId}</p>}
      {retry && (
        <button type="button" onClick={retry}>
          Try again
        </button>
      )}
    </div>
  );
}

const Loading = () => (
  <p className="loading" role="status">
    Loading…
  </p>
);

export function Loaded<T>({ from, children }: { from: UseQueryResult<T>; children: (data: T) => ReactNode }) {
  if (from.data !== undefined) return children(from.data);
  if (from.isError) return <Problem error={from.error} retry={() => void from.refetch()} />;
  return <Loading />;
}

export function LoadedList<T>(props: {
  from: UseInfiniteQueryResult<InfiniteData<ApiPage<T>>>;
  empty: ReactNode;
  noun: string;
  children: (items: T[]) => ReactNode;
}) {
  const { from } = props;
  if (!from.data) return from.isError ? <Problem error={from.error} retry={() => void from.refetch()} /> : <Loading />;
  const items = from.data.pages.flatMap((page) => page.items);
  const total = from.data.pages.at(-1)?.total ?? 0;
  if (!items.length) return <div className="empty">{props.empty}</div>;
  return (
    <>
      {props.children(items)}
      <div className="pager">
        <span role="status">
          Showing {items.length} of {total} {props.noun}
        </span>
        {from.hasNextPage && (
          <button type="button" disabled={from.isFetchingNextPage} onClick={() => void from.fetchNextPage()}>
            {from.isFetchingNextPage ? "Loading…" : "Show more"}
          </button>
        )}
      </div>
      {from.isFetchNextPageError && <Problem error={from.error} />}
    </>
  );
}

/** A table that turns into labelled rows on a phone. Roles are set because the phone layout drops the native ones. */
export function Table<T>(props: {
  label: string;
  items: T[];
  id: (item: T) => string;
  columns: [string, (item: T) => ReactNode, string?][];
}) {
  return (
    <table role="table" aria-label={props.label}>
      <thead role="rowgroup">
        <tr role="row">
          {props.columns.map(([name, , kind]) => (
            <th key={name} role="columnheader" scope="col" className={kind}>
              {name}
            </th>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup">
        {props.items.map((item) => (
          <tr role="row" key={props.id(item)}>
            {props.columns.map(([name, cell, kind]) => (
              <td role="cell" key={name} data-label={name} className={kind}>
                <div>{cell(item)}</div>
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Field(props: { label: string; hint?: string; children: (ids: { id: string; "aria-describedby"?: string }) => ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{props.label}</label>
      {props.children(props.hint ? { id, "aria-describedby": `${id}-hint` } : { id })}
      {props.hint && (
        <span className="hint" id={`${id}-hint`}>
          {props.hint}
        </span>
      )}
    </div>
  );
}

export function Select(props: { label: string; value: string; options: [string, string][]; onChange: (value: string) => void }) {
  return (
    <Field label={props.label}>
      {(ids) => (
        <select {...ids} value={props.value} onChange={(event) => props.onChange(event.target.value)}>
          {props.options.map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

/** Asks for a reason before an action, because the server records one. */
export function ReasonButton(props: {
  action: string;
  title: string;
  explain: string;
  kind?: "primary" | "danger";
  onConfirm: (reason: string) => Promise<unknown>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await props.onConfirm(reason.trim());
      dialog.current?.close();
      setReason("");
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button type="button" className={props.kind} onClick={() => dialog.current?.showModal()}>
        {props.action}
      </button>
      <dialog ref={dialog} aria-labelledby={title}>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void confirm();
          }}
        >
          <h2 id={title}>{props.title}</h2>
          <p>{props.explain}</p>
          <Field label="Reason">
            {(ids) => (
              <textarea {...ids} required maxLength={500} rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
            )}
          </Field>
          {error !== null && <Problem error={error} />}
          <div className="actions">
            <button type="submit" className={props.kind ?? "primary"} disabled={busy || !reason.trim()}>
              {props.action}
            </button>
            <button type="button" onClick={() => dialog.current?.close()}>
              Go back
            </button>
          </div>
        </form>
      </dialog>
    </>
  );
}

/** Opens a source in a new tab. Sample sources use addresses that do not exist, so they are shown as text. */
export function SourceLink({ url, title }: { url: string; title: string }) {
  let address: URL | null = null;
  try {
    address = new URL(url);
  } catch {
    // Uploaded documents have a name instead of an address.
  }
  const web = address?.protocol === "https:" || address?.protocol === "http:";
  if (address && web && !address.hostname.endsWith(".invalid")) {
    return (
      <a href={address.href} target="_blank" rel="noopener noreferrer">
        {title} <span className="small">({address.hostname}, opens in a new tab)</span>
      </a>
    );
  }
  return (
    <span>
      <strong>{title}</strong> <span className="small">{web ? `Sample source, no web page: ${url}` : url}</span>
    </span>
  );
}

export function Score({ value, tier }: { value: number; tier: string }) {
  return (
    <span className="score">
      <strong>{value.toFixed(1)}</strong> <Status code={tier} />
    </span>
  );
}
