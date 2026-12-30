import { Link } from "react-router";

import { useList } from "../api/hooks";
import type { ConversationRow } from "../api/types";
import { LoadedList, Page, Status, Table } from "../components/ui";
import { asMeeting, asMoment } from "../labels";

const row = (c: ConversationRow) => c.opportunityId;
const company = (c: ConversationRow) => (
  <>
    <Link to={`/opportunities/${c.opportunityId}`}>{c.companyName}</Link>
    <span className="small line">{c.event}</span>
  </>
);

export function Conversations() {
  const list = useList<ConversationRow>("/conversations", { group: "REACH" });
  return (
    <Page title="Conversations" intro="Companies you have written to. Booked meetings move to Meetings.">
      <section className="sheet">
        <LoadedList from={list} noun="conversations" empty={<p>No conversation yet. Open an opportunity and draft a first message.</p>}>
          {(items) => (
            <Table
              label="Conversations"
              items={items}
              id={row}
              columns={[
                ["Company", company, "main"],
                ["State", (c) => <Status code={c.stage} />],
                ["Next step", (c) => c.nextStep ?? "Not set"],
                ["Last change", (c) => asMoment(c.updatedAt)],
              ]}
            />
          )}
        </LoadedList>
      </section>
    </Page>
  );
}

export function Meetings() {
  const list = useList<ConversationRow>("/conversations", { group: "WIN" });
  return (
    <Page title="Meetings" intro="Booked and held meetings, and how they ended.">
      <section className="sheet">
        <LoadedList from={list} noun="meetings and results" empty={<p>No meeting yet. When a company agrees a time, report it on the opportunity.</p>}>
          {(items) => (
            <Table
              label="Meetings"
              items={items}
              id={row}
              columns={[
                ["Company", company, "main"],
                ["State", (c) => <Status code={c.stage} />],
                ["Meeting", (c) => (c.meetingAt ? asMeeting(c.meetingAt) : "No meeting")],
                ["Next step", (c) => c.nextStep ?? "Not set"],
              ]}
            />
          )}
        </LoadedList>
      </section>
    </Page>
  );
}
