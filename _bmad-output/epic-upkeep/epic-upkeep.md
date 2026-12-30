---
type: epic
title: "OnduAI stays right after the first run"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# OnduAI stays right after the first run

## Description

Bharath's request of 29 December 2026 to finish what was listed as not built.

## Outcome

Old leads can be scored again, people see what happened, documents stay searchable, old data can go, and slow steps show.

## Invariants

- **INV-1 — History:** An earlier score, an approved version and the audit list shall never change.
- **INV-2 — Consent to delete:** The system shall delete nothing until an admin turned it on.
- **INV-3 — Quiet traces:** A trace shall never hold a prompt, an answer, an address or a key.
- **INV-4 — One organisation:** Deletion shall touch only the organisation that asked for it.

## Requirements

- **REQ-01 — Weights:** An admin shall draft and approve other weights that total 100.
- **REQ-02 — Score again:** WHEN a person scores an opportunity again, the system shall add a score and keep the earlier ones.
- **REQ-03 — Notices:** WHEN a run ends, a watched company has news or a draft waits, the system shall tell the people concerned once.
- **REQ-04 — New index:** WHEN the search model changes, the system shall index every approved document again.
- **REQ-05 — Deletion:** WHERE an admin turned it on, the system shall delete data that did not change for the chosen time.
- **REQ-06 — Preview:** The system shall show what would be deleted before an admin turns it on.
- **REQ-07 — Traces:** WHERE a collector is set, the system shall trace requests, runs, agents, model calls and tools.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Scoring | REQ-01, REQ-02 | INV-1 | |
| **S2** | Notices | REQ-03 | INV-4 | |
| **S3** | Index | REQ-04 | INV-4 | |
| **S4** | Deletion | REQ-05, REQ-06 | INV-1, INV-2, INV-4 | |
| **S5** | Traces | REQ-07 | INV-3 | |

## Done when

- `make test` and `make test-screens` pass.

## Boundaries

- Non-goal: notices by e-mail or chat. Nothing leaves the app.
- Non-goal: turning deletion on. An admin decides that.

## References
