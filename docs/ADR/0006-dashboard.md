# 6. Dashboard

2026-12-29. Within the approved design.

- React, TypeScript and Vite, as specified. Plain CSS and native controls (`dialog`, `select`) instead of a component
  library: fewer packages, and the browser already gives keyboard and screen reader support.
- nginx serves the screens and passes `/api` on, so the browser uses one address and the API needs no CORS.
- The sign-in token is kept in the browser tab only. Live progress is read with `fetch`, because `EventSource` cannot send
  the token in a header.
- Types are generated from the API description in `frontend/openapi.json`. A backend test fails if that file is old.
- Added routes the specification does not list, because the screens need them: `GET /campaigns/{id}`, `/executions`,
  `/customer-profiles`, `/capability-versions`, `/scoring-configs`, `/settings` and `/knowledge/documents/{id}`.
- Not built: `POST /opportunities/{id}/rescore`, and the date filters of `/signals` and `/analytics`. No screen uses them.
