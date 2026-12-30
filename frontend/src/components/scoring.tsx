import { useRef, useState } from "react";

import { call, newKey } from "../api/client";
import { useApi, useCanEdit, useChange, useMe } from "../api/hooks";
import type { NewScoring, OpportunityDetail, RunAccepted, Scoring, ScoringVersions } from "../api/types";
import { asMoment, words } from "../labels";
import { Field, Loaded, Problem, ReasonButton, Section, Select, Status } from "./ui";

type Weights = NewScoring["weights"];

/** The versions of the weights. An admin can draft other weights and approve them. */
export function ScoringSection() {
  const scoring = useApi<ScoringVersions>("/scoring-configs");
  const admin = useMe().data?.role === "ADMIN";
  const approve = useChange(({ id, ...json }: { id: string; version: number; reason: string }) =>
    call(`/scoring-configs/${id}/approve`, { method: "POST", json }),
  );
  return (
    <Section title="Scoring" note="How much each factor counts. The app calculates the score; no model does.">
      <Loaded from={scoring}>
        {(s) => {
          const base = s.items.find((x) => x.status === "APPROVED");
          return (
            <>
              {s.items.map((v) => (
                <div key={v.id}>
                  <div className="section-head">
                    <h3>
                      Version {v.version} <Status code={v.status} />
                    </h3>
                    {admin && v.status === "DRAFT" && (
                      <ReasonButton
                        action="Approve"
                        title={`Approve scoring version ${v.version}?`}
                        explain="New searches and campaigns then use these weights, and old opportunities can be scored again. Earlier scores stay."
                        kind="primary"
                        onConfirm={(reason) => approve.mutateAsync({ id: v.id, version: v.version, reason })}
                      />
                    )}
                  </div>
                  <dl className="facts">
                    {Object.entries(v.weights).map(([factor, weight]) => (
                      <div key={factor}>
                        <dt>{words(factor)}</dt>
                        <dd>{weight}%</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}
              {admin && base && <WeightsForm key={base.id} base={base} />}
            </>
          );
        }}
      </Loaded>
    </Section>
  );
}

function WeightsForm({ base }: { base: Scoring }) {
  const [weights, setWeights] = useState<Record<string, number>>(base.weights);
  const key = useRef(newKey());
  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  const save = useChange(
    () => call<Scoring>("/scoring-configs", { method: "POST", key: key.current, json: { weights: weights as Weights } satisfies NewScoring }),
    () => {
      key.current = newKey();
    },
  );
  return (
    <details>
      <summary>Draft other weights</summary>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <div className="filters">
          {Object.entries(weights).map(([factor, weight]) => (
            <Field key={factor} label={`${words(factor)}, %`}>
              {(ids) => (
                <input
                  {...ids}
                  type="number"
                  required
                  min={0}
                  max={100}
                  step={1}
                  value={weight}
                  onChange={(e) => {
                    key.current = newKey();
                    setWeights({ ...weights, [factor]: Math.trunc(Number(e.target.value)) });
                  }}
                />
              )}
            </Field>
          ))}
        </div>
        <p role="status">{total === 100 ? "Total: 100%." : `Total: ${total}%. It must be 100%.`}</p>
        <button type="submit" disabled={total !== 100 || save.isPending}>
          Save as a draft
        </button>
        {save.isError && <Problem error={save.error} />}
      </form>
    </details>
  );
}

/** Earlier scores, and scoring the same facts again with other weights. */
export function ScoreAgain({ o }: { o: OpportunityDetail }) {
  const scoring = useApi<ScoringVersions>("/scoring-configs");
  const canEdit = useCanEdit();
  const [picked, setPicked] = useState("");
  const versions = (scoring.data?.items ?? []).filter((v) => v.status === "APPROVED");
  const config = picked || versions[0]?.id || "";
  const again = useChange(() =>
    call<RunAccepted>(`/opportunities/${o.id}/rescore`, { method: "POST", key: newKey(), json: { scoringConfigId: config } }),
  );
  return (
    <Section title="Score again" note="The facts stay the same. Only the weights, the age of the event and withdrawn sources are looked at again.">
      <ul className="history">
        {o.scores.map((s) => (
          <li key={s.id}>
            <strong>{s.value.toFixed(1)}</strong> <Status code={s.tier} />
            <span className="small line">
              Scoring version {s.scoringVersion}, {asMoment(s.createdAt)}
              {s.id === o.score.id && ". In use now"}
            </span>
          </li>
        ))}
      </ul>
      {canEdit && versions.length > 0 && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            again.mutate();
          }}
        >
          <Select label="Scoring version" value={config} onChange={setPicked} options={versions.map((v) => [v.id, `Version ${v.version}`])} />
          <button type="submit" disabled={again.isPending}>
            Score again
          </button>
        </form>
      )}
      <p role="status">{again.isSuccess ? "Scored again." : ""}</p>
      {again.isError && <Problem error={again.error} />}
    </Section>
  );
}
