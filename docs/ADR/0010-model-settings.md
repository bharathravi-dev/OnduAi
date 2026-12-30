# 10. The AI model is chosen in the app

2026-12-29. Bharath asked for settings with an API key, a Claude Pro licence, Ollama or Hugging Face, a local model that
runs, and a list of the BMAD agents with what each one does.

## Choosing

- An admin chooses the provider and the model in Settings. That choice comes before `MODEL_PROVIDER` in `.env`.
- A model is used only after a test: the server answers, the model is there, and the model calls a tool. Agents work
  through tools, so a model that only writes text is refused.
- Choices are only added, never changed. A run keeps the model it was requested with; keys are always the current ones. A
  watched company's next check also keeps the model it was planned with.
- A paid model needs its two prices and a limit per run, because the budget is worked out from the prices.

## A Claude Pro or Max plan is not offered

Anthropic's terms (<https://code.claude.com/docs/en/legal-and-compliance>, read on 29 December 2026) do not let a third
party offer Claude.ai sign-in in its product or send its users' requests through Free, Pro, Max or Ultra plans. Products
use an API key. The Settings screen says so.

## Keys

- The specification wants keys in a secret store or the environment. Keys that an admin saves are locked with Fernet, using
  a key made from `KEY_ENCRYPTION_SECRET`, the organisation and the provider. The secret stays in `.env`, never in the database.
- No route returns a key, or a part of one. Errors of a provider are put in our own words, because they can repeat a request.
- Whoever has both the database and `.env` can open the keys. A real deployment needs a secret manager.
- The API now holds the provider keys too, not only the worker, because it runs the connection test.

## Local models

- Ollama gets its own request format. Its default context is too short for the agents and drops the start of a long
  conversation without a word, and the rules are at the start. The app sets the length itself and stops when a text is
  too long.
- A model that explains instead of answering is asked once more, and then Ollama can only write the fields of the answer's
  JSON Schema. Length limits and patterns are left out of it: with them, a real model needed many minutes for one word.
  The full contract is still checked afterwards.
- The planner now gets the list of permitted stages. The specified prompt speaks of them but never named them; canned
  answers had hidden that.
- Local models get 15 minutes for each agent, 2 hours for a run, and check one company at a time. They have no price.
- A local model can only be on the hosts in `LOCAL_MODEL_HOSTS`, so the address field cannot reach other servers.
- Hugging Face, OpenAI and other local servers share one adapter for the common chat format. LiteLLM would do the same with
  a much larger dependency.

## Live search

Searching the real internet still uses Claude's web search (ADR 9), so it needs a Claude API key also when the agents use
another model. The model, the key and the limit can now be set in the app, so the server starts in live mode without
them. Every live run is refused until all three are there. `DATA_MODE` stays in `.env`: going live is the team's decision.
