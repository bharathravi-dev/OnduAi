import { useEffect, useState } from "react";
import { useParams } from "react-router";

import { send } from "../api/client";
import { useApi, useCanEdit, useChange, useList } from "../api/hooks";
import type { Campaign, Claim, Company, Lead, Opportunity } from "../api/types";
import { Identity, LeadTable, OpportunityTable } from "../components/tables";
import { Field, Loaded, LoadedList, Page, ReasonButton, Section, Select, SourceLink, Status, Table } from "../components/ui";
import { useFilter } from "../filters";
import { asDay, words } from "../labels";
import { WatchButton } from "./watching";

export function CampaignSelect() {
  const [value, set] = useFilter("campaign");
  const campaigns = useApi<{ items: Campaign[] }>("/campaigns?limit=100").data?.items ?? [];
  return (
    <Select
      label="Campaign"
      value={value}
      onChange={set}
      options={[["", "All campaigns"], ...campaigns.map((c): [string, string] => [c.id, c.name])]}
    />
  );
}

export function Leads() {
  const [campaignId] = useFilter("campaign");
  const [status, setStatus] = useFilter("status");
  const [search, setSearch] = useFilter("search");
  const [industry, setIndustry] = useFilter("industry");
  const list = useList<Lead>("/leads", { campaignId, status, search, industry });
  return (
    <Page title="Leads" intro="Every company that was found, and why it did or did not become an opportunity.">
      <div className="filters" role="search">
        <TextFilter label="Company or domain" value={search} onChange={setSearch} />
        <TextFilter label="Industry" value={industry} onChange={setIndustry} />
        <Select
          label="State"
          value={status}
          onChange={setStatus}
          options={[["", "All states"], ...["QUALIFIED", "NEEDS_RESEARCH", "DISQUALIFIED", "NEW"].map((s): [string, string] => [s, words(s)])]}
        />
        <CampaignSelect />
      </div>
      <section className="sheet" aria-label="Results">
        <LoadedList from={list} noun="leads" empty={<p>No leads match. Change the filters or run a campaign.</p>}>
          {(items) => <LeadTable items={items} />}
        </LoadedList>
      </section>
    </Page>
  );
}

/** Waits until the person stops typing before it searches. */
function TextFilter(props: { label: string; value: string; onChange: (value: string) => void }) {
  const [text, setText] = useState(props.value);
  const { value, onChange } = props;
  // The address can also change from outside, for example with the back button. Then the box follows it.
  const [known, setKnown] = useState({ value, sent: value });
  if (known.value !== value) {
    setKnown({ ...known, value });
    if (value !== known.sent) setText(value);
  }
  useEffect(() => {
    if (text.trim() === value) return;
    const timer = setTimeout(() => {
      setKnown({ value, sent: text.trim() });
      onChange(text.trim());
    }, 300);
    return () => clearTimeout(timer);
  }, [text, value, onChange]);
  return (
    <Field label={props.label}>
      {(ids) => <input {...ids} type="search" maxLength={100} value={text} onChange={(e) => setText(e.target.value)} />}
    </Field>
  );
}

export function CompanyDetail() {
  const { id = "" } = useParams();
  const company = useApi<Company>(`/companies/${id}`);
  return (
    <Loaded from={company}>
      {(c) => (
        <Page title={c.name} intro={c.domain} back={["leads", "/leads"]} actions={<WatchButton companyId={c.id} />}>
          <dl className="facts">
            <dt>Industry</dt>
            <dd>{c.industry ?? "Not known"}</dd>
            <dt>Place</dt>
            <dd>{c.geography ?? "Not known"}</dd>
            <dt>Identity</dt>
            <dd>
              <Identity status={c.identityStatus} />
            </dd>
            <dt>Contact</dt>
            <dd>
              <ContactRule company={c} />
            </dd>
          </dl>
          <Section title="Events">
            {c.signals.length ? (
              <Table
                label="Events"
                items={c.signals}
                id={(s) => s.id}
                columns={[
                  ["Event", (s) => s.title, "main"],
                  ["Kind", (s) => words(s.type)],
                  ["Date", (s) => asDay(s.eventDate)],
                  ["Check", (s) => <Status code={s.verificationStatus} />],
                ]}
              />
            ) : (
              <p>No dated event was found for this company.</p>
            )}
          </Section>
          <Section title="Facts and their sources">
            <Claims claims={c.claims} />
          </Section>
        </Page>
      )}
    </Loaded>
  );
}

function ContactRule({ company: c }: { company: Company }) {
  const canEdit = useCanEdit();
  const change = useChange((reason: string) =>
    send(`/companies/${c.id}/no-contact`, { method: "PUT", json: { active: c.mayContact, reason } }),
  );
  return (
    <>
      <p>{c.mayContact ? "Allowed" : "Must not be contacted. No message can be drafted or exported."}</p>
      {canEdit && (
        <ReasonButton
          action={c.mayContact ? "Do not contact" : "Allow contact again"}
          title={c.mayContact ? "Stop all messages to this company?" : "Allow messages to this company again?"}
          explain={c.mayContact ? "No draft for it can be written, approved or exported." : "Use this only if the company agreed."}
          onConfirm={change.mutateAsync}
        />
      )}
    </>
  );
}

export function Claims({ claims }: { claims: Claim[] }) {
  if (!claims.length) return <p>Nothing has been recorded.</p>;
  return (
    <ul className="claims">
      {claims.map((claim) => (
        <li key={claim.id}>
          <p>
            {claim.text} <Status code={claim.verificationStatus} />
          </p>
          {claim.sources.length ? (
            <ul className="sources">
              {claim.sources.map((source) => (
                <li key={`${source.id}${source.relation}`}>
                  {source.relation === "CONTRADICTS" && <Status code="CONTRADICTED">This source disagrees</Status>}{" "}
                  <SourceLink url={source.url} title={source.title} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="small">No source is available.</p>
          )}
        </li>
      ))}
    </ul>
  );
}

export function Opportunities() {
  const [campaignId] = useFilter("campaign");
  const [tier, setTier] = useFilter("tier");
  const [status, setStatus] = useFilter("status");
  const [sort, setSort] = useFilter("sort", "score");
  const list = useList<Opportunity>("/opportunities", { campaignId, tier, status, sort });
  const choose = (all: string, codes: string[]) => [["", all], ...codes.map((c) => [c, words(c)])] as [string, string][];
  return (
    <Page title="Opportunities" intro="A company, a confirmed event and a service that fits it.">
      <div className="filters">
        <Select label="Tier" value={tier} onChange={setTier} options={choose("All tiers", ["HOT", "WARM", "COLD", "NEEDS_RESEARCH", "NOT_QUALIFIED"])} />
        <Select label="Review" value={status} onChange={setStatus} options={choose("All reviews", REVIEWS)} />
        <CampaignSelect />
        <Select
          label="Order"
          value={sort}
          onChange={setSort}
          options={[
            ["score", "Highest score first"],
            ["newest", "Newest first"],
          ]}
        />
      </div>
      <section className="sheet" aria-label="Results">
        <LoadedList from={list} noun="opportunities" empty={<p>No opportunities match. Change the filters or run a campaign.</p>}>
          {(items) => <OpportunityTable items={items} />}
        </LoadedList>
      </section>
    </Page>
  );
}

export const REVIEWS = ["NEW", "REVIEWED", "QUALIFIED", "WATCHING", "DISQUALIFIED", "ARCHIVED"];
