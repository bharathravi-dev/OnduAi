---
type: epic
title: "A campaign runs from company search to scored opportunities"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# A campaign runs from company search to scored opportunities

## Description

The eight core agents run in the fixed order on sample data, behind a swappable model. Covers specification tickets A-01 to A-06, except drafting services from documents.

## Outcome

Sales starts a campaign and receives opportunities whose facts link to saved sources and whose scores come from one formula.

## Invariants

- **INV-1 — Evidence first:** The system shall refuse an agent answer that cites evidence no tool returned.
- **INV-2 — Fixed order:** The application shall decide the order of agents, not a model.
- **INV-3 — One owner:** Only the worker that holds a run's lease shall write its results.

## Requirements

- **REQ-01 — Full run:** WHEN a campaign is executed, the system shall run the eight core agents and save scored opportunities.
- **REQ-02 — Verified facts:** IF a signal is stale, contradicted or unsupported, THEN the system shall not create an opportunity from it.
- **REQ-03 — Resume:** WHEN a worker stops, another worker shall continue from the last saved step.
- **REQ-04 — Limits:** The system shall stop new calls when tool calls, time or cost run out, or when the run is cancelled.
- **REQ-05 — Bad answers:** IF an answer breaks its contract, THEN the system shall ask for a repair at most twice.
- **REQ-06 — Swappable model:** WHERE a model provider is set, the system shall use it without other code changes.
- **REQ-07 — Live progress:** WHEN a client reconnects, the API shall replay the events it missed, in order.
- **REQ-08 — Document search:** WHEN a document is approved, the system shall make it searchable by meaning and by exact words.
- **REQ-09 — Withdrawal:** WHEN a document is withdrawn, search shall stop returning it at once.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Model provider and runtime | REQ-05, REQ-06 | INV-1 | |
| **S2** | Worker, order and limits | REQ-03, REQ-04 | INV-2, INV-3 | |
| **S3** | Core agents | REQ-01, REQ-02 | INV-1, INV-2 | |
| **S4** | Campaign API and progress | REQ-07 | | |
| **S5** | Documents | REQ-08, REQ-09 | | |

## Done when

- `make demo` prints scored opportunities on a clean start.
- The stale, contradicted, duplicate and malicious samples give the expected results in tests.

## Boundaries

- Non-goal: screens, BMAD mode, plugins, live sources, the seven optional agents, and drafting services from documents.

## References

- specification — AGENT_SPEC.md, sections 5, 6, 7 and 11
- decisions — docs/ADR/0004-agent-run.md, docs/ADR/0005-document-search.md

## Notes

- Decision: canned model answers are used until the team chooses a provider.
