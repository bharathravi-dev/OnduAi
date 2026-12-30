---
type: epic
title: "OnduAI starts from a clean checkout and enforces its safety rules"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: medium
---

# OnduAI starts from a clean checkout and enforces its safety rules

## Description

The base every agent and screen depends on: the Flask API, the databases, the agent contracts, the
scoring formula, the policy gateway and labelled sample data. It covers specification tickets F-01 to F-05.

## Outcome

A developer starts the stack with one command, signs in as a demo user, and every tool call is checked, recorded and tied to evidence.

## Invariants

- **INV-1 — Tenant isolation:** The database shall return only rows of the signed-in user's organisation.
- **INV-2 — Fixed score:** The Python calculator shall be the only source of a stored score.
- **INV-3 — Server IDs:** The gateway shall issue every evidence ID.
- **INV-4 — No live data by default:** IF the run mode is FIXTURE, THEN the gateway shall make no external network call.

## Requirements

- **REQ-01 — Clean start:** WHEN the stack starts on an empty machine, the system shall apply all migrations before the API accepts requests.
- **REQ-02 — Demo sign-in:** WHEN the environment is local and in fixture mode, the API shall issue a demo token for one of three roles.
- **REQ-03 — Unsafe settings refused:** IF production starts with fixture sign-in, default passwords or missing identity settings, THEN the API shall stop at startup.
- **REQ-04 — Agent contracts:** The system shall validate input and output of all 15 agents against the specification's schemas and reject unknown fields.
- **REQ-05 — Agent registry:** The API shall list all 15 agents with priority, prompt version, schema version and maximum tools.
- **REQ-06 — Scoring:** WHEN given the specification's sample factors, the calculator shall return 82.0 and HOT.
- **REQ-07 — Evidence gate:** IF the evidence gate fails, THEN the calculator shall never return HOT, WARM or COLD.
- **REQ-08 — Permission check:** IF a tool is outside an agent's list, the request's list, or the run's budget, THEN the gateway shall refuse it and record the refusal.
- **REQ-09 — Address safety:** IF a web address is private, uses another scheme, or is not on the allowlist, THEN the gateway shall refuse it.
- **REQ-10 — Sample sources:** The fixture tools shall return the same labelled fictional results on every run.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Schemas, prompts, registry | REQ-04 | | |
| **S2** | Stack, database, API, sign-in | REQ-01, REQ-02, REQ-03, REQ-05 | INV-1 | |
| **S3** | Scoring | REQ-06, REQ-07 | INV-2 | |
| **S4** | Policy gateway | REQ-08, REQ-09 | INV-1, INV-3, INV-4 | |
| **S5** | Sample data and tools | REQ-10 | INV-3, INV-4 | |

## Done when

- `docker compose up` on a clean checkout reaches a healthy API with migrations and sample data applied.
- The test suite passes against real PostgreSQL, including the cross-tenant tests (INV-1).
- Every refused call in the gateway tests leaves an audit record.

## Boundaries

- Non-goal: running agents, document embedding, screens, plugins and live data sources.

## References

- specification — AGENT_SPEC.md, sections 5, 7, 8, 9, 10 and 17
- decisions — docs/ADR

## Notes

- Decision: 2026-12-29 Bharath approved Flask in place of FastAPI.
