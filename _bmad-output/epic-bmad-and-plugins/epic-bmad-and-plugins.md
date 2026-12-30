---
type: epic
title: "Campaigns run with or without BMAD, and plugins add agents and sources"
okrs: []
invariants: []
sources: ["AGENT_SPEC.md"]
after: []
refined: true
risk: high
---

# Campaigns run with or without BMAD, and plugins add agents and sources

## Description

The BMAD mode, plugin registry and comparison of the approved design.

## Outcome

Sales runs the same campaign in both modes and sees them side by side. An admin adds a source without a change in the code.

## Invariants

- **INV-1 — Same limits:** A plugin or mode shall never widen an agent's tools or skip a check, the scoring or an approval.
- **INV-2 — Off by default:** A plugin shall be used only while an admin's approval matches its exact files.

## Requirements

- **REQ-01 — BMAD mode:** WHEN a run uses BMAD mode, each agent shall read its role from its skill in the active pack.
- **REQ-02 — Text only:** IF a skill holds a script, an unknown field or a tool above the agent's list, THEN the system shall refuse the pack.
- **REQ-03 — Switching:** An admin shall test plugins and turn them on or off, with a reason that is kept.
- **REQ-04 — Outside sources:** Data source plugins shall run outside the application and return only results from their listed sites.
- **REQ-05 — Failure:** IF a plugin fails, THEN the run shall continue with its other sources.
- **REQ-06 — Comparison:** Sales shall run a campaign in both modes and see results, time, calls and cost side by side.

## Story Coverage Matrix

| Story | Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | BMAD mode | REQ-01, REQ-02 | INV-1, INV-2 | |
| **S2** | Plugins and a sample source | REQ-03, REQ-04, REQ-05 | INV-1, INV-2 | |
| **S3** | Comparison | REQ-06 | INV-1 | |

## Done when

- `make test` and `make test-screens` pass.

## Boundaries

- Non-goal: measuring which mode is more accurate. That needs a real model.
- Non-goal: indexing stored documents again after the search model changes.

## References
