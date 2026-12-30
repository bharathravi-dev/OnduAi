---
type: epic
title: "One flow leads from an internet search to a meeting"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# One flow leads from an internet search to a meeting

## Description

Bharath's request of 29 December 2026: find the right leads, start real conversations, book more meetings.

## Outcome

Sales names a business domain, sees companies from the internet, and follows each chosen company to a meeting.

## Invariants

- **INV-1 — Real sources:** A result shall be shown only with an address that the search returned.
- **INV-2 — People act:** The system shall never send a message, book a meeting or contact a company.
- **INV-3 — Budget:** A search shall never start when its highest cost does not fit in the run's budget.

## Requirements

- **REQ-01 — Search:** WHEN a person names a business domain, the system shall search by itself and list the companies with their sources.
- **REQ-02 — Choice:** The agents shall check only the companies a person chose.
- **REQ-03 — Live source:** WHERE live data is switched on, searches shall use the real internet; otherwise sample data.
- **REQ-04 — Conversation:** Sales shall report messages, replies and meetings, and the system shall accept only steps that fit.
- **REQ-05 — Approved text:** IF a text was not approved and exported, THEN it shall not count as sent.
- **REQ-06 — One view:** The screens shall group the work as Find, Reach and Win and count each part.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Find | REQ-01, REQ-02, REQ-03 | INV-1, INV-3 | |
| **S2** | Reach and Win | REQ-04, REQ-05 | INV-2 | |
| **S3** | Screens | REQ-06 | INV-2 | |

## Done when

- `make test` and `make test-screens` pass.

## Boundaries

- Non-goal: sending messages or booking meetings. The specification leaves these to a separately approved extension.
- Non-goal: measuring real searches. That needs a key and the team's approval.

## References
