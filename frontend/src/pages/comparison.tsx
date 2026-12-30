import type { ReactNode } from "react";
import { Link, useParams } from "react-router";

import { useApi } from "../api/hooks";
import type { Comparison, ModeResult, ModeScore } from "../api/types";
import { Loaded, Page, Score, Section, Status, Table } from "../components/ui";
import { asMoney, asNumber, FINISHED, words } from "../labels";

const claims = (result: ModeResult, status: string) => asNumber(result.claims[status] ?? 0);
const MEASURES: [string, (result: ModeResult) => ReactNode][] = [
  ["Opportunities", (r) => asNumber(r.opportunities)],
  ["Companies researched", (r) => asNumber(r.companies)],
  ["Facts verified", (r) => claims(r, "VERIFIED")],
  ["Facts partly verified", (r) => claims(r, "PARTIALLY_VERIFIED")],
  ["Facts contradicted", (r) => claims(r, "CONTRADICTED")],
  ["Failed steps", (r) => asNumber(r.failedSteps)],
  ["Time taken", (r) => (r.seconds === null ? "Not started" : `${r.seconds.toFixed(1)} s`)],
  ["Tool calls", (r) => asNumber(r.toolCalls)],
  ["Tokens", (r) => asNumber(r.tokens)],
  ["Cost", (r) => asMoney(r.costUsd)],
];

export function ComparisonScreen() {
  const { id = "" } = useParams();
  const path = `/comparisons/${id}`;
  const seen = useApi<Comparison>(path).data;
  const over = seen?.results.every((r) => FINISHED.has(r.status)) ?? false;
  const comparison = useApi<Comparison>(path, { refetchInterval: over ? false : 2_000 });
  return <Loaded from={comparison}>{(c) => <Compared comparison={c} />}</Loaded>;
}

function Compared({ comparison: c }: { comparison: Comparison }) {
  const over = c.results.every((r) => FINISHED.has(r.status));
  return (
    <Page
      title="With and without BMAD"
      intro={`${c.campaignName}. The same request, data, checks and scoring in both runs.`}
      back={["campaign", `/campaigns/${c.campaignId}`]}
    >
      {c.canned && (
        <p>
          <strong>These are canned sample answers, the same in both modes.</strong> They show that both ways work. They say
          nothing about which is more accurate. That needs a real model.
        </p>
      )}
      <Section title="The two runs" note={over ? undefined : "The second run starts when the first one ends."}>
        <div className="grid-scroll" tabIndex={0} role="region" aria-label="Results of the two runs">
          <table className="grid pair">
            <thead>
              <tr>
                <th scope="col">Measure</th>
                {c.results.map((r) => (
                  <th scope="col" key={r.executionId}>
                    {words(r.agentMode)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">Run</th>
                {c.results.map((r) => (
                  <td key={r.executionId}>
                    <Status code={r.status} />
                    <Link className="line" to={`/executions/${r.executionId}`} aria-label={`Open the run ${words(r.agentMode).toLowerCase()}`}>
                      Open
                    </Link>
                  </td>
                ))}
              </tr>
              {MEASURES.map(([name, value]) => (
                <tr key={name}>
                  <th scope="row">{name}</th>
                  {c.results.map((r) => (
                    <td key={r.executionId}>{value(r)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>
      <Section
        title="Opportunities"
        note="More opportunities are not always better. Open one and read its sources to judge which run was right."
      >
        {c.opportunities.length ? (
          <Table
            label="Opportunities in both runs"
            items={c.opportunities}
            id={(o) => o.id}
            columns={[
              ["Company", (o) => <Link to={`/opportunities/${o.id}`}>{o.company}</Link>, "main"],
              ["Event", (o) => o.signal],
              ["Service", (o) => o.service],
              [words("NATIVE"), (o) => <Found score={o.native} />],
              [words("BMAD"), (o) => <Found score={o.bmad} />],
            ]}
          />
        ) : (
          <p>{over ? "Neither run found an opportunity." : "None yet."}</p>
        )}
      </Section>
    </Page>
  );
}

const Found = ({ score }: { score: ModeScore | null }) =>
  score ? <Score value={score.score} tier={score.tier} /> : <span className="small">Not found</span>;
