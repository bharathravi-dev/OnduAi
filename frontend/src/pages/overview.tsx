import type { ReactNode } from "react";
import { Link } from "react-router";

import { useApi, useCanEdit, useList } from "../api/hooks";
import type { Analytics, Opportunity, RunRow } from "../api/types";
import { Loaded, LoadedList, Page, Section } from "../components/ui";
import { OpportunityTable, RunTable } from "../components/tables";

const sum = (counts: Record<string, number>) => Object.values(counts).reduce((a, b) => a + b, 0);

export function Overview() {
  const counts = useApi<Analytics>("/analytics", { refetchInterval: 15_000 });
  const best = useList<Opportunity>("/opportunities", { sort: "score", limit: 5 });
  const runs = useList<RunRow>("/executions", { limit: 5 }, 15_000);
  const start = useCanEdit() && (
    <>
      <Link className="button primary" to="/find">
        Find companies
      </Link>
      <Link className="button" to="/campaigns/new">
        New campaign
      </Link>
    </>
  );
  return (
    <Page title="Overview" intro="Find the right leads, reach them, and win meetings." actions={start}>
      <Loaded from={counts}>
        {(c) => (
          <div className="stages">
            <Stage name="1 Find" goal="Spot the right leads">
              <Figure to="/leads" name="Companies found" value={sum(c.leads)} />
              <Figure to="/leads?status=QUALIFIED" name="Good fits" value={c.leads.QUALIFIED ?? 0} />
              <Figure to="/opportunities?tier=HOT" name="Hot opportunities" value={c.opportunities.HOT ?? 0} />
            </Stage>
            <Stage name="2 Reach" goal="Start real conversations">
              <Figure to="/conversations" name="Waiting for a reply" value={c.conversations.CONTACTED ?? 0} />
              <Figure to="/conversations" name="In conversation" value={c.conversations.IN_CONVERSATION ?? 0} />
            </Stage>
            <Stage name="3 Win" goal="Book more meetings">
              <Figure to="/meetings" name="Meetings booked" value={c.meetingsBooked} />
              <Figure to="/meetings" name="Customers won" value={c.conversations.WON ?? 0} />
            </Stage>
          </div>
        )}
      </Loaded>
      <Section title="Best opportunities" actions={<Link to="/opportunities">All opportunities</Link>}>
        <LoadedList from={best} noun="opportunities" empty={<p>No opportunities yet. Start a campaign to find some.</p>}>
          {(items) => <OpportunityTable items={items} />}
        </LoadedList>
      </Section>
      <Section title="Recent runs">
        <LoadedList from={runs} noun="runs" empty={<p>No campaign has run yet.</p>}>
          {(items) => <RunTable items={items} />}
        </LoadedList>
      </Section>
    </Page>
  );
}

function Stage({ name, goal, children }: { name: string; goal: string; children: ReactNode }) {
  return (
    <section className="sheet">
      <h2>{name}</h2>
      <p className="note">{goal}</p>
      <dl className="figures">{children}</dl>
    </section>
  );
}

function Figure({ name, value, to }: { name: string; value: number; to: string }) {
  return (
    <div>
      <dt>
        <Link to={to}>{name}</Link>
      </dt>
      <dd>{value}</dd>
    </div>
  );
}
