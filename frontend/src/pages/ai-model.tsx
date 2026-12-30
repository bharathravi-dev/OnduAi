import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { call } from "../api/client";
import { useApi, useChange } from "../api/hooks";
import type { ModelChoice, ModelChosen, ModelSettings, ModelTest, Provider } from "../api/types";
import { Field, Loaded, Problem, Section, Status } from "../components/ui";
import { asMoment, asMoney } from "../labels";

const KEY: Record<string, [string, "good" | "warn"]> = {
  SAVED: ["Key saved", "good"],
  SERVER: ["Key set on the server", "good"],
  MISSING: ["No key yet", "warn"],
  UNREADABLE: ["Save the key again", "warn"],
};

export function AiModel() {
  const settings = useApi<ModelSettings>("/model-settings");
  return (
    <Section title="AI model" note="The model that all agents use. A change applies to new runs. Runs that have started keep their model.">
      <Loaded from={settings}>{(s) => <Choose settings={s} />}</Loaded>
    </Section>
  );
}

function Choose({ settings }: { settings: ModelSettings }) {
  const { current, providers } = settings;
  const [picked, setPicked] = useState(current.provider);
  const provider = providers.find((p) => p.id === picked);
  return (
    <>
      <p className="lead">
        In use: {current.title}
        {current.provider !== "fixture" && `, ${current.modelId}`}
      </p>
      {settings.liveData && settings.liveProblem && (
        <p>
          <Status code="BLOCKED">No live search yet</Status> {settings.liveProblem}.
        </p>
      )}
      <fieldset className="choices">
        <legend className="hidden">Where the model runs</legend>
        {providers.map((p) => (
          <label key={p.id} className={p.id === picked ? "choice on" : "choice"}>
            <input type="radio" name="provider" checked={p.id === picked} onChange={() => setPicked(p.id)} />
            <span>
              <strong>{p.title}</strong>
              <span className="small line">{p.about}</span>
              {p.key && (
                <Status code={p.key} as={KEY[p.key]?.[1] ?? "plain"}>
                  {KEY[p.key]?.[0]}
                </Status>
              )}
            </span>
          </label>
        ))}
      </fieldset>
      {provider && <Setup key={provider.id} provider={provider} settings={settings} />}
    </>
  );
}

function Setup({ provider, settings }: { provider: Provider; settings: ModelSettings }) {
  const sample = provider.id === "fixture";
  const hasKey = !provider.needsKey || provider.key === "SAVED" || provider.key === "SERVER";
  return (
    <div className="setup">
      <h3>{provider.title}</h3>
      {provider.id === "claude" && (
        <p>
          A Claude Pro or Max plan cannot be used here. Anthropic allows other programs to use an API key only (
          <Out to="https://code.claude.com/docs/en/legal-and-compliance">Anthropic’s terms</Out>).
        </p>
      )}
      {provider.keyPage && <KeyForm provider={provider} canSave={settings.canSaveKeys} />}
      {provider.id === "ollama" && (
        <p>
          Start Ollama on this computer and download a model that can call tools, for example with <code>ollama pull qwen3:8b</code>.
          A run can take many minutes.
        </p>
      )}
      {!sample && provider.id !== "claude" && (
        <p>To search the real internet you also need a Claude API key. This model then works on what the search finds.</p>
      )}
      {hasKey && <ModelForm provider={provider} settings={settings} />}
    </div>
  );
}

function KeyForm({ provider, canSave }: { provider: Provider; canSave: boolean }) {
  const [key, setKey] = useState("");
  const address = `/model-settings/keys/${provider.id}`;
  const save = useChange(
    () => call(address, { method: "PUT", json: { key } }),
    () => setKey(""),
  );
  const remove = useChange(() => call(address, { method: "DELETE" }));
  const saved = provider.key === "SAVED" || provider.key === "UNREADABLE";
  if (!canSave) return <p>Keys cannot be saved yet. Run “make setup” on the server, then start OnduAI again.</p>;
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(undefined);
      }}
    >
      <Field
        label={saved ? "Replace the API key" : "API key"}
        hint={
          provider.keySavedAt
            ? `Saved on ${asMoment(provider.keySavedAt)}. A saved key is locked and is never shown again.`
            : "The key is locked before it is saved, and it is never shown again."
        }
      >
        {(ids) => (
          <input
            {...ids}
            type="password"
            autoComplete="off"
            spellCheck={false}
            required
            minLength={8}
            maxLength={500}
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
        )}
      </Field>
      <p>
        <Out to={provider.keyPage ?? ""}>Get a key from {provider.title}</Out>
      </p>
      {save.isError && <Problem error={save.error} />}
      {remove.isError && <Problem error={remove.error} />}
      <div className="actions">
        <button type="submit" disabled={save.isPending || !key.trim()}>
          {save.isPending ? "Saving…" : "Save key"}
        </button>
        {saved && (
          <button type="button" className="danger" disabled={remove.isPending} onClick={() => remove.mutate(undefined)}>
            Remove key
          </button>
        )}
      </div>
    </form>
  );
}

function ModelForm({ provider, settings }: { provider: Provider; settings: ModelSettings }) {
  const { current } = settings;
  const mine = current.provider === provider.id;
  const sample = provider.id === "fixture";
  const paid = !provider.local && !sample;
  const [modelId, setModel] = useState(mine ? current.modelId : provider.defaultModel);
  const [baseUrl, setBaseUrl] = useState(mine ? current.baseUrl : "");
  const [context, setContext] = useState(String(mine ? current.contextTokens : 16384));
  const known = provider.knownPrices.find((p) => p.modelId === modelId);
  const [typed, setTyped] = useState(
    mine ? { model: current.modelId, input: String(current.inputUsdPerMillion), output: String(current.outputUsdPerMillion) } : null,
  );
  // A typed price belongs to one model. Another model starts from its known price again.
  const prices =
    typed?.model === modelId ? typed : { input: String(known?.inputUsdPerMillion ?? ""), output: String(known?.outputUsdPerMillion ?? "") };
  const [limit, setLimit] = useState(String(mine && current.maxRunCostUsd ? current.maxRunCostUsd : ""));

  const where = { provider: provider.id, baseUrl: provider.local ? baseUrl.trim() : "" };
  const [listed, setListed] = useState(where.baseUrl); // the address that was last left, so typing does not send a request each time
  const models = useQuery({
    queryKey: ["models", provider.id, listed, provider.keySavedAt],
    queryFn: () => call<ModelTest>("/model-settings/test", { method: "POST", json: { ...where, baseUrl: listed } }),
    enabled: !sample && (provider.id !== "local-server" || listed !== ""),
    staleTime: 60_000,
    retry: false,
  });
  const body = (): ModelChoice => ({
    ...where,
    modelId: sample ? "" : modelId.trim(),
    contextTokens: provider.id === "ollama" ? Number(context) : null,
    inputUsdPerMillion: paid ? Number(prices.input) : 0,
    outputUsdPerMillion: paid ? Number(prices.output) : 0,
    maxRunCostUsd: Number(limit) || 0,
  });
  const use = useChange(() => call<ModelChosen>("/model-settings", { method: "POST", json: body() }));
  const outcome = use.data;
  const price = (name: "input" | "output", label: string) => (
    <Field label={label}>
      {(ids) => (
        <input
          {...ids}
          type="number"
          min="0.000001"
          max="1000"
          step="any"
          required
          value={prices[name]}
          onChange={(e) => setTyped({ model: modelId, input: prices.input, output: prices.output, [name]: e.target.value })}
        />
      )}
    </Field>
  );
  const choices = models.data?.models ?? [];
  const failed = models.data?.checks.find((c) => !c.passed);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        use.mutate(undefined);
      }}
    >
      {!sample && (
        <div className="filters">
          {provider.local && (
            <Field
              label="Address"
              hint={
                provider.id === "ollama"
                  ? `Leave empty for ${provider.defaultAddress}, which is Ollama on this computer.`
                  : "For example http://host.docker.internal:1234/v1 for LM Studio on this computer."
              }
            >
              {(ids) => (
                <input
                  {...ids}
                  type="url"
                  required={provider.id === "local-server"}
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  onBlur={() => setListed(baseUrl.trim())}
                />
              )}
            </Field>
          )}
          <Field label="Model" hint={models.isFetching ? "Reading the list of models…" : failed ? failed.detail : modelHint(choices)}>
            {(ids) => (
              <>
                <input {...ids} list={`${ids.id}-list`} required maxLength={200} value={modelId} onChange={(e) => setModel(e.target.value)} />
                <datalist id={`${ids.id}-list`}>
                  {choices.map((name) => (
                    <option key={name} value={name} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          {provider.id === "ollama" && (
            <Field label="Length of the context, in tokens" hint="Larger reads more at once and needs more memory.">
              {(ids) => (
                <input {...ids} type="number" min={4096} max={262144} step={1024} required value={context} onChange={(e) => setContext(e.target.value)} />
              )}
            </Field>
          )}
          {paid && price("input", "Price of input, USD per million tokens")}
          {paid && price("output", "Price of output, USD per million tokens")}
          {(paid || settings.liveData) && (
            <Field label="Most that one run may cost, in USD" hint="A run stops before it goes above this.">
              {(ids) => (
                <input {...ids} type="number" min="0.01" max="100" step="0.01" required value={limit} onChange={(e) => setLimit(e.target.value)} />
              )}
            </Field>
          )}
        </div>
      )}
      {provider.pricePage && (
        <p>
          <Out to={provider.pricePage}>Prices of {provider.title}</Out>
        </p>
      )}
      <div className="actions">
        <button type="submit" className="primary" disabled={use.isPending}>
          {use.isPending ? "Testing the model…" : sample ? "Use sample answers" : "Test and use"}
        </button>
      </div>
      {use.isPending && !sample && (
        <p role="status">The model gets one short question{provider.local ? ". The first answer can take a minute" : ""}.</p>
      )}
      {use.isError && <Problem error={use.error} />}
      {outcome && (
        <div role="status" aria-label="Result of the test">
          <ul>
            {outcome.test.checks.map((check) => (
              <li key={check.name}>
                <Status code={check.passed ? "COMPLETED" : "FAILED"}>{check.name}</Status>
                {check.detail && <span className="small line">{check.detail}</span>}
              </li>
            ))}
          </ul>
          <p>
            {outcome.saved
              ? `New runs use ${sample ? "the sample answers" : outcome.settings.current.modelId}${paid ? `, up to ${asMoney(outcome.settings.current.maxRunCostUsd)} a run` : ""}.`
              : "Nothing was changed. The model in use stays the same."}
          </p>
        </div>
      )}
    </form>
  );
}

const modelHint = (names: string[]) => {
  if (!names.length) return "Type the model’s name.";
  return names.length <= 8 ? `Available: ${names.join(", ")}` : `${names.length} models are available. Type to search.`;
};

function Out({ to, children }: { to: string; children: ReactNode }) {
  return (
    <a href={to} target="_blank" rel="noopener noreferrer">
      {children} <span className="small">(opens in a new tab)</span>
    </a>
  );
}
