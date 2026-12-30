---
type: epic
title: "All agents work, every specified case is tested, and the demo is rehearsed"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# All agents work, every specified case is tested, and the demo is rehearsed

## Description

Tests, measurement and demo of the approved design, with service drafting and the seven agents that were still open.

## Outcome

The team can show OnduAI from an uploaded document to a drafted message, and can say what was measured and what was not.

## Invariants

- **INV-1 — People decide:** An agent's draft or advice shall change nothing until a person approves it, and nothing shall be sent.
- **INV-2 — Honest figures:** Every figure shall name its number of cases, its model and its limits.

## Requirements

- **REQ-01 — Services:** WHEN an admin chooses approved documents, the system shall draft services that each name their source.
- **REQ-02 — Profiles:** Sales shall get a drafted customer profile from a goal, with open questions.
- **REQ-03 — Contacts and vendors:** WHERE chosen, a campaign shall add roles, current professionals with a source, and documented vendors.
- **REQ-04 — Messages:** The system shall export a message only once, with a valid approval of its exact text.
- **REQ-05 — Watching:** The system shall show each new event of a watched company once.
- **REQ-06 — Feedback:** IF there are fewer than 20 answers, THEN the system shall make no suggestion.
- **REQ-07 — Cases:** Each of the 25 cases in the specification shall have a test.
- **REQ-08 — Measurement:** Accuracy and speed shall be measured on labelled cases, with a part held back.
- **REQ-09 — Demo:** The demo shall have a script, a rehearsal and a recorded run that says it is one.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Drafts by an agent | REQ-01, REQ-02, REQ-06 | INV-1 | |
| **S2** | People, vendors and messages | REQ-03, REQ-04 | INV-1 | |
| **S3** | Watching | REQ-05 | INV-1 | |
| **S4** | Test, measure, demo | REQ-07, REQ-08, REQ-09 | INV-2 | |

## Done when

- `make test`, `make test-screens`, `make evaluate` and `make rehearse` finish.

## Boundaries

- Non-goal: accuracy of a real model or on real companies.
- Non-goal: sending messages, or scoring old opportunities again with other weights.

## References
