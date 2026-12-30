import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { call } from "../api/client";
import { useApi, useCanEdit, useChange } from "../api/hooks";
import { type Connection, type RunEvent, useRunStream } from "../api/stream";
import type { Run, Task } from "../api/types";
import { Loaded, Page, ReasonButton, Section, Status } from "../components/ui";
import { asClock, asDay, asMoney, asNumber, duration, FINISHED, words } from "../labels";

const STAGES = ["AG-005", "AG-006", "AG-011", "AG-008", "AG-007", "AG-010", "AG-009"];
const OPTIONAL = ["AG-007", "AG-010"];
const RESULT: Record<string, [string, string]> = {
  FIND: ["/find/", "See the companies"],
  DRAFT_SERVICES: ["/profiles#", "Check and approve the drafted services"],
  DRAFT_PROFILE: ["/profiles#", "Check and approve the drafted profile"],
  DRAFT_OUTREACH: ["/drafts/", "Read the draft"],
  WATCH: ["/companies/", "Open the company"],
  LEARN: ["/campaigns/", "Back to the campaign"],
  RESCORE: ["/opportunities/", "Open the opportunity"],
  REVIEW_DRAFT: ["/drafts/", "Read the draft"],
};
const CONNECTION: Record<Connection, string> = {
  connecting: "Connecting to live progress…",
  live: "Live",
  reconnecting: "Connection lost. Trying again…",
  ended: "The run has ended",
  failed: "Live progress is not available. Reload the page to try again.",
};

export function RunDetail() {
  const { id = "" } = useParams();
  // A different run is a different screen, so nothing of the previous run stays.
  return <RunScreen key={id} id={id} />;
}

function RunScreen({ id }: { id: string }) {
  const run = useApi<Run>(`/executions/${id}`);
  return <Loaded from={run}>{(r) => <RunView run={r} />}</Loaded>;
}

function RunView({ run }: { run: Run }) {
  const { events, connection } = useRunStream(run.id);
  const canEdit = useCanEdit();
  const over = FINISHED.has(run.status);
  useClock(!over);
  const cancel = useChange((reason: string) =>
    call<Run>(`/executions/${run.id}/cancel`, { method: "POST", json: { reason } }),
  );
  const last = events.at(-1);
  const campaign = run.kind === "CAMPAIGN";
  const found = events.filter((e) => e.type === "OPPORTUNITY_CREATED").length;
  return (
    <Page
      title={campaign ? "Campaign run" : words(run.kind)}
      back={run.campaignId ? ["campaign", `/campaigns/${run.campaignId}`] : ["campaigns", "/campaigns"]}
      actions={
        canEdit &&
        !over &&
        !run.cancelRequested && (
          <ReasonButton
            action="Cancel run"
            title="Cancel this run?"
            explain="No new step will start. Results that are already saved stay."
            kind="danger"
            onConfirm={cancel.mutateAsync}
          />
        )
      }
    >
      <div className="run-state">
        <Status code={run.status} />
        {run.cancelRequested && !over && <span>Cancelling</span>}
        <span>{duration(run.startedAt, run.finishedAt)}</span>
        {campaign && !run.detailsDeletedAt && (
          <span>
            {found} {found === 1 ? "opportunity" : "opportunities"} saved
          </span>
        )}
        <span role="status">{over ? CONNECTION.ended : CONNECTION[connection]}</span>
      </div>
      {last && !over && (
        <progress aria-label="Steps finished" value={last.completed} max={Math.max(last.total, 1)}>
          {last.completed} of {last.total}
        </progress>
      )}
      {run.result && <Result run={run} />}
      {run.detailsDeletedAt ? (
        <p>The steps and results of this run were deleted on {asDay(run.detailsDeletedAt)}, because they were old.</p>
      ) : (
        run.kind !== "RESCORE" && <Steps tasks={run.tasks} campaign={campaign} />
      )}
      <Section title="Limits and settings">
        <dl className="facts">
          <dt>Tool calls</dt>
          <dd>
            {asNumber(run.budget.toolCallsUsed)} of {asNumber(run.budget.maxToolCalls)}
          </dd>
          <dt>Tokens</dt>
          <dd>
            {asNumber(run.budget.tokensUsed)} of {asNumber(run.budget.maxTokens)}
          </dd>
          <dt>Cost</dt>
          <dd>
            {asMoney(run.budget.costUsedUsd)} of {asMoney(run.budget.maxCostUsd)}
          </dd>
          <dt>Agents</dt>
          <dd>
            {words(run.agentMode)}
            {run.agentPack && ` (${run.agentPack.name} ${run.agentPack.version})`}
            {run.comparisonId && (
              <>
                {", "}
                <Link to={`/comparisons/${run.comparisonId}`}>see the comparison</Link>
              </>
            )}
          </dd>
          {run.plugins.length > 0 && (
            <>
              <dt>Extra sources</dt>
              <dd>{run.plugins.map((p) => `${p.name} ${p.version}`).join(", ")}</dd>
            </>
          )}
          <dt>Model</dt>
          <dd>{run.modelId === "fixture" ? "Canned sample answers" : run.modelId}</dd>
        </dl>
      </Section>
      {events.length > 0 && (
        <Section title="What happened">
          <EventLog events={events} tasks={run.tasks} />
        </Section>
      )}
    </Page>
  );
}

function Result({ run }: { run: Run }) {
  const [to, text] = RESULT[run.kind] ?? ["", ""];
  return (
    <Section title="Result">
      {run.result?.id && (
        <p>
          <Link className="button primary" to={`${to}${run.result.id}`}>
            {text}
          </Link>
        </p>
      )}
      {run.result?.notes.length ? (
        <ul className="plain-list">
          {run.result.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : (
        <p>{run.kind === "RESCORE" ? "No agent took part." : run.status === "COMPLETED" ? "The agent had no remarks." : "Nothing was saved."}</p>
      )}
    </Section>
  );
}

/** Steps before the companies are known, then one row for each company with its steps in order. */
function Steps({ tasks, campaign }: { tasks: Task[]; campaign: boolean }) {
  const shared = tasks.filter((task) => !campaign || !task.branch);
  const stages = STAGES.filter((agent) => !OPTIONAL.includes(agent) || tasks.some((task) => task.agentId === agent));
  const companies = new Map<string, Task[]>();
  for (const task of tasks) {
    const company = task.branch.split(":")[0];
    if (campaign && company) companies.set(company, [...(companies.get(company) ?? []), task]);
  }
  return (
    <Section title="Steps">
      {tasks.length === 0 && <p>Waiting for a worker to start.</p>}
      <ol className="chain" aria-label={campaign ? "Steps for the whole campaign" : "Steps"}>
        {shared.map((task) => (
          <li key={task.id}>
            <Step task={task} named />
          </li>
        ))}
      </ol>
      {companies.size > 0 && (
        <div className="grid-scroll" tabIndex={0} role="region" aria-label="Steps for each company">
          <table className="grid">
            <thead>
              <tr>
                <th scope="col">Company</th>
                {stages.map((agent) => (
                  <th scope="col" key={agent}>
                    {words(agent)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...companies].map(([id, steps]) => (
                <tr key={id}>
                  <th scope="row">
                    <Link to={`/companies/${id}`}>{steps[0]?.company ?? "Company"}</Link>
                  </th>
                  {stages.map((agent) => {
                    const mine = steps.filter((step) => step.agentId === agent);
                    return (
                      <td key={agent}>
                        {mine.length ? mine.map((step) => <Step key={step.id} task={step} />) : <span className="small">Not reached</span>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

function Step({ task, named = false }: { task: Task; named?: boolean }) {
  return (
    <div className="step">
      {named && <strong>{words(task.agentId)}</strong>}
      <Status code={task.status} />
      {task.attempt > 1 && <span className="small line">Attempt {task.attempt}</span>}
      {task.error && <span className="small line">{task.error}</span>}
    </div>
  );
}

function EventLog({ events, tasks }: { events: RunEvent[]; tasks: Task[] }) {
  if (!events.length) return <p>Nothing yet.</p>;
  const company = new Map(tasks.map((task) => [task.id, task.company]));
  // The server's messages start with the agent's code. Its name is shown instead.
  const text = (event: RunEvent) => event.message.replace(/^AG-\d+ /, "");
  const about = (event: RunEvent) =>
    [event.agentId && words(event.agentId), event.taskId && company.get(event.taskId)].filter(Boolean).join(", ");
  return (
    <ol className="log">
      {events.map((event) => (
        <li key={event.seq}>
          <time dateTime={event.timestamp}>{asClock(event.timestamp)}</time>
          <span>
            {event.agentId && <strong>{about(event)}: </strong>}
            {event.opportunityId ? <Link to={`/opportunities/${event.opportunityId}`}>{text(event)}</Link> : text(event)}
          </span>
        </li>
      ))}
    </ol>
  );
}

/** Draws the elapsed time again each second while the run is going. */
function useClock(on: boolean) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!on) return;
    const timer = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [on]);
}
