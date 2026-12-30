---
type: epic
title: "Sales works with campaigns and opportunities in the browser"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: medium
---

# Sales works with campaigns and opportunities in the browser

## Description

The screens of specification section 11.1, except drafts, and the API routes they need. Covers specification tickets U-01 to U-03.

## Outcome

Sales runs a campaign, sees why each company was or was not chosen, and records a review without using the API directly.

## Invariants

- **INV-1 — Honest data:** Every screen shall say when the data is sample data.
- **INV-2 — Server decides:** The API shall check each role; hiding a button is never the protection.

## Requirements

- **REQ-01 — Campaigns:** Sales shall create a campaign from approved versions and start a run.
- **REQ-02 — Live run:** WHEN the connection is lost, the run screen shall continue without missing or repeating events.
- **REQ-03 — Reasons:** The system shall show why a lead was not qualified and which evidence is missing.
- **REQ-04 — Review:** IF someone else changed an opportunity first, THEN the system shall refuse the change and say so.
- **REQ-05 — Documents and profiles:** Admins shall upload and approve documents; Sales shall draft and approve customer profiles.
- **REQ-06 — Everyone can use it:** Each screen shall pass an automatic accessibility check in light and dark and fit a phone.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Campaign and live run | REQ-01, REQ-02 | INV-1, INV-2 | |
| **S2** | Leads, companies and opportunities | REQ-03, REQ-04, REQ-06 | INV-1, INV-2 | |
| **S3** | Documents, profiles, agents and settings | REQ-05 | INV-2 | |

## Done when

- `make test-screens` passes against a running stack.

## Boundaries

- Non-goal: outreach drafts, watchlists, recalculating a score on request, and company sign-in screens.

## References
