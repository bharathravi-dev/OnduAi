# 2. Agent mode: Native or BMAD

2026-12-29. Accepted with the design.

A run records `agentMode`, either `NATIVE` or `BMAD`. It is an addition to the request envelope and a column on
`agent_executions`; `comparison_id` links two runs made for comparison. Agent input and output schemas do not change.
BMAD mode cannot run until the BMAD-format agent packs exist.
