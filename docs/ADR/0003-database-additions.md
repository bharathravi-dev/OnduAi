# 3. Additions to the specified database

2026-12-29. Accepted with the design.

- `index_outbox`: the specification requires reliable index updates but lists no table for them.
- `plugins`, `plugin_settings`: the plug-and-play system.
- `knowledge_chunks`: heading path, token count and embedding version.
- `capabilities.service_key`: a stable identity across versions.
- `agent_executions` and `agent_tasks`: usage counters, so a budget is taken in one atomic update.
- `outreach_draft_evidence` replaces the `evidence_ids` array with a link table.
- Triggers keep approved versions unchanged, and the API role may only add to history tables.
