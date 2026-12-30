import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { call, newKey, send } from "../api/client";
import { useApi, useCanEdit, useChange, useList, useMe } from "../api/hooks";
import type { NewProfile, Profile, ProfileRow, Service, ServiceVersion, ServiceVersions } from "../api/types";
import { useAsk } from "../components/assist";
import { ScoringSection } from "../components/scoring";
import { Field, Loaded, LoadedList, Page, Problem, ReasonButton, Section, Status } from "../components/ui";
import { asNumber, words } from "../labels";

const EVENTS = ["FUNDING", "HIRING", "TECHNOLOGY", "EXPANSION", "PROCUREMENT", "TRANSFORMATION", "LEADERSHIP", "PUBLIC_RISK", "OTHER"] as const;

export function ProfileSummary({ profile: p }: { profile: Profile }) {
  const list = (values: string[]) => values.join(", ") || "Any";
  const low = p.minEmployees;
  const high = p.maxEmployees;
  const size =
    low != null && high != null
      ? `${asNumber(low)} to ${asNumber(high)} people`
      : low != null
        ? `At least ${asNumber(low)} people`
        : high != null
          ? `At most ${asNumber(high)} people`
          : "Any";
  return (
    <dl className="facts">
      <dt>Industries</dt>
      <dd>{list(p.industries)}</dd>
      <dt>Places</dt>
      <dd>{list(p.geographies)}</dd>
      <dt>Size</dt>
      <dd>{size}</dd>
      <dt>Events</dt>
      <dd>{list(p.buyingSignalTypes.map(words))}</dd>
      {p.exclusions.length > 0 && (
        <>
          <dt>Never</dt>
          <dd>{p.exclusions.join(", ")}</dd>
        </>
      )}
    </dl>
  );
}

export function Profiles() {
  const list = useList<ProfileRow>("/customer-profiles");
  const services = useApi<ServiceVersions>("/capability-versions");
  const canEdit = useCanEdit();
  const approve = useChange(({ id, ...json }: { id: string; version: number; reason: string }) =>
    call(`/customer-profiles/${id}/approve`, { method: "POST", json }),
  );
  return (
    <Page
      title="Customers and services"
      intro="Who we look for, what we offer and how we score. A campaign uses approved versions only."
      actions={
        canEdit && (
          <Link className="button primary" to="/profiles/new">
            New customer profile
          </Link>
        )
      }
    >
      <Section title="Customer profiles">
        <LoadedList from={list} noun="profiles" empty={<p>No customer profiles yet.</p>}>
          {(items) => (
            <ul className="claims">
              {items.map((p) => (
                <li key={p.id}>
                  <div className="section-head">
                    <h3>
                      {p.name}, version {p.version} <Status code={p.status} />
                    </h3>
                    {canEdit && p.status === "DRAFT" && (
                      <ReasonButton
                        action="Approve"
                        title={`Approve ${p.name}, version ${p.version}?`}
                        explain="Campaigns can then use it. An approved profile cannot be changed; save a new version instead."
                        kind="primary"
                        onConfirm={(reason) => approve.mutateAsync({ id: p.id, version: p.version, reason })}
                      />
                    )}
                  </div>
                  <ProfileSummary profile={p.profile} />
                </li>
              ))}
            </ul>
          )}
        </LoadedList>
      </Section>
      <Section title="Services we offer">
        <Loaded from={services}>{(s) => <Services versions={s.items} />}</Loaded>
      </Section>
      <ScoringSection />
    </Page>
  );
}

function Services({ versions }: { versions: ServiceVersion[] }) {
  const admin = useMe().data?.role === "ADMIN";
  const approve = useChange(({ id, ...json }: { id: string; version: number; reason: string }) =>
    call(`/capability-versions/${id}/approve`, { method: "POST", json }),
  );
  if (!versions.length) return <p>No services yet.</p>;
  return versions.map((v) => (
    <div key={v.id}>
      <div className="section-head">
        <h3>
          Version {v.version} <Status code={v.status} />
        </h3>
        {admin && v.status === "DRAFT" && (
          <ReasonButton
            action="Approve"
            title={`Approve service list ${v.version}?`}
            explain="Agents may then offer these services to customers."
            kind="primary"
            onConfirm={(reason) => approve.mutateAsync({ id: v.id, version: v.version, reason })}
          />
        )}
      </div>
      <ul className="plain-list">
        {v.services.map((s) => (
          <li key={s.id}>
            <strong>{s.name}.</strong> {s.description}
            <span className="small line">
              {[...s.industries, ...s.technologies, ...s.problems].join(", ")}
              {s.sources.length > 0 && ` · Source: ${s.sources.map((x) => x.title).join(", ")}`}
            </span>
            {admin && v.status === "DRAFT" && <ServiceEditor version={v.id} service={s} />}
          </li>
        ))}
      </ul>
    </div>
  ));
}

function ServiceEditor({ version, service: s }: { version: string; service: Service }) {
  const path = `/capability-versions/${version}/services/${s.id}`;
  const [name, setName] = useState(s.name);
  const [description, setDescription] = useState(s.description);
  const [lists, setLists] = useState({
    industries: s.industries.join(", "),
    technologies: s.technologies.join(", "),
    problems: s.problems.join(", "),
  });
  const save = useChange(() =>
    send(path, {
      method: "PATCH",
      json: {
        name: name.trim(),
        description: description.trim(),
        industries: split(lists.industries),
        technologies: split(lists.technologies),
        problems: split(lists.problems),
      },
    }),
  );
  const remove = useChange(() => send(path, { method: "DELETE" }));
  return (
    <details>
      <summary>
        Check or change<span className="hidden"> {s.name}</span>
      </summary>
      {s.sources.map((x) => (
        <blockquote key={x.excerpt}>{x.excerpt}</blockquote>
      ))}
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Service name">
          {(ids) => <input {...ids} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="What it does">
          {(ids) => <textarea {...ids} required rows={3} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        {(["industries", "technologies", "problems"] as const).map((key) => (
          <Field key={key} label={words(key.toUpperCase())} hint="Separate with commas.">
            {(ids) => <input {...ids} value={lists[key]} onChange={(e) => setLists({ ...lists, [key]: e.target.value })} />}
          </Field>
        ))}
        <div className="actions">
          <button type="submit" disabled={save.isPending}>
            Save changes
          </button>
          <button type="button" className="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
            Leave this service out
          </button>
        </div>
        <p role="status">{save.isSuccess ? "Saved." : ""}</p>
        {save.isError && <Problem error={save.error} />}
        {remove.isError && <Problem error={remove.error} />}
      </form>
    </details>
  );
}

function AskForProfile() {
  const services = useApi<ServiceVersions>("/capability-versions");
  const newest = services.data?.items.find((v) => v.status === "APPROVED");
  const [name, setName] = useState("");
  const [objective, setObjective] = useState("");
  const [places, setPlaces] = useState("");
  const ask = useAsk("/customer-profiles/draft");
  return (
    <Section title="Let an agent draft it" note="It uses your goal and the newest approved services. You check the draft before a campaign can use it.">
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          ask.mutate({ name: name.trim(), objective: objective.trim(), capabilityVersionId: newest?.id, geographies: split(places), exclusions: [] });
        }}
      >
        <Field label="Name of the draft">
          {(ids) => <input {...ids} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="Goal" hint="For example: banks with more than 1,000 employees that rebuild old applications.">
          {(ids) => <textarea {...ids} required minLength={10} maxLength={2000} rows={3} value={objective} onChange={(e) => setObjective(e.target.value)} />}
        </Field>
        <Field label="Countries (optional)">
          {(ids) => <input {...ids} value={places} onChange={(e) => setPlaces(e.target.value)} />}
        </Field>
        <button type="submit" className="primary" disabled={!newest || ask.isPending}>
          Draft a profile
        </button>
        {ask.isError && <Problem error={ask.error} />}
      </form>
    </Section>
  );
}

const split = (text: string) => [...new Set(text.split(/[,\n]/).map((x) => x.trim()).filter(Boolean))];
const LISTS = [
  ["industries", "Industries", "For example: Banking, Retail"],
  ["geographies", "Places", "For example: India, Sweden"],
  ["technologies", "Technologies they use", ""],
  ["businessChallenges", "Problems they may have", ""],
  ["exclusions", "Industries to leave out", ""],
] as const;

export function ProfileNew() {
  const canEdit = useCanEdit();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [texts, setTexts] = useState<Record<(typeof LISTS)[number][0], string>>({
    industries: "",
    geographies: "",
    technologies: "",
    businessChallenges: "",
    exclusions: "",
  });
  const [low, setLow] = useState("");
  const [high, setHigh] = useState("");
  const [events, setEvents] = useState<(typeof EVENTS)[number][]>([]);
  const sent = useRef({ body: "", key: "" });
  const save = useChange(
    () => {
      const body: NewProfile = {
        name: name.trim(),
        profile: {
          industries: split(texts.industries),
          geographies: split(texts.geographies),
          technologies: split(texts.technologies),
          businessChallenges: split(texts.businessChallenges),
          exclusions: split(texts.exclusions),
          minEmployees: low ? Number(low) : null,
          maxEmployees: high ? Number(high) : null,
          buyingSignalTypes: events,
        },
      };
      const text = JSON.stringify(body);
      if (sent.current.body !== text) sent.current = { body: text, key: newKey() };
      return call<ProfileRow>("/customer-profiles", { method: "POST", json: body, key: sent.current.key });
    },
    () => void navigate("/profiles"),
  );
  if (!canEdit) {
    return (
      <Page title="New customer profile" back={["customers and services", "/profiles"]}>
        <p>Your role can read profiles but not create them.</p>
      </Page>
    );
  }
  return (
    <Page
      title="New customer profile"
      intro="Separate several values with commas. Leave a box empty for no limit. Using an existing name saves a new version."
      back={["customers and services", "/profiles"]}
    >
      <AskForProfile />
      <h2>Or fill it in yourself</h2>
      <form
        className="sheet form"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name">
          {(ids) => <input {...ids} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        {LISTS.map(([key, label, hint]) => (
          <Field key={key} label={label} {...(hint && { hint })}>
            {(ids) => <input {...ids} value={texts[key]} onChange={(e) => setTexts({ ...texts, [key]: e.target.value })} />}
          </Field>
        ))}
        <Field label="Fewest people">
          {(ids) => <input {...ids} type="number" min={0} value={low} onChange={(e) => setLow(e.target.value)} />}
        </Field>
        <Field label="Most people">
          {(ids) => <input {...ids} type="number" min={0} value={high} onChange={(e) => setHigh(e.target.value)} />}
        </Field>
        <fieldset>
          <legend>Events to look for</legend>
          {EVENTS.map((code) => (
            <label key={code} className="check">
              <input
                type="checkbox"
                checked={events.includes(code)}
                onChange={(e) => setEvents(e.target.checked ? [...events, code] : events.filter((x) => x !== code))}
              />
              {words(code)}
            </label>
          ))}
        </fieldset>
        {save.isError && <Problem error={save.error} />}
        <button type="submit" className="primary" disabled={save.isPending}>
          Save draft
        </button>
      </form>
    </Page>
  );
}
