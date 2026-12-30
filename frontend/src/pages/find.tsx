import { useId, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { call, newKey } from "../api/client";
import { useApi, useCanEdit, useChange, useMe } from "../api/hooks";
import type { AgentMode, FoundCompany, LeadSearch, LeadSearches, NewSearch, ProfileRow, RunAccepted, ServiceVersions } from "../api/types";
import { Field, Loaded, Page, Problem, Section, Select, SourceLink, Status, Table } from "../components/ui";
import { asDay, asMoment, FINISHED, words } from "../labels";

const inPlace = (s: { businessDomain: string; place: string | null }) => `${s.businessDomain}${s.place ? ` in ${s.place}` : ""}`;

export function Find() {
  const canEdit = useCanEdit();
  const me = useMe().data;
  const sample = me?.mode === "FIXTURE";
  const older = useApi<LeadSearches>("/lead-searches");
  return (
    <Page title="Find companies" intro="Name a business domain. OnduAI searches the internet for you and lists the companies it finds.">
      {sample && <p>This installation uses sample data, so a search looks through made-up companies and not the real internet.</p>}
      {me?.liveProblem && (
        <p>
          <Status code="BLOCKED">No search can start yet</Status> {me.liveProblem}. <Link to="/settings">Open Settings</Link>
        </p>
      )}
      {canEdit ? <SearchForm /> : <p>Your role can read searches but not start them.</p>}
      <Section title="Earlier searches">
        <Loaded from={older}>
          {(list) =>
            list.items.length ? (
              <Table
                label="Earlier searches"
                items={list.items}
                id={(s) => s.id}
                columns={[
                  ["Search", (s) => <Link to={`/find/${s.id}`}>{inPlace(s)}</Link>, "main"],
                  ["State", (s) => <Status code={s.status} />],
                  ["Companies", (s) => s.companies],
                  ["Started", (s) => asMoment(s.createdAt)],
                ]}
              />
            ) : (
              <p>No searches yet.</p>
            )
          }
        </Loaded>
      </Section>
    </Page>
  );
}

function SearchForm() {
  const navigate = useNavigate();
  const known = useApi<{ items: ProfileRow[] }>("/customer-profiles?limit=100");
  const [businessDomain, setDomain] = useState("");
  const [place, setPlace] = useState("");
  const [need, setNeed] = useState("");
  const industries = useId();
  const places = useId();
  // The same question keeps its key, so a second press does not pay for a second search.
  const sent = useRef({ body: "", key: "" });
  const start = useChange(
    () => {
      const json: NewSearch = { businessDomain: businessDomain.trim(), place: place.trim() || null, need: need.trim() || null, limit: 10 };
      const body = JSON.stringify(json);
      if (sent.current.body !== body) sent.current = { body, key: newKey() };
      return call<RunAccepted>("/lead-searches", { method: "POST", json, key: sent.current.key });
    },
    (run) => void navigate(`/find/${run.executionId}`),
  );
  const all = known.data?.items.filter((p) => p.status === "APPROVED").map((p) => p.profile) ?? [];
  const options = (values: string[]) => [...new Set(values)].map((v) => <option key={v} value={v} />);
  return (
    <form
      className="sheet form"
      onSubmit={(event) => {
        event.preventDefault();
        start.mutate();
      }}
    >
      <Field label="Business domain" hint="For example: Banking, Retail technology or Logistics.">
        {(ids) => (
          <input {...ids} required minLength={2} maxLength={120} list={industries} value={businessDomain} onChange={(e) => setDomain(e.target.value)} />
        )}
      </Field>
      <datalist id={industries}>{options(all.flatMap((p) => p.industries))}</datalist>
      <Field label="Place (optional)" hint="A country, region or city.">
        {(ids) => <input {...ids} maxLength={120} list={places} value={place} onChange={(e) => setPlace(e.target.value)} />}
      </Field>
      <datalist id={places}>{options(all.flatMap((p) => p.geographies))}</datalist>
      <Field label="What they may need (optional)" hint="For example: moving old applications to the cloud.">
        {(ids) => <input {...ids} maxLength={200} value={need} onChange={(e) => setNeed(e.target.value)} />}
      </Field>
      <button type="submit" className="primary" disabled={start.isPending}>
        {start.isPending ? "Starting…" : "Search the internet"}
      </button>
      {start.isError && <Problem error={start.error} />}
    </form>
  );
}

export function FindResult() {
  const { id = "" } = useParams();
  return <Result key={id} id={id} />;
}

function Result({ id }: { id: string }) {
  const [over, setOver] = useState(false);
  const search = useApi<LeadSearch>(`/lead-searches/${id}`, { refetchInterval: over ? false : 1000 });
  const done = search.data !== undefined && FINISHED.has(search.data.status);
  if (done !== over) setOver(done);
  return (
    <Loaded from={search}>
      {(s) => (
        <Page
          title={inPlace(s)}
          intro={s.need ? `Companies that may need: ${s.need}` : "Companies found on the internet"}
          back={["the search", "/find"]}
          actions={
            <Link className="button" to={`/executions/${s.id}`}>
              Steps and cost
            </Link>
          }
        >
          <p className="run-state" role="status">
            <Status code={s.status}>{done ? words(s.status) : "Searching the internet"}</Status>
            {done && <span>{s.companies.length} {s.companies.length === 1 ? "company" : "companies"} found</span>}
          </p>
          {s.problem && <p role="alert">{s.problem}</p>}
          {done && (s.companies.length ? <Companies search={s} /> : (
            <Section title="Companies">
              <p>No company was found on its own web site. Try a wider business domain or another place.</p>
            </Section>
          ))}
          {s.others.length > 0 && (
            <Section title="Other pages" note="News, tenders and lists that could not be tied to one company site.">
              <ul className="claims">
                {s.others.map((p) => (
                  <li key={p.evidenceId}>
                    <PageLine page={p} />
                  </li>
                ))}
              </ul>
            </Section>
          )}
          {s.searches.length > 0 && (
            <Section title="What was searched">
              <Table
                label="Searches"
                items={s.searches}
                id={(x) => x.why}
                columns={[
                  ["Looking for", (x) => x.why, "main"],
                  ["Words", (x) => x.text],
                  ["Results", (x) => x.error ?? x.results],
                ]}
              />
            </Section>
          )}
        </Page>
      )}
    </Loaded>
  );
}

function PageLine({ page }: { page: LeadSearch["others"][number] }) {
  return (
    <>
      <SourceLink url={page.url} title={page.title} />
      <p>{page.text}</p>
      <p className="small">
        {words(page.kind)}. {page.publishedAt ? `Published ${asDay(page.publishedAt)}.` : "No publication date."}
      </p>
    </>
  );
}

function Companies({ search }: { search: LeadSearch }) {
  const canEdit = useCanEdit();
  const [chosen, setChosen] = useState<string[]>([]);
  return (
    <>
      <Section title="Companies" note={canEdit ? "Choose the ones that look right. The agents then check only these." : undefined}>
        <ul className="claims">
          {search.companies.map((c) => (
            <li key={c.domain}>
              <CompanyLine
                company={c}
                {...(canEdit && {
                  chosen: chosen.includes(c.domain),
                  choose: (on: boolean) => setChosen(on ? [...chosen, c.domain] : chosen.filter((d) => d !== c.domain)),
                })}
              />
            </li>
          ))}
        </ul>
      </Section>
      {canEdit && <Check search={search} chosen={chosen} />}
    </>
  );
}

function CompanyLine({ company: c, chosen, choose }: { company: FoundCompany; chosen?: boolean; choose?: (on: boolean) => void }) {
  const about = [c.industry, c.place].filter(Boolean).join(", ");
  return (
    <>
      <h3>
        {choose ? (
          <label className="check">
            <input type="checkbox" checked={chosen ?? false} disabled={!c.mayContact} onChange={(e) => choose(e.target.checked)} />
            {c.name}
          </label>
        ) : (
          c.name
        )}
      </h3>
      {about && <p className="small">{about}</p>}
      {!c.mayContact && (
        <p>
          <Status code="BLOCKED">This company must not be contacted</Status>
        </p>
      )}
      <PageLine page={c} />
      {c.pages.length > 0 && (
        <details>
          <summary>
            {c.pages.length} more {c.pages.length === 1 ? "page" : "pages"} about {c.name}
          </summary>
          <ul className="claims">
            {c.pages.map((p) => (
              <li key={p.evidenceId}>
                <PageLine page={p} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {c.companyId && <Link to={`/companies/${c.companyId}`}>Already checked: see what we know</Link>}
    </>
  );
}

function Check({ search, chosen }: { search: LeadSearch; chosen: string[] }) {
  const navigate = useNavigate();
  const me = useMe().data;
  const profiles = useApi<{ items: ProfileRow[] }>("/customer-profiles?limit=100");
  const services = useApi<ServiceVersions>("/capability-versions");
  const [profile, setProfile] = useState("");
  const [service, setService] = useState("");
  const [agentMode, setAgentMode] = useState<AgentMode>("NATIVE");
  const sent = useRef({ body: "", key: "" });
  const who = profiles.data?.items.filter((p) => p.status === "APPROVED") ?? [];
  const what = services.data?.items.filter((s) => s.status === "APPROVED") ?? [];
  const wanted = search.businessDomain.toLowerCase();
  const fitting = who.find((p) => p.profile.industries.some((x) => x.toLowerCase().includes(wanted) || wanted.includes(x.toLowerCase())));
  const icpId = profile || (fitting ?? who[0])?.id;
  const capabilityVersionId = service || what[0]?.id;
  const check = useChange(
    () => {
      const json = { domains: chosen, icpId, capabilityVersionId, agentMode };
      const body = JSON.stringify(json);
      if (sent.current.body !== body) sent.current = { body, key: newKey() };
      return call<RunAccepted>(`/lead-searches/${search.id}/check`, { method: "POST", json, key: sent.current.key });
    },
    (run) => void navigate(`/executions/${run.executionId}`),
  );
  const most = me?.runLimits.maxCompanies ?? 0;
  if (!profiles.data || !services.data) return null;
  return (
    <Section title="Check the chosen companies" note="The agents read public pages, look for events, check the facts, match a service and give a score.">
      {icpId && capabilityVersionId ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            check.mutate();
          }}
        >
          <div className="filters">
            <Select label="Customer profile" value={icpId} onChange={setProfile} options={who.map((p) => [p.id, `${p.name}, version ${p.version}`])} />
            <Select
              label="Services we offer"
              value={capabilityVersionId}
              onChange={setService}
              options={what.map((s) => [s.id, `Version ${s.version}, ${s.services.length} services`])}
            />
            {me?.agentModes.includes("BMAD") && (
              <Select
                label="Agents"
                value={agentMode}
                onChange={(x) => setAgentMode(x as AgentMode)}
                options={(["NATIVE", "BMAD"] as const).map((m) => [m, words(m)])}
              />
            )}
          </div>
          <button type="submit" className="primary" disabled={!chosen.length || chosen.length > most || check.isPending}>
            {chosen.length === 1 ? "Check 1 company" : `Check ${chosen.length} companies`}
          </button>
          {chosen.length > most && <p className="note">Choose at most {most} companies.</p>}
        </form>
      ) : (
        <p>
          The agents need an approved customer profile and service list first. <Link to="/profiles">Go to customers and services</Link>
        </p>
      )}
      {check.isError && <Problem error={check.error} />}
    </Section>
  );
}
