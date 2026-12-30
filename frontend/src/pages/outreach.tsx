import { useIsMutating } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { call, newKey } from "../api/client";
import { useApi, useCanEdit, useChange, useMe } from "../api/hooks";
import type { Approval, Draft, Exported, WaitingList } from "../api/types";
import { Field, Loaded, Page, Problem, ReasonButton, Section, SourceLink, Status, Table } from "../components/ui";
import { asMoment, words } from "../labels";

export function Drafts() {
  const canEdit = useCanEdit();
  const waiting = useApi<WaitingList>("/approvals", { enabled: canEdit });
  return (
    <Page title="Drafts to approve" intro="Texts that wait for an admin. OnduAI never sends a message.">
      <section className="sheet">
        {canEdit ? (
          <Loaded from={waiting}>
            {(w) =>
              w.items.length ? (
                <Table
                  label="Drafts that wait"
                  items={w.items}
                  id={(d) => d.draftId}
                  columns={[
                    ["Company", (d) => <Link to={`/drafts/${d.draftId}`}>{d.companyName}</Link>, "main"],
                    ["Purpose", (d) => words(d.purpose)],
                    ["Kind", (d) => words(d.channel)],
                    ["Revision", (d) => d.revision],
                    ["Decide before", (d) => asMoment(d.expiresAt)],
                  ]}
                />
              ) : (
                <p>Nothing waits for approval. Open an opportunity to draft a first message.</p>
              )
            }
          </Loaded>
        ) : (
          <p>Your role cannot read drafts.</p>
        )}
      </section>
    </Page>
  );
}

export function DraftScreen() {
  const { id = "" } = useParams();
  const draft = useApi<Draft>(`/outreach-drafts/${id}`);
  return <Loaded from={draft}>{(d) => <View key={d.id} d={d} />}</Loaded>;
}

function View({ d }: { d: Draft }) {
  const old = d.newestId !== d.id;
  return (
    <Page
      title={`Draft for ${d.companyName}`}
      intro={`${words(d.purpose)}, ${words(d.channel).toLowerCase()}, revision ${d.revision}`}
      back={["the opportunity", `/opportunities/${d.opportunityId}`]}
    >
      {old && (
        <p role="status">
          <Status code="SUPERSEDED">This is an older revision.</Status> <Link to={`/drafts/${d.newestId}`}>Open the newest one</Link>
        </p>
      )}
      <div className="split">
        <div>{old ? <Text d={d} /> : <Editor d={d} />}</div>
        <div>
          <Decision d={d} old={old} />
          <Section title="Rules" note="The server checks these again when the text is exported.">
            <ul className="claims">
              {d.checks.map((c) => (
                <li key={c.rule}>
                  <Status code={c.rule} as={c.passed ? "good" : "bad"}>
                    {c.detail}
                  </Status>
                </li>
              ))}
            </ul>
          </Section>
          <Section title="Sources of the facts">
            {d.evidence.length === 0 && <p>No source may be used any more.</p>}
            <ul className="claims">
              {d.evidence.map((e) => (
                <li key={e.id}>
                  <SourceLink url={e.url} title={e.title} />
                  <blockquote>{e.excerpt}</blockquote>
                </li>
              ))}
            </ul>
          </Section>
        </div>
      </div>
    </Page>
  );
}

const Text = ({ d }: { d: Draft }) => (
  <Section title="Text">
    <div className="part">
      {d.subject && <h3>{d.subject}</h3>}
      <p>{d.body}</p>
    </div>
  </Section>
);

function Editor({ d }: { d: Draft }) {
  const navigate = useNavigate();
  const [subject, setSubject] = useState(d.subject ?? "");
  const [body, setBody] = useState(d.body);
  const save = useChange(
    () =>
      call<Draft>(`/outreach-drafts/${d.id}`, {
        method: "PATCH",
        json: { subject: d.channel === "EMAIL_DRAFT" ? subject.trim() : null, body: body.trim(), expectedRevision: d.revision },
      }),
    (made) => void navigate(`/drafts/${made.id}`, { replace: true }),
  );
  const changed = subject.trim() !== (d.subject ?? "") || body.trim() !== d.body.trim();
  return (
    <Section title="Text" note="A change makes a new revision, which needs its own approval.">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        {d.channel === "EMAIL_DRAFT" && (
          <Field label="Subject">
            {(ids) => <input {...ids} required maxLength={200} value={subject} onChange={(e) => setSubject(e.target.value)} />}
          </Field>
        )}
        <Field label="Message" hint="Do not write private addresses or phone numbers.">
          {(ids) => <textarea {...ids} required rows={16} maxLength={3000} value={body} onChange={(e) => setBody(e.target.value)} />}
        </Field>
        <button type="submit" disabled={!changed || save.isPending}>
          Save as a new revision
        </button>
      </form>
      {save.isError && <Problem error={save.error} />}
    </Section>
  );
}

function Decision({ d, old }: { d: Draft; old: boolean }) {
  const admin = useMe().data?.role === "ADMIN";
  const [copied, setCopied] = useState("");
  const exact = { revisionHash: d.revisionHash };
  const saving = useIsMutating() > 0; // a new revision is being saved: approval must be asked for that one
  const ask = useChange(() =>
    call<Approval>(`/outreach-drafts/${d.id}/request-approval`, { method: "POST", json: exact, key: newKey() }),
  );
  const decide = useChange(({ verb, reason }: { verb: "approve" | "reject"; reason: string }) =>
    call<Approval>(`/approvals/${d.approval?.id}/${verb}`, { method: "POST", json: { ...exact, reason } }),
  );
  const take = useChange(
    () => call<Exported>(`/outreach-drafts/${d.id}/export`, { method: "POST", json: exact }),
    async (out) => {
      const text = [out.subject && `Subject: ${out.subject}`, out.body].filter(Boolean).join("\n\n");
      setCopied(text);
      await navigator.clipboard?.writeText(text).catch(() => undefined);
    },
  );
  const used = Boolean(d.approval?.usedAt);
  const broken = d.checks.some((c) => !c.passed);
  const canAsk = !old && (d.status === "DRAFT" || d.status === "REJECTED" || (d.status === "APPROVED" && used));
  return (
    <Section title="Approval">
      <p>
        <Status code={d.status} />
        {d.approval?.reason && ` ${d.approval.reason}`}
        {d.approval && d.status === "APPROVED" && !used && ` Valid until ${asMoment(d.approval.expiresAt)}, for one export.`}
        {used && " Already exported."}
      </p>
      <div className="actions">
        {canAsk && (
          <button type="button" className="primary" disabled={saving || broken} onClick={() => ask.mutate()}>
            Ask for approval
          </button>
        )}
        {admin && !old && d.status === "PENDING_APPROVAL" && (
          <>
            <ReasonButton
              action="Approve"
              title="Approve this exact text?"
              explain="It can then be exported once within seven days. Any change to it needs a new approval."
              kind="primary"
              onConfirm={(reason) => decide.mutateAsync({ verb: "approve", reason })}
            />
            <ReasonButton
              action="Reject"
              title="Reject this text?"
              explain="It cannot be exported. The writer sees your reason."
              kind="danger"
              onConfirm={(reason) => decide.mutateAsync({ verb: "reject", reason })}
            />
          </>
        )}
        {!old && d.status === "APPROVED" && !used && (
          <button type="button" className="primary" disabled={take.isPending} onClick={() => take.mutate()}>
            Export the text
          </button>
        )}
      </div>
      {!admin && d.status === "PENDING_APPROVAL" && <p className="note">An admin has to decide.</p>}
      {ask.isError && <Problem error={ask.error} />}
      {take.isError && <Problem error={take.error} />}
      {copied && (
        <div role="status">
          <p>
            Exported. Nothing was sent. Send the text yourself, then{" "}
            <Link to={`/opportunities/${d.opportunityId}`}>report it on the opportunity</Link>.
          </p>
          <blockquote className="copy">{copied}</blockquote>
        </div>
      )}
    </Section>
  );
}
