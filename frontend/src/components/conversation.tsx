import { useState } from "react";

import { call } from "../api/client";
import { useApi, useCanEdit, useChange } from "../api/hooks";
import type { Conversation, NewStep, OpportunityDetail } from "../api/types";
import { download, meetingFile } from "../calendar";
import { asMeeting, asMoment, words } from "../labels";
import { Field, Loaded, Problem, Section, Select, Status } from "./ui";

const STRIP: [string, string][] = [
  ["Find", "Opportunity found"],
  ["Reach", "Message sent"],
  ["Reach", "In conversation"],
  ["Win", "Meeting booked"],
  ["Win", "Meeting held"],
  ["Win", "Won"],
];
const REACHED: Record<string, number> = { CONTACTED: 1, IN_CONVERSATION: 2, MEETING_BOOKED: 3, MEETING_HELD: 4, WON: 5 };
const STEP: Record<string, string> = {
  MESSAGE_SENT: "I sent the message",
  REPLY_RECEIVED: "The company replied",
  MEETING_BOOKED: "A meeting is booked",
  MEETING_HELD: "The meeting took place",
  MEETING_CANCELLED: "The meeting was cancelled",
  WON: "We won the customer",
  LOST: "We lost it",
  REOPENED: "Open it again",
};

export const useConversation = (opportunityId: string) => useApi<Conversation>(`/opportunities/${opportunityId}/conversation`);

/** Steps 2 and 3 for one opportunity: where it stands, what happened, and what the person did next. */
export function ConversationPanel({ o }: { o: OpportunityDetail }) {
  const talk = useConversation(o.id);
  const canEdit = useCanEdit();
  return (
    <Section title="From lead to meeting" note="You send messages and agree meetings yourself. Report each step here, so everyone sees where it stands.">
      <Loaded from={talk}>
        {(c) => (
          <>
            <Strip stage={c.stage} />
            {c.stage === "MEETING_BOOKED" && c.meetingAt && (
              <p className="actions">
                <strong>Meeting: {asMeeting(c.meetingAt)}</strong>
                <button
                  type="button"
                  onClick={() =>
                    download("meeting.ics", "text/calendar", meetingFile(o.id, o.company.name, o.signal.title, c.meetingAt ?? ""))
                  }
                >
                  Add to my calendar
                </button>
              </p>
            )}
            {c.nextStep && <p>Next: {c.nextStep}</p>}
            {canEdit && (c.possibleSteps.length > 0 ? <Report key={`${c.stage}${c.steps.length}`} id={o.id} c={c} /> : (
              <p>Next: draft a first message, have it approved and export it. Then report here that you sent it.</p>
            ))}
            {c.steps.length > 0 && (
              <ol className="history" aria-label="What happened">
                {[...c.steps].reverse().map((s) => (
                  <li key={s.id}>
                    <strong>{STEP[s.kind]?.replace(/^I sent the/, "Sent a")}</strong>
                    {s.meetingAt && <>: {asMeeting(s.meetingAt)}</>}
                    <span className="small line">
                      {asMoment(s.at)}, {s.by}
                    </span>
                    {s.note && <span className="line">{s.note}</span>}
                  </li>
                ))}
              </ol>
            )}
          </>
        )}
      </Loaded>
    </Section>
  );
}

function Strip({ stage }: { stage: Conversation["stage"] }) {
  if (stage === "LOST") return <Status code="LOST" />;
  const at = stage ? (REACHED[stage] ?? 0) : 0;
  return (
    <ol className="strip" aria-label="Where it stands">
      {STRIP.map(([part, name], i) => (
        <li key={name} className={i <= at ? "done" : ""} aria-current={i === at ? "step" : undefined}>
          <span className="small">{part}</span>
          <strong>{name}</strong>
          <span className="hidden">{i < at ? "done" : i === at ? "now" : "not yet"}</span>
        </li>
      ))}
    </ol>
  );
}

function Report({ id, c }: { id: string; c: Conversation }) {
  const [kind, setKind] = useState<string>(c.possibleSteps[0] ?? "");
  const [draftId, setDraft] = useState(c.sendable[0]?.id ?? "");
  const [time, setTime] = useState("");
  const [note, setNote] = useState("");
  const [nextStep, setNext] = useState("");
  const save = useChange(() =>
    call<Conversation>(`/opportunities/${id}/conversation`, {
      method: "POST",
      json: {
        kind: kind as NewStep["kind"],
        expectedStage: c.stage,
        draftId: kind === "MESSAGE_SENT" ? draftId : null,
        meetingAt: kind === "MEETING_BOOKED" ? new Date(time).toISOString() : null,
        note: note.trim() || null,
        nextStep: nextStep.trim() || null,
      } satisfies NewStep,
    }),
  );
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="filters">
        <Select label="What happened?" value={kind} onChange={setKind} options={c.possibleSteps.map((k) => [k, STEP[k] ?? words(k)])} />
        {kind === "MESSAGE_SENT" && (
          <Select
            label="Which message"
            value={draftId}
            onChange={setDraft}
            options={c.sendable.map((d) => [d.id, `${words(d.purpose)}, ${words(d.channel).toLowerCase()}, revision ${d.revision}`])}
          />
        )}
        {kind === "MEETING_BOOKED" && (
          <Field label="Date and time" hint="In your own time zone.">
            {(ids) => <input {...ids} type="datetime-local" required value={time} onChange={(e) => setTime(e.target.value)} />}
          </Field>
        )}
        <Field label="Note (optional)" hint="No e-mail addresses or phone numbers.">
          {(ids) => <input {...ids} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />}
        </Field>
        <Field label="Next step (optional)" hint="For example: call on Friday.">
          {(ids) => <input {...ids} maxLength={300} value={nextStep} onChange={(e) => setNext(e.target.value)} />}
        </Field>
      </div>
      <button type="submit" className="primary" disabled={save.isPending}>
        Save this step
      </button>
      {save.isError && <Problem error={save.error} />}
    </form>
  );
}
