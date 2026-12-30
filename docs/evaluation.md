# Measured on 2026-12-29

**Canned answers, no model.** These figures show how the rules, checks and scoring behave with a simple keyword script in
place of a model. They are not evidence of how accurate OnduAI is with a real model or real companies.

## Accuracy

24 fictional companies in `backend/evaluation/cases.json`: 14 to develop with and 10 held back. They include good leads,
old events, contradictions, duplicates, unsuitable companies and a page that gives orders. Nothing was changed in the
script after the first measurement. Repeat with `make evaluate`; details are in `backend/evaluation/result.json`.

| Measure | Target | Development part | Held-back part |
|---|---|---|---|
| Companies returned that fit the profile | at least 85% | 11 of 11 | 9 of 9 |
| Verified facts that are true | at least 90% | 21 of 22 (95%) | 19 of 21 (90%) |
| Facts with a source that may be used | 100% | 24 of 24 | 21 of 21 |
| Duplicate leads | 0% | 0 of 11 | 0 of 9 |
| Companies offered that are worth a call | none set | 3 of 3 | 3 of 4 |
| Good leads that were found | none set | 3 of 5 | 3 of 5 |

The groups are small. For 19 of 21, the 95% range is 71% to 97%, so the 90% target is met only on this sample.

Mistakes, all from the keyword script that stands in for the model:

- Missed: D01, D08, H01 and H10. Each says in its own words that it moves to the cloud, and the script did not see a
  change it knows. A real model should read these.
- Wrong: H07. The company says it "cancelled" the project, and the script knows only a few words for a denial.

The labels have one author, Claude, who also wrote the script. **Two people of the team still have to check them
independently**, as the specification asks. The time a person saves and the cost of a useful lead need real use.

## Speed

Measured in a Linux container with 4 processors, not on a team laptop. Repeat with `make speed` and `make evaluate`.

| Measure | Target | Result |
|---|---|---|
| API calls, 10 people at once, 3,600 calls | 95% under 200 ms | 95% under 59 ms |
| Document search in 500 passages, one at a time | 95% under 500 ms | 95% under 382 ms |
| Campaign run with 14 companies | under 15 minutes | 5 seconds. A real model will take far longer |
| Same input, same score | always | yes |
| Two workers on one queue | no run done twice | tested |

## With a real local model

One trial with `qwen3:4b` through Ollama, on 4 processors without a graphics chip, with two fictional companies. It shows
that a campaign works without a key. It says nothing about accuracy: one small run cannot.

- The run ended as PARTIAL after 90 minutes. All eight agents of the standard flow gave an accepted answer for the first
  company, and Python scored three leads for it: one HOT and two WARM. The second company had only old news, so it gave no lead.
- Research on the second company failed: the answer stood inside a copy of the schema three times. This is now accepted,
  tested with a copy of the answer's shape, not with a second full run.
- News research needed three tries for the first company, the most that are allowed.
- Mistakes that were seen, and what now stops them: an empty service list, a news date copied from OnduAI's own message
  (a 2025 article became December 2026), and an answer written inside a copy of the schema. Each has a test.
- **Not stopped:** the model called a plain company description a sign of hiring. A person must read the evidence before
  acting on a lead, and a larger model should be used where possible.

## Before showing figures to a jury

Run `make evaluate` with the chosen model, have two people check the labels, and add cases the team knows. Say how many
cases there were each time.

## Second trial with a local model, 29 December 2026

On Bharath's Mac, an earlier version stopped at AG-002 with `qwen3:8b`: `INVALID_OUTPUT` after two repairs. The same model,
run here from Qwen's own file, showed a likely cause: it answered "no approved services" without calling a tool, and then
invented services. The checks refused both answers. Now an agent whose answer must come from a look-up is refused when it looked
nothing up, and an open model can then only write a tool call. After that, AG-001 and AG-002 finished with `qwen3:8b` and
the three real sample services. This trial stopped there on purpose; a whole campaign with `qwen3:8b` has not been measured.
