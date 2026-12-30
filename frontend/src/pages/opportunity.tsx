import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { call } from "../api/client";
import { useApi, useCanEdit, useChange } from "../api/hooks";
import type { Company, DraftList, NewFeedback, OpportunityDetail, Review } from "../api/types";
import { useAsk } from "../components/assist";
import { ConversationPanel, useConversation } from "../components/conversation";
import { ScoreAgain } from "../components/scoring";
import { Field, Loaded, Page, Problem, Section, Select, SourceLink, Status } from "../components/ui";
import { asDay, words } from "../labels";
import { Claims, REVIEWS } from "./leads";

export function OpportunityScreen() {
  const { id = "" } = useParams();
  const opportunity = useApi<OpportunityDetail>(`/opportunities/${id}`);
  return <Loaded from={opportunity}>{(o) => <View key={o.id} o={o} />}</Loaded>;
}

function View({ o }: { o: OpportunityDetail }) {
  const company = useApi<Company>(`/companies/${o.company.id}`);
  const canEdit = useCanEdit();
  return (
    <Page title={o.company.name} intro={o.signal.title} back={["opportunities", "/opportunities"]}>
      {o.needsRecheck && (
        <p role="alert">
          <Status code="STALE">A source was withdrawn after this was scored. Score it again or run the campaign again before you use it.</Status>
        </p>
      )}
      <ConversationPanel o={o} />
      <div className="split">
        <div>
          <Section title="Why now">
            <p className="lead">{o.whyNow}</p>
            <dl className="facts">
              <dt>Event</dt>
              <dd>
                {words(o.signal.type)}, {asDay(o.signal.eventDate)} <Status code={o.signal.verificationStatus} />
              </dd>
              <dt>Service that fits</dt>
              <dd>{o.matchedService.name}</dd>
              <dt>What we could do</dt>
              <dd>{o.proposedSolution}</dd>
              <dt>Next step</dt>
              <dd>{o.recommendedAction}</dd>
            </dl>
          </Section>
          <Section title="Facts" note={<Link to={`/companies/${o.company.id}`}>Everything recorded about this company</Link>}>
            <Loaded from={company}>{(c) => <Claims claims={c.claims.filter((x) => x.kind === "FACT")} />}</Loaded>
          </Section>
          {(o.contacts.length > 0 || o.vendors.length > 0) && (
            <Section title="People and vendors" note="From public pages. A name is shown only while its page is recent.">
              <dl className="facts">
                {o.contacts.map((c) => (
                  <div key={c.designation}>
                    <dt>{c.designation}</dt>
                    <dd>{c.name && c.sourceUrl ? <SourceLink url={c.sourceUrl} title={c.name} /> : "Role only; no current name"}</dd>
                  </div>
                ))}
                {o.vendors.map((v) => (
                  <div key={v.name}>
                    <dt>Vendor: {v.name}</dt>
                    <dd>
                      {v.description} ({words(v.relationship).toLowerCase()})
                    </dd>
                  </div>
                ))}
              </dl>
            </Section>
          )}
          <Section title="Not proven yet" note="Assumptions to check in a first conversation.">
            {o.assumptions.length ? (
              <ul className="plain-list">
                {o.assumptions.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            ) : (
              <p>No assumptions were recorded.</p>
            )}
            {company.data?.claims.some((x) => x.kind === "HYPOTHESIS") && (
              <Claims claims={company.data.claims.filter((x) => x.kind === "HYPOTHESIS")} />
            )}
          </Section>
          <Section title="Evidence">
            {o.evidence.length === 0 && <p>The evidence is no longer available.</p>}
            <ul className="claims">
              {o.evidence.map((e) => (
                <li key={`${e.id}${e.relation}`}>
                  {e.relation === "CONTRADICTS" && <Status code="CONTRADICTED">This source disagrees</Status>}
                  <SourceLink url={e.url} title={e.title} />
                  <blockquote>{e.excerpt}</blockquote>
                  <p className="small">
                    {e.publisher ? `${e.publisher}. ` : ""}
                    {e.publishedAt ? `Published ${asDay(e.publishedAt)}. ` : "No publication date. "}Read {asDay(e.retrievedAt)}.
                  </p>
                </li>
              ))}
            </ul>
          </Section>
        </div>
        <div>
          <ScorePanel o={o} />
          <ScoreAgain o={o} />
          {canEdit ? (
            <>
              <MessagePanel o={o} mayContact={company.data?.mayContact ?? true} />
              <ReviewPanel o={o} />
              <FeedbackPanel o={o} />
            </>
          ) : (
            <Section title="Review">
              <p>{words(o.status)}. Your role can read this but not change it.</p>
            </Section>
          )}
        </div>
      </div>
    </Page>
  );
}

function ScorePanel({ o }: { o: OpportunityDetail }) {
  const missing = o.score.factors.filter((f) => f.value === null);
  return (
    <Section title="Score">
      <p className="big-score">
        <strong>{o.score.value.toFixed(1)}</strong> of 100 <Status code={o.score.tier} />
      </p>
      <ul className="factors">
        {o.score.factors.map((f) => (
          <li key={f.factor}>
            <div>
              <span>{words(f.factor)}</span>
              <span>{f.value === null ? "Not known" : `${f.value} of 100`}</span>
            </div>
            <div className="bar" aria-hidden="true">
              <span style={{ width: `${f.value ?? 0}%` }} />
            </div>
            <p className="small">
              {f.reason.replace(/\.$/, "")}. Counts for {f.weight}% of the score.
            </p>
          </li>
        ))}
      </ul>
      <dl className="facts">
        <dt>Evidence check</dt>
        <dd>{o.score.evidenceGatePassed ? <Status code="PASS" as="good">Passed</Status> : <Status code="STOP" as="warn">Not passed</Status>}</dd>
        <dt>Known factors</dt>
        <dd>{Math.round(o.score.coverage * 100)}% of the score</dd>
        <dt>Score version</dt>
        <dd>{o.score.version}</dd>
      </dl>
      {!o.score.evidenceGatePassed && (
        <p className="note">
          Passing needs a confirmed company, a current verified event, a supported service, no contradiction and at least 75% known factors.
        </p>
      )}
      {missing.length > 0 && (
        <p className="note">Missing evidence: {missing.map((f) => words(f.factor).toLowerCase()).join(", ")}. A missing factor counts as zero.</p>
      )}
    </Section>
  );
}

function MessagePanel({ o, mayContact }: { o: OpportunityDetail; mayContact: boolean }) {
  const drafts = useApi<DraftList>(`/opportunities/${o.id}/drafts`);
  const [channel, setChannel] = useState("EMAIL_DRAFT");
  const [role, setRole] = useState(o.contacts[0]?.designation ?? "");
  const ask = useAsk(`/opportunities/${o.id}/outreach`);
  const talk = useConversation(o.id);
  const stage = talk.data?.stage ?? null;
  const fits = stage === null ? ["FIRST_MESSAGE"] : stage === "CONTACTED" ? ["FOLLOW_UP"] : ["MEETING_REQUEST", "FOLLOW_UP"];
  const [picked, setPicked] = useState("");
  const purpose = fits.includes(picked) ? picked : (fits[0] ?? "");
  const closed = stage === "WON" || stage === "LOST";
  const ready = o.score.evidenceGatePassed && mayContact && !o.needsRecheck;
  return (
    <Section title="Messages" note="An agent writes a draft from the evidence. An admin approves it. OnduAI never sends it.">
      {drafts.data && drafts.data.items.length > 0 && (
        <ul className="plain-list">
          {drafts.data.items.map((d) => (
            <li key={d.id}>
              <Link to={`/drafts/${d.id}`}>
                {words(d.purpose)}, {words(d.channel).toLowerCase()}, revision {d.revision}
              </Link>{" "}
              <Status code={d.status} />
            </li>
          ))}
        </ul>
      )}
      {ready && !closed && talk.data ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            ask.mutate({ channel, purpose, recipientRole: role.trim() });
          }}
        >
          <Select label="What it is for" value={purpose} onChange={setPicked} options={fits.map((x) => [x, words(x)])} />
          <Select
            label="Kind of message"
            value={channel}
            onChange={setChannel}
            options={["EMAIL_DRAFT", "PROFESSIONAL_MESSAGE_DRAFT"].map((x) => [x, words(x)])}
          />
          <Field label="Role of the reader" hint="For example: Head of Technology. Not a private address.">
            {(ids) => <input {...ids} required maxLength={200} value={role} onChange={(e) => setRole(e.target.value)} />}
          </Field>
          <button type="submit" disabled={ask.isPending}>
            Draft a message
          </button>
        </form>
      ) : (
        <p>{closed ? "This conversation is closed." : mayContact ? "The evidence is not good enough to write to this company." : "This company must not be contacted."}</p>
      )}
      {ask.isError && <Problem error={ask.error} />}
    </Section>
  );
}

// "Won" and "lost" are reported as steps of the conversation.
const OUTCOMES = ["RELEVANT", "NOT_RELEVANT"] as const;

function ReviewPanel({ o }: { o: OpportunityDetail }) {
  const [choice, setChoice] = useState<string | null>(null);
  const client = useQueryClient();
  const status = choice ?? o.status;
  const review = useChange(
    () =>
      call(`/opportunities/${o.id}`, {
        method: "PATCH",
        json: { status: status as Review["status"], expectedVersion: o.version } satisfies Review,
      }),
    () => setChoice(null),
  );
  const save = () =>
    // After a refusal the newest version is read, so the person sees it and can decide again.
    review.mutate(undefined, { onError: () => void client.invalidateQueries({ queryKey: [`/opportunities/${o.id}`] }) });
  return (
    <Section title="Review" note={`Now: ${words(o.status)}`}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <Select label="Review state" value={status} onChange={setChoice} options={REVIEWS.map((s) => [s, words(s)])} />
        <button type="submit" className="primary" disabled={review.isPending || status === o.status}>
          Save review
        </button>
      </form>
      {review.isError && <Problem error={review.error} />}
    </Section>
  );
}

function FeedbackPanel({ o }: { o: OpportunityDetail }) {
  const [outcome, setOutcome] = useState<string>("RELEVANT");
  const [notes, setNotes] = useState("");
  const feedback = useChange(
    () =>
      call("/feedback", {
        method: "POST",
        json: {
          opportunityId: o.id,
          scoreVersionId: o.score.id,
          outcome: outcome as NewFeedback["outcome"],
          notes: notes.trim() || null,
        } satisfies NewFeedback,
      }),
    () => setNotes(""),
  );
  return (
      <Section title="Feedback" note="Tell us if this score was right.">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            feedback.mutate();
          }}
        >
          <Select label="Outcome" value={outcome} onChange={setOutcome} options={OUTCOMES.map((x) => [x, words(x)])} />
          <Field label="Notes (optional)" hint="Do not write personal details.">
            {(ids) => <textarea {...ids} rows={3} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />}
          </Field>
          <button type="submit" disabled={feedback.isPending}>
            Send feedback
          </button>
        </form>
        <p role="status">{feedback.isSuccess ? "Feedback saved." : ""}</p>
        {feedback.isError && <Problem error={feedback.error} />}
      </Section>
  );
}
