import { call } from "../api/client";
import { useApi, useChange, useMe } from "../api/hooks";
import type { Agents, CheckResult, Plugin, Settings } from "../api/types";
import { Loaded, Page, Problem, ReasonButton, Section, Status, Table } from "../components/ui";
import { asMoney, asNumber, words } from "../labels";
import { AiModel } from "./ai-model";
import { RetentionSection } from "./retention";

const PARTS: [string, string][] = [
  ["FIND", "Find: spot the right leads"],
  ["REACH", "Reach: start real conversations"],
  ["WIN", "Win: learn what works"],
  ["SETUP", "Set up: your services and customers"],
];

export function AgentList() {
  const agents = useApi<Agents>("/agents");
  return (
    <Page title="Agents" intro="Each agent has one job and a fixed list of tools. The app decides their order.">
      <Loaded from={agents}>
        {(a) => (
          <>
            {a.bmadPack && (
              <p>
                With BMAD, an agent takes its role from a BMAD-format skill.{" "}
                {a.bmadOn ? "The skills are on, so a campaign can use them." : "The skills are off. An admin can turn them on in Settings."}
              </p>
            )}
            {PARTS.map(([part, title]) => (
              <Section key={part} title={title}>
                <Table
                  label={title}
                  items={a.items.filter((x) => x.part === part)}
                  id={(x) => x.code}
                  columns={[
                    [
                      "Agent",
                      (x) => (
                        <>
                          <strong>{x.name.replace(/ Agent$/, "")}</strong>
                          {!x.enabled && <Status code="OFF" />}
                        </>
                      ),
                      "main",
                    ],
                    [
                      "What it does",
                      (x) => (
                        <>
                          {x.does}
                          <span className="small line">{x.when}.</span>
                        </>
                      ),
                    ],
                    [
                      "BMAD skill",
                      (x) =>
                        x.bmad ? (
                          <>
                            <strong>{x.bmad.title}</strong>
                            <span className="small line">{x.bmad.useWhen}</span>
                            <code className="small">{x.bmad.skill}</code>
                          </>
                        ) : (
                          "None"
                        ),
                    ],
                    ["May use", (x) => x.maxTools.map((tool) => tool.replaceAll("_", " ")).join(", ") || "No tools"],
                  ]}
                />
              </Section>
            ))}
            <Section title="BMAD’s own agents" note="They help the team build OnduAI, in Claude Code. They do not run inside this app.">
              <Table
                label="BMAD’s own agents"
                items={a.builders}
                id={(x) => x.name}
                columns={[
                  ["Agent", (x) => x.name, "main"],
                  ["Role", (x) => x.title],
                  ["What it does", (x) => x.does],
                ]}
              />
            </Section>
          </>
        )}
      </Loaded>
    </Page>
  );
}

export function SettingsScreen() {
  const me = useMe();
  return (
    <Page title="Settings">
      <Loaded from={me}>
        {(user) =>
          user.role === "ADMIN" ? (
            <>
              <AiModel />
              <Plugins />
              <RetentionSection />
              <Values />
            </>
          ) : (
            <p>Only an admin can see the settings.</p>
          )
        }
      </Loaded>
    </Page>
  );
}

/** Models are chosen above, under AI model. */
const installed = (plugin: Plugin) => plugin.kind !== "MODEL";

function Plugins() {
  const plugins = useApi<{ items: Plugin[] }>("/plugins");
  return (
    <Section
      title="Plugins"
      note="Folders in the server's plugins folder. A plugin is tested each time you turn it on. If its files change later, it turns off."
    >
      <Loaded from={plugins}>
        {(p) =>
          p.items.some(installed) ? (
            <ul className="claims">
              {p.items.filter(installed).map((item) => (
                <PluginItem key={item.name} plugin={item} />
              ))}
            </ul>
          ) : (
            <p>No plugins are installed.</p>
          )
        }
      </Loaded>
    </Section>
  );
}

function PluginItem({ plugin }: { plugin: Plugin }) {
  const { name, title, state } = plugin;
  const test = useChange(() => call<CheckResult>(`/plugins/${name}/check`, { method: "POST" }));
  const turn = useChange((to: { action: "enable" | "disable"; reason: string }) =>
    call(`/plugins/${name}/${to.action}`, { method: "POST", json: { reason: to.reason } }),
  );
  const choosable = plugin.kind === "AGENT_PACK" || plugin.kind === "TOOL";
  return (
    <li>
      <div className="section-head">
        <h3>{title}</h3>
        <Status code={state} />
      </div>
      <p>{plugin.description}</p>
      {plugin.problem && <p>{plugin.problem}</p>}
      <p className="small">
        {[
          plugin.kind && words(plugin.kind),
          plugin.version && `version ${plugin.version}`,
          plugin.agents.length > 0 && `${plugin.agents.length} agents`,
          plugin.tools.length > 0 && plugin.tools.map((tool) => tool.replaceAll("_", " ")).join(" and "),
          plugin.sites.length > 0 && `only from ${plugin.sites.join(", ")}`,
        ]
          .filter(Boolean)
          .join(", ")}
      </p>
      <div className="actions">
        {choosable && (
          <button type="button" disabled={test.isPending} aria-label={`Test ${title}`} onClick={() => test.mutate(undefined)}>
            {test.isPending ? "Testing…" : "Test"}
          </button>
        )}
        {choosable && state !== "ON" && (
          <ReasonButton
            action="Turn on"
            title={`Turn on ${title}?`}
            explain="It is tested first. New runs can use it from then on."
            onConfirm={(reason) => turn.mutateAsync({ action: "enable", reason })}
          />
        )}
        {plugin.switchedOn && (
          <ReasonButton
            action="Turn off"
            title={`Turn off ${title}?`}
            explain="New runs will not use it. Saved results stay."
            kind="danger"
            onConfirm={(reason) => turn.mutateAsync({ action: "disable", reason })}
          />
        )}
      </div>
      {test.isError && <Problem error={test.error} />}
      {test.data && (
        <div role="status" aria-label={`Test results for ${title}`}>
          <ul>
            {test.data.checks.map((check) => (
              <li key={check.name}>
                <Status code={check.passed ? "COMPLETED" : "FAILED"}>{check.name}</Status>
                {check.detail && <span className="small line">{check.detail}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

function Values() {
  const settings = useApi<Settings>("/settings");
  return (
    <Section title="Limits and data" note="Set on the server in its .env file, except the model and its cost limit.">
      <Loaded from={settings}>
        {(s) => (
          <dl className="facts">
            <dt>Data</dt>
            <dd>{s.dataMode === "fixture" ? "Sample data" : words(s.dataMode.toUpperCase())}</dd>
            <dt>Model</dt>
            <dd>{s.modelProvider === "fixture" ? "Sample answers" : s.modelId}</dd>
            <dt>Search model</dt>
            <dd>{s.embeddingModel}, runs on this server</dd>
            <dt>Sending messages</dt>
            <dd>{s.externalOutreachEnabled ? "On" : "Off. OnduAI never contacts a company."}</dd>
            <dt>Companies in one run</dt>
            <dd>At most {s.maxCompanies}</dd>
            <dt>Tool calls in one run</dt>
            <dd>At most {asNumber(s.maxRunToolCalls)}</dd>
            <dt>Time for one run</dt>
            <dd>At most {Math.round(s.maxRunSeconds / 60)} minutes</dd>
            <dt>Tokens in one run</dt>
            <dd>At most {asNumber(s.maxRunTokens)}</dd>
            <dt>Cost of one run</dt>
            <dd>At most {asMoney(s.maxRunCostUsd)}</dd>
          </dl>
        )}
      </Loaded>
    </Section>
  );
}
