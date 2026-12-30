"""The first step of the flow: search the internet for a business domain and show what was found.

No model decides here. Python writes the searches, the gateway makes them for AG-004 and keeps their sources.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.models import tables as t
from app.orchestration.run import AgentRun, RunFailed
from app.schemas.contracts import AgentError, AgentResponse, AgentStatus, Metrics
from app.services.find import Search, searches, sort_results

AGENT = "AG-004"


class FindRun(AgentRun):
    _nothing = "The internet search failed. Nothing was found."

    def _read(self, run: t.AgentExecution) -> None:
        self._data = run.snapshot["input"]
        self._as_of = datetime.fromisoformat(run.snapshot["asOf"])
        self._max_results = self._data["limit"]

    def _run(self) -> tuple[int, int]:
        planned = searches(self._data, self._as_of.year, self._tools)
        limit = min(self._deadline, datetime.now(UTC) + timedelta(seconds=self._settings.agent_seconds * 2))
        task = self._store.begin(AGENT, "", self._data, limit)
        if task.status != "RUNNING":  # finished before a restart
            return int(task.output is None), 1
        request = self._request(task, self._data, limit)
        for search in planned:
            self._note(f"Searching: {search.text}")
        with ThreadPoolExecutor(len(planned), thread_name_prefix="search") as pool:
            replies = list(pool.map(lambda s: self._runtime.use_tool(request, s.tool, s.args), planned))
        self._store.check()
        found = [(s, self._items(s, r.data or [])) for s, r in zip(planned, replies, strict=True)]
        output = sort_results(found, self._data["limit"]) | {
            "searches": [
                {
                    "text": s.text,
                    "why": s.why,
                    "results": len(items),
                    "error": reply.error.message if reply.error else None,
                }
                for (s, items), reply in zip(found, replies, strict=True)
            ]
        }
        problem = next((r.error for r in replies if r.error), None)
        failed = all(r.error for r in replies)
        errors = [AgentError(code=problem.code, message=problem.message, retryable=False)] if failed and problem else []
        response = AgentResponse(
            request_id=request.request_id,
            execution_id=request.execution_id,
            task_id=task.id,
            agent_id=AGENT,
            status=AgentStatus.FAILED if failed else AgentStatus.COMPLETED,
            output=None if failed else output,
            evidence_ids=[],
            confidence=None,
            warnings=[],
            errors=errors,
            metrics=Metrics(
                execution_time_ms=0,
                input_tokens=0,
                output_tokens=0,
                tool_calls=len(planned),
                estimated_cost_usd=0,
            ),
            next_actions=[],
        )
        self._store.finish(task, response, None)
        if failed and problem:
            raise RunFailed(f"The internet search failed: {problem.message}")
        if not failed and problem:
            self._note(f"One search failed: {problem.message}")
        return 0, 1

    def _items(self, search: Search, data: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each result with what was stored about its page. A page that may not be used is not shown."""
        ids = [uuid.UUID(d["evidenceId"]) for d in data if d.get("evidenceId")]
        with self._store.reading() as session:
            rows = {
                str(e.id): e
                for e in session.scalars(
                    select(t.Evidence).where(t.Evidence.id.in_(ids), t.Evidence.permission_status == "ALLOWED")
                )
            }
            items = []
            for d in data:
                e = rows.get(d.get("evidenceId", ""))
                if e is None:
                    continue
                name = d.get("name") or d.get("organisation") or e.title.removeprefix("About ")
                items.append(
                    {
                        "name": name,
                        "site": e.publisher or "",
                        "kind": e.source_type,
                        "title": e.title,
                        "url": e.canonical_uri,
                        "text": e.excerpt[:400],
                        "publishedAt": e.published_at.isoformat() if e.published_at else None,
                        "evidenceId": str(e.id),
                        "industry": d.get("industry"),
                        "place": d.get("geography"),
                    }
                )
        return items
