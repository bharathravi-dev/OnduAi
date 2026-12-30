import { useState } from "react";

import { call } from "../api/client";
import { useApi, useChange } from "../api/hooks";
import type { Deleted, Retention } from "../api/types";
import { Field, Loaded, Problem, ReasonButton, Section, Status } from "../components/ui";
import { asMoment, asNumber } from "../labels";

const PARTS: [keyof Deleted, string][] = [
  ["companies", "Companies"],
  ["opportunities", "Opportunities"],
  ["drafts", "Drafts"],
  ["runs", "Details of runs"],
  ["sources", "Sources"],
  ["documents", "Withdrawn documents"],
  ["notices", "Notices"],
];

export function RetentionSection() {
  const retention = useApi<Retention>("/retention");
  return (
    <Section
      title="Deleting old data"
      note="Off until you turn it on. Then, once a day, OnduAI deletes what nobody has touched for the time you choose."
    >
      <Loaded from={retention}>{(r) => <RetentionForm key={r.chosenAt} r={r} />}</Loaded>
    </Section>
  );
}

function RetentionForm({ r }: { r: Retention }) {
  const [days, setDays] = useState(String(r.days));
  const valid = /^\d+$/.test(days) && Number(days) >= 30 && Number(days) <= 3650;
  const preview = useApi<Deleted>(`/retention/preview?days=${valid ? Number(days) : r.days}`);
  const save = useChange((body: { enabled: boolean; days: number; reason: string }) => call<Retention>("/retention", { method: "PUT", json: body }));
  return (
    <>
      <p>
        <Status code={r.enabled ? "ON" : "OFF"} />{" "}
        {r.enabled && `Data is deleted after ${asNumber(r.days)} days without a change.`}{" "}
        {r.lastRun ? `Last deletion: ${asMoment(r.lastRun.at)}.` : "Nothing has been deleted yet."}
      </p>
      <ul className="plain-list">
        <li>Always kept: watched companies, conversations that are open or won, “do not contact” entries, your services, profiles, approved documents and the audit list.</li>
        <li>Deleted data cannot be brought back. The first deletion is one day after you turn it on or change the time.</li>
      </ul>
      <Field label="Days without a change" hint="From 30 to 3,650 days">
        {(ids) => <input {...ids} type="number" min={30} max={3650} value={days} onChange={(e) => setDays(e.target.value)} />}
      </Field>
      {valid ? (
        <>
          <h3>What would be deleted now, after {asNumber(Number(days))} days</h3>
          <Loaded from={preview}>
            {(p) => (
              <dl className="facts">
                {PARTS.map(([part, title]) => (
                  <div key={part}>
                    <dt>{title}</dt>
                    <dd>{asNumber(p[part])}</dd>
                  </div>
                ))}
              </dl>
            )}
          </Loaded>
          <div className="actions">
            {(!r.enabled || Number(days) !== r.days) && (
              <ReasonButton
                action={r.enabled ? "Change the time" : "Turn on"}
                title={`Delete data after ${asNumber(Number(days))} days?`}
                explain="The first deletion is one day from now. After that, once a day. Deleted data cannot be brought back."
                kind="danger"
                onConfirm={(reason) => save.mutateAsync({ enabled: true, days: Number(days), reason })}
              />
            )}
            {r.enabled && (
              <ReasonButton
                action="Turn off"
                title="Stop deleting old data?"
                explain="Nothing more is deleted. What is already deleted does not come back."
                onConfirm={(reason) => save.mutateAsync({ enabled: false, days: r.days, reason })}
              />
            )}
          </div>
        </>
      ) : (
        <p role="status">Choose from 30 to 3,650 days.</p>
      )}
      {preview.isError && <Problem error={preview.error} />}
    </>
  );
}
