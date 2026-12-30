import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { call, newKey } from "../api/client";
import { useApi, useCanEdit, useChange, useList, useMe } from "../api/hooks";
import type {
  AgentMode,
  Campaign,
  CompareAccepted,
  CompareRequest,
  Lead,
  Me,
  NewCampaign,
  Opportunity,
  ProfileRow,
  RunAccepted,
  RunRequest,
  RunRow,
  ScoringVersions,
  ServiceVersions,
} from "../api/types";
import { type Extra, Extras, useAsk } from "../components/assist";
import { LeadTable, OpportunityTable, RunTable } from "../components/tables";
import { Field, Loaded, LoadedList, Page, Problem, Section, Status, Table } from "../components/ui";
import { asDay, asMoney, asNumber, words } from "../labels";
import { ProfileSummary } from "./profiles";

const startRun = (campaignId: string, mode: Me["mode"], agentMode: AgentMode, key: string, extras: Extra[]) =>
  call<RunAccepted>(`/campaigns/${campaignId}/execute`, {
    method: "POST",
    key: [key, agentMode, ...[...extras].sort()].join("-"),
    json: { mode, agentMode, maxCompanies: null, enabledOptionalAgents: extras } satisfies RunRequest,
  });

export function Campaigns() {
  const list = useList<Campaign>("/campaigns");
  const canEdit = useCanEdit();
  const create = canEdit && (
    <Link className="button primary" to="/campaigns/new">
      New campaign
    </Link>
  );
  return (
    <Page title="Campaigns" intro="A campaign says who we look for and what we offer." actions={create}>
      <section className="sheet">
        <LoadedList from={list} noun="campaigns" empty={<p>No campaigns yet.</p>}>
          {(items) => (
            <Table
              label="Campaigns"
              items={items}
              id={(c) => c.id}
              columns={[
                ["Name", (c) => <Link to={`/campaigns/${c.id}`}>{c.name}</Link>, "main"],
                ["Objective", (c) => c.objective],
                ["State", (c) => <Status code={c.status} />],
                ["Created", (c) => asDay(c.createdAt)],
              ]}
            />
          )}
        </LoadedList>
      </section>
    </Page>
  );
}

export function CampaignDetail() {
  const { id = "" } = useParams();
  const campaign = useApi<Campaign>(`/campaigns/${id}`);
  const me = useMe().data;
  const canEdit = useCanEdit();
  const navigate = useNavigate();
  const key = useRef(newKey());
  const [extras, setExtras] = useState<Extra[]>([]);
  const learn = useAsk(`/campaigns/${id}/learn`);
  const runs = useList<RunRow>("/executions", { campaignId: id }, 10_000);
  const leads = useList<Lead>("/leads", { campaignId: id }, 10_000);
  const opportunities = useList<Opportunity>("/opportunities", { campaignId: id, sort: "score" }, 10_000);
  const run = useChange(
    (agentMode: AgentMode) => startRun(id, me?.mode ?? "FIXTURE", agentMode, key.current, extras),
    (accepted) => void navigate(`/executions/${accepted.executionId}`),
  );
  const compare = useChange(
    () =>
      call<CompareAccepted>(`/campaigns/${id}/compare`, {
        method: "POST",
        key: `${key.current}-compare`,
        json: { mode: me?.mode ?? "FIXTURE", maxCompanies: null } satisfies CompareRequest,
      }),
    (accepted) => void navigate(`/comparisons/${accepted.comparisonId}`),
  );
  const busy = run.isPending || compare.isPending || !me;
  const bmad = me?.agentModes.includes("BMAD");
  return (
    <Loaded from={campaign}>
      {(c) => (
        <Page
          title={c.name}
          intro={c.objective}
          back={["campaigns", "/campaigns"]}
          actions={
            canEdit &&
            c.status === "ACTIVE" && (
              <>
                <button type="button" className="primary" disabled={busy} onClick={() => run.mutate("NATIVE")}>
                  {run.isPending || compare.isPending ? "Starting…" : bmad ? "Run without BMAD" : "Start a run"}
                </button>
                {bmad && (
                  <>
                    <button type="button" disabled={busy} onClick={() => run.mutate("BMAD")}>
                      Run with BMAD
                    </button>
                    <button type="button" disabled={busy} onClick={() => compare.mutate()}>
                      Compare both
                    </button>
                  </>
                )}
              </>
            )
          }
        >
          {run.isError && <Problem error={run.error} />}
          {compare.isError && <Problem error={compare.error} />}
          <p>
            <Status code={c.status} /> Looks at up to {c.limits.maxCompanies} companies in each run.
            {!canEdit && " Your role can read this campaign but not run it."}
          </p>
          {canEdit && c.status === "ACTIVE" && <Extras value={extras} onChange={setExtras} />}
          <Section title="Runs">
            <LoadedList from={runs} noun="runs" empty={<p>This campaign has not run yet.</p>}>
              {(items) => <RunTable items={items} />}
            </LoadedList>
          </Section>
          <Section title="Opportunities">
            <LoadedList from={opportunities} noun="opportunities" empty={<p>No opportunities yet.</p>}>
              {(items) => <OpportunityTable items={items} />}
            </LoadedList>
          </Section>
          <Section title="Leads">
            <LoadedList from={leads} noun="leads" empty={<p>No companies found yet.</p>}>
              {(items) => <LeadTable items={items} />}
            </LoadedList>
          </Section>
          {canEdit && (
            <Section title="Learn from feedback" note="An agent looks for patterns in the feedback on this campaign. Its ideas change nothing by themselves.">
              <button type="button" disabled={learn.isPending} onClick={() => learn.mutate({})}>
                Look at the feedback
              </button>
              {learn.isError && <Problem error={learn.error} />}
            </Section>
          )}
        </Page>
      )}
    </Loaded>
  );
}

export function CampaignNew() {
  const me = useMe();
  const profiles = useApi<{ items: ProfileRow[] }>("/customer-profiles?limit=100");
  const services = useApi<ServiceVersions>("/capability-versions");
  const scoring = useApi<ScoringVersions>("/scoring-configs");
  const canEdit = useCanEdit();
  return (
    <Page title="New campaign" back={["campaigns", "/campaigns"]}>
      <Loaded from={me}>
        {(user) => (
          <Loaded from={profiles}>
            {(p) => (
              <Loaded from={services}>
                {(s) => (
                  <Loaded from={scoring}>
                    {(w) =>
                      canEdit ? (
                        <CampaignForm
                          me={user}
                          profiles={p.items.filter((x) => x.status === "APPROVED")}
                          services={s.items.filter((x) => x.status === "APPROVED")}
                          scoring={w.items.filter((x) => x.status === "APPROVED")}
                        />
                      ) : (
                        <p>Your role can read campaigns but not create them.</p>
                      )
                    }
                  </Loaded>
                )}
              </Loaded>
            )}
          </Loaded>
        )}
      </Loaded>
    </Page>
  );
}

function CampaignForm(props: {
  me: Me;
  profiles: ProfileRow[];
  services: ServiceVersions["items"];
  scoring: ScoringVersions["items"];
}) {
  const { me, profiles, services, scoring } = props;
  const limits = me.runLimits;
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [objective, setObjective] = useState("");
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [servicesId, setServicesId] = useState(services[0]?.id ?? "");
  const [scoringId, setScoringId] = useState(scoring[0]?.id ?? "");
  const [companies, setCompanies] = useState(String(Math.min(5, limits.maxCompanies)));
  const [agentMode, setAgentMode] = useState<AgentMode>("NATIVE");
  const [extras, setExtras] = useState<Extra[]>([]);
  // The same form keeps the same keys, so pressing the button again cannot create a second campaign or run.
  const sent = useRef({ body: "", campaign: "", run: "" });
  const save = useChange(async (andRun: boolean) => {
    const body: NewCampaign = {
      name: name.trim(),
      objective: objective.trim(),
      icpId: profileId,
      capabilityVersionId: servicesId,
      scoringConfigId: scoringId,
      limits: { maxCompanies: Number(companies) },
    };
    const text = JSON.stringify(body);
    if (sent.current.body !== text) {
      sent.current = { body: text, campaign: newKey(), run: newKey() };
    }
    const campaign = await call<Campaign>("/campaigns", { method: "POST", json: body, key: sent.current.campaign });
    if (!andRun) return `/campaigns/${campaign.id}`;
    return `/executions/${(await startRun(campaign.id, me.mode, agentMode, sent.current.run, extras)).executionId}`;
  }, (to) => void navigate(to));
  const profile = profiles.find((p) => p.id === profileId);
  const offered = services.find((s) => s.id === servicesId);
  if (!profile || !offered || !scoring.length) {
    return (
      <div className="empty">
        <p>A campaign needs an approved customer profile, service list and scoring settings.</p>
        <Link to="/profiles">Go to customers and services</Link>
      </div>
    );
  }
  return (
    <form
      className="sheet form"
      onSubmit={(event) => {
        event.preventDefault();
        const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
        save.mutate(button?.value !== "save");
      }}
    >
      <Field label="Name">
        {(ids) => <input {...ids} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Objective" hint="What you want to find, in one or two sentences.">
        {(ids) => (
          <textarea {...ids} required rows={3} maxLength={2000} value={objective} onChange={(e) => setObjective(e.target.value)} />
        )}
      </Field>
      <Field label="Customer profile">
        {(ids) => (
          <select {...ids} value={profileId} onChange={(e) => setProfileId(e.target.value)}>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}, version {p.version}
              </option>
            ))}
          </select>
        )}
      </Field>
      <ProfileSummary profile={profile.profile} />
      <Field label="Services we offer">
        {(ids) => (
          <select {...ids} value={servicesId} onChange={(e) => setServicesId(e.target.value)}>
            {services.map((s) => (
              <option key={s.id} value={s.id}>
                Version {s.version}, {s.services.length} services
              </option>
            ))}
          </select>
        )}
      </Field>
      <p className="note">{offered.services.map((s) => s.name).join(", ")}</p>
      <Field label="Scoring settings">
        {(ids) => (
          <select {...ids} value={scoringId} onChange={(e) => setScoringId(e.target.value)}>
            {scoring.map((s) => (
              <option key={s.id} value={s.id}>
                Version {s.version}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="Most companies in one run" hint={`From 1 to ${limits.maxCompanies}.`}>
        {(ids) => (
          <input
            {...ids}
            type="number"
            required
            min={1}
            max={limits.maxCompanies}
            value={companies}
            onChange={(e) => setCompanies(e.target.value)}
          />
        )}
      </Field>
      <Field
        label="Agents"
        hint={
          me.agentModes.includes("BMAD")
            ? "Both ways use the same data, checks and scoring. You can compare them on the campaign's page."
            : "An admin can turn on the BMAD agents in Settings."
        }
      >
        {(ids) => (
          <select {...ids} value={agentMode} onChange={(e) => setAgentMode(e.target.value as AgentMode)}>
            {me.agentModes.map((mode) => (
              <option key={mode} value={mode}>
                {words(mode)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Extras value={extras} onChange={setExtras} />
      <h2>One run is limited to</h2>
      <dl className="facts">
        <dt>Data</dt>
        <dd>{me.mode === "FIXTURE" ? "Sample data" : words(me.mode)}</dd>
        <dt>Cost</dt>
        <dd>{limits.maxCostUsd === 0 ? "Nothing is charged" : `At most ${asMoney(limits.maxCostUsd)}`}</dd>
        <dt>Tool calls</dt>
        <dd>{asNumber(limits.maxToolCalls)}</dd>
        <dt>Time</dt>
        <dd>{Math.round(limits.maxSeconds / 60)} minutes</dd>
      </dl>
      {save.isError && <Problem error={save.error} />}
      <div className="actions">
        <button type="submit" value="run" className="primary" disabled={save.isPending}>
          {save.isPending ? "Working…" : "Create and start run"}
        </button>
        <button type="submit" value="save" disabled={save.isPending}>
          Create only
        </button>
      </div>
    </form>
  );
}
