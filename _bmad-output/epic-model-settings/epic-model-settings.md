---
type: epic
title: "An admin chooses the AI model in the app"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# An admin chooses the AI model in the app

## Description

Bharath's request of 29 December 2026: settings for an API key, Ollama or Hugging Face, a local model that runs, and the
BMAD agents with a description.

## Outcome

An admin picks a model in Settings, tests it, and the next run uses it. No key is needed for a local model.

## Invariants

- **INV-1 — Hidden keys:** The system shall never return, log or repeat an API key.
- **INV-2 — Budget:** A paid model shall never run without its prices and a limit per run.
- **INV-3 — Fixed hosts:** A key shall go only to its provider, and a local address only to an allowed host.

## Requirements

- **REQ-01 — Choice:** An admin shall choose among sample answers, Ollama, another local server, Hugging Face, Claude, Gemini and OpenAI.
- **REQ-02 — Test:** WHEN an admin chooses a model, the system shall first check that it answers and can call a tool.
- **REQ-03 — Same run, same model:** A run shall keep the model it was requested with.
- **REQ-04 — Local run:** WHERE a local model is chosen, the agents shall work without a key.
- **REQ-05 — Live search:** IF the model, the search key or the limit is missing, THEN no live run shall start.
- **REQ-06 — Agents:** The screens shall say what each agent and each BMAD skill does.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Settings | REQ-01, REQ-02, REQ-03, REQ-05 | INV-1, INV-2, INV-3 | |
| **S2** | Local model | REQ-04 | INV-3 | |
| **S3** | Agents | REQ-06 | INV-1 | |

## Done when

- `make test` and `make test-screens` pass, and a campaign ends on a real local model.

## Boundaries

- Non-goal: a Claude Pro or Max plan. Anthropic's terms do not allow it in a product.
- Non-goal: turning on live data. The team decides that.

## References
