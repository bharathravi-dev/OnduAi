# 4. How a campaign run works

2026-12-29. Within the approved design; details decided while building.

- **One job per run.** A worker leases the run and starts its agents in threads. Each finished step is saved, so another
  worker can continue. A fence number stops a worker that lost its lease from writing.
- **Records beside the input.** AG-008 receives only signal IDs, and has no tool to read them. The runtime therefore adds
  the stored rows as `records` next to the request. The input schema is unchanged.
- **Scores have a ceiling.** Python prepares the six factors from stored records. AG-009 may lower a factor or call it
  unknown, but not raise it. Python then calculates the score.
- **Identity.** A company is accepted only with a page from its own site. Others are left out of the run.
- **Fallback plan.** If AG-001 does not return the fixed order, the fixed order is used.
- **Cost.** Each model call reserves its highest possible cost first. A failed call that may be charged keeps its
  reservation.
- **Sample dates.** Fixture runs use the date of the sample data, so results do not change as time passes.
