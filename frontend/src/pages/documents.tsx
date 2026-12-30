import { useRef, useState } from "react";
import { Link, useParams } from "react-router";

import { call } from "../api/client";
import { useApi, useChange, useList, useMe } from "../api/hooks";
import type { DocumentDetail, DocumentRow } from "../api/types";
import { useAsk } from "../components/assist";
import { Field, Loaded, LoadedList, Page, Problem, ReasonButton, Section, Status, Table } from "../components/ui";
import { asDay } from "../labels";

export function Documents() {
  const admin = useMe().data?.role === "ADMIN";
  const list = useList<DocumentRow>("/knowledge/documents", {}, 5000);
  return (
    <Page title="Documents" intro="Our own documents. Search uses a document only after an admin approves it.">
      {admin && <Upload />}
      {admin && <DraftServices documents={list.data?.pages.flatMap((p) => p.items) ?? []} />}
      <Section title="All documents">
        <LoadedList from={list} noun="documents" empty={<p>No documents yet.</p>}>
          {(items) => (
            <Table
              label="Documents"
              items={items}
              id={(d) => d.id}
              columns={[
                ["Title", (d) => (admin ? <Link to={`/knowledge/${d.id}`}>{d.title}</Link> : d.title), "main"],
                ["State", (d) => <Status code={d.status} />],
                ["Search", (d) => <Index document={d} />],
                ["Uploaded", (d) => asDay(d.createdAt)],
              ]}
            />
          )}
        </LoadedList>
      </Section>
    </Page>
  );
}

function Index({ document: d }: { document: DocumentRow }) {
  if (d.status === "DRAFT") return <Status code="DRAFT">Needs approval</Status>;
  if (d.status === "REVOKED") return <Status code="REMOVED">Not searchable</Status>;
  if (d.searchableChunks === d.chunks) return <Status code="INDEXED" />;
  return (
    <Status code="PENDING">
      {d.searchableChunks} of {d.chunks} parts ready
    </Status>
  );
}

function DraftServices({ documents }: { documents: DocumentRow[] }) {
  const ready = documents.filter((d) => d.status === "APPROVED" && d.chunks > 0 && d.searchableChunks === d.chunks);
  const [chosen, setChosen] = useState<string[]>([]);
  const ask = useAsk("/capability-versions/draft");
  return (
    <Section title="Draft our services" note="An agent reads the documents you choose and lists the services they describe. You check the list before a campaign can use it.">
      {ready.length ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            ask.mutate({ documentIds: chosen });
          }}
        >
          <fieldset>
            <legend>Documents to read</legend>
            {ready.map((d) => (
              <label key={d.id} className="check">
                <input
                  type="checkbox"
                  checked={chosen.includes(d.id)}
                  onChange={(e) => setChosen(e.target.checked ? [...chosen, d.id] : chosen.filter((x) => x !== d.id))}
                />
                {d.title}
              </label>
            ))}
          </fieldset>
          <button type="submit" className="primary" disabled={!chosen.length || ask.isPending}>
            Draft services
          </button>
        </form>
      ) : (
        <p>Upload and approve a document first.</p>
      )}
      {ask.isError && <Problem error={ask.error} />}
    </Section>
  );
}

function Upload() {
  const [title, setTitle] = useState("");
  const [source, setSource] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const upload = useChange(
    () => {
      const form = new FormData();
      const chosen = file.current?.files?.[0];
      if (chosen) form.set("file", chosen);
      form.set("title", title.trim());
      if (source.trim()) form.set("source", source.trim());
      return call<DocumentRow>("/knowledge/documents", { method: "POST", form });
    },
    () => {
      setTitle("");
      setSource("");
      if (file.current) file.current.value = "";
    },
  );
  return (
    <Section title="Upload a document" note="Upload only documents the team may use here. PDF, Word, Markdown or text.">
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          upload.mutate();
        }}
      >
        <Field label="File">{(ids) => <input {...ids} ref={file} type="file" required accept=".pdf,.docx,.md,.txt" />}</Field>
        <Field label="Title">
          {(ids) => <input {...ids} required maxLength={300} value={title} onChange={(e) => setTitle(e.target.value)} />}
        </Field>
        <Field label="Where it comes from (optional)">
          {(ids) => <input {...ids} maxLength={500} value={source} onChange={(e) => setSource(e.target.value)} />}
        </Field>
        <button type="submit" className="primary" disabled={upload.isPending}>
          {upload.isPending ? "Uploading…" : "Upload"}
        </button>
      </form>
      {upload.isError && <Problem error={upload.error} />}
      <p role="status">
        {upload.data && (
          <>
            Uploaded. <Link to={`/knowledge/${upload.data.id}`}>Read and approve “{upload.data.title}”</Link>
          </>
        )}
      </p>
    </Section>
  );
}

export function DocumentScreen() {
  const { id = "" } = useParams();
  const document = useApi<DocumentDetail>(`/knowledge/documents/${id}`, { refetchInterval: 5000 });
  const decide = (action: "approve" | "withdraw", version: number) => (reason: string) =>
    change.mutateAsync({ action, version, reason });
  const change = useChange(({ action, ...json }: { action: string; version: number; reason: string }) =>
    call(`/knowledge/documents/${id}/${action}`, { method: "POST", json }),
  );
  return (
    <Loaded from={document}>
      {(d) => (
        <Page
          title={d.title}
          intro={`Source: ${d.source}`}
          back={["documents", "/knowledge"]}
          actions={
            <>
              {d.status === "DRAFT" && (
                <ReasonButton
                  action="Approve"
                  title="Approve this document?"
                  explain="Search and agents may use its text."
                  kind="primary"
                  onConfirm={decide("approve", d.version)}
                />
              )}
              {d.status !== "REVOKED" && (
                <ReasonButton
                  action={d.status === "DRAFT" ? "Reject" : "Withdraw"}
                  title={d.status === "DRAFT" ? "Reject this document?" : "Withdraw this document?"}
                  explain="Search stops using it at once. It cannot be approved again; upload it again instead."
                  kind="danger"
                  onConfirm={decide("withdraw", d.version)}
                />
              )}
            </>
          }
        >
          <dl className="facts">
            <dt>State</dt>
            <dd>
              <Status code={d.status} />
            </dd>
            <dt>Search</dt>
            <dd>
              <Index document={d} />
            </dd>
            {d.decisionReason && (
              <>
                <dt>Reason given</dt>
                <dd>{d.decisionReason}</dd>
              </>
            )}
          </dl>
          <Section title="Text" note={d.chunks > d.preview.length ? `The first ${d.preview.length} of ${d.chunks} parts.` : undefined}>
            {d.preview.map((part) => (
              <article className="part" key={part.number}>
                {part.headings.length > 0 && <h3>{part.headings.join(" / ")}</h3>}
                <p>{part.text}</p>
              </article>
            ))}
          </Section>
        </Page>
      )}
    </Loaded>
  );
}
