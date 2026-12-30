import { Link } from "react-router";

import type { Lead, Opportunity, RunRow } from "../api/types";
import { asDay, asMoment, duration, words } from "../labels";
import { Score, Status, Table } from "./ui";

export function OpportunityTable({ items }: { items: Opportunity[] }) {
  return (
    <Table
      label="Opportunities"
      items={items}
      id={(o) => o.id}
      columns={[
        ["Company", (o) => <Link to={`/opportunities/${o.id}`}>{o.company.name}</Link>, "main"],
        ["Score", (o) => <Score value={o.score.value} tier={o.score.tier} />],
        [
          "Event",
          (o) => (
            <>
              {o.signal.title}
              <span className="small line">
                {asDay(o.signal.eventDate)} <Status code={o.signal.verificationStatus} />
              </span>
            </>
          ),
        ],
        ["Service", (o) => o.matchedService.name],
        ["Review", (o) => words(o.status)],
      ]}
    />
  );
}

export function RunTable({ items }: { items: RunRow[] }) {
  return (
    <Table
      label="Runs"
      items={items}
      id={(r) => r.id}
      columns={[
        ["Started", (r) => <Link to={`/executions/${r.id}`}>{asMoment(r.startedAt ?? r.createdAt)}</Link>, "main"],
        ["Campaign", (r) => <Link to={`/campaigns/${r.campaignId}`}>{r.campaignName}</Link>],
        [
          "Agents",
          (r) =>
            r.comparisonId ? <Link to={`/comparisons/${r.comparisonId}`}>{words(r.agentMode)}, compared</Link> : words(r.agentMode),
        ],
        ["State", (r) => <Status code={r.status} />],
        ["Time taken", (r) => duration(r.startedAt, r.finishedAt)],
      ]}
    />
  );
}

export function LeadTable({ items }: { items: Lead[] }) {
  return (
    <Table
      label="Leads"
      items={items}
      id={(l) => l.id}
      columns={[
        [
          "Company",
          (l) => (
            <>
              <Link to={`/companies/${l.companyId}`}>{l.companyName}</Link>
              <span className="small line">{l.domain}</span>
            </>
          ),
          "main",
        ],
        ["State", (l) => <Status code={l.status} />],
        ["Why", (l) => l.statusReason],
        ["Industry", (l) => l.industry ?? "Not known"],
        ["Identity", (l) => <Identity status={l.identityStatus} />],
        ["Campaign", (l) => <Link to={`/campaigns/${l.campaignId}`}>{l.campaignName}</Link>],
      ]}
    />
  );
}

export function Identity({ status }: { status: string }) {
  return status === "VERIFIED" ? <Status code="VERIFIED" /> : <Status code={status} as="warn">Not confirmed</Status>;
}
