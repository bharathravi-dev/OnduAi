"""The connection test: does the server answer, does it have the model, and can the model call a tool.

An agent cannot work without tool calls, so a model that only writes text fails the test.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings
from app.providers import wire
from app.providers.wire import Message, ModelProblem, Tool

SECONDS = 150  # a local model may have to be loaded first
WORD = "ready"
TOOL = Tool(
    "report_status",
    "Report whether you can work.",
    {"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"]},
)
ASK = f"Call the tool report_status with the status {WORD}. Do not write anything else."


@dataclass
class Result:
    checks: list[tuple[str, bool, str]] = field(default_factory=list)  # name, passed, detail
    models: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(ok for _, ok, _ in self.checks)


def probe(settings: Settings) -> Result:
    """With an empty model_id it only lists the models."""
    if settings.model_provider == "fixture":
        return Result([("The sample answers are ready", True, "")])
    result = Result()
    listed, called = {"claude": (_claude_models, _claude_call), "gemini": (_gemini_models, _gemini_call)}.get(
        settings.model_provider, (_models, _tool_call)
    )
    found = _try(result, "The server answers", lambda: listed(settings))
    if found is None:
        return result
    result.models = sorted(set(found))
    result.checks[-1] = ("The server answers", True, f"Models: {len(result.models)}")
    if not settings.model_id:
        return result
    installed = {settings.model_id, f"{settings.model_id}:latest"} & set(result.models)
    if settings.model_provider == "ollama" and not installed:
        result.checks.append(("The model is installed", False, f"Download it first: ollama pull {settings.model_id}"))
        return result
    name = "The model can call a tool"
    said = _try(result, name, lambda: called(settings))
    if said is not None and said != WORD:
        result.checks[-1] = (name, False, "It answered with text, so the agents cannot use it. Choose another model")
    return result


def _try(result: Result, name: str, work: Callable[[], Any]) -> Any:
    try:
        value = work()
    except ModelProblem as problem:
        result.checks.append((name, False, problem.message))
        return None
    result.checks.append((name, True, ""))
    return value


def _send(settings: Settings, method: str, path: str, body: Any = None, **changes: Any) -> httpx.Response:
    options = wire.options(settings, SECONDS) | changes
    try:
        with httpx.Client(**options) as client:
            response = client.request(method, path, json=body)
    except httpx.HTTPError as error:
        raise wire.unreachable(settings, error) from None
    wire.check_status(settings, response)
    return response


def _names(response: httpx.Response, key: str, name: str) -> list[str]:
    try:
        return [str(m[name]) for m in response.json()[key] or []]
    except (ValueError, KeyError, TypeError):
        raise ModelProblem("TRANSIENT_PROVIDER", "The server answered, but it is not a model server") from None


def _models(settings: Settings) -> list[str]:
    if settings.model_provider == "ollama":
        return _names(_send(settings, "GET", "/api/tags"), "models", "name")
    return _names(_send(settings, "GET", "/models"), "data", "id")


def _tool_call(settings: Settings) -> str:
    path, body = wire.request(settings, [Message("user", ASK)], [TOOL], 1_000, None)
    reply = wire.read(settings, _send(settings, "POST", path, body))
    return _said([(c.name, c.args) for c in reply.calls])


def _said(calls: list[tuple[str, Any]]) -> str:
    args = next((a for name, a in calls if name == TOOL.name), None)
    return WORD if isinstance(args, dict) and args.get("status") else ""


# --- Claude, through Anthropic's own library -------------------------------------------------------


def _claude(settings: Settings, work: Callable[[Any], Any]) -> Any:
    import anthropic

    try:
        with anthropic.Anthropic(api_key=wire.key_of(settings), timeout=SECONDS, max_retries=1) as client:
            return work(client)
    except anthropic.APIStatusError as error:
        wire.check_status(settings, error.response)
        raise ModelProblem("TRANSIENT_PROVIDER", "Anthropic Claude had an error") from None
    except anthropic.APIError:
        raise ModelProblem("TRANSIENT_PROVIDER", "Anthropic Claude cannot be reached") from None


def _claude_models(settings: Settings) -> list[str]:
    return _claude(settings, lambda client: [m.id for m in client.models.list(limit=100).data])


def _claude_call(settings: Settings) -> str:
    tool = {"name": TOOL.name, "description": TOOL.description, "input_schema": TOOL.schema}
    reply = _claude(
        settings,
        lambda client: client.messages.create(
            model=settings.model_id, max_tokens=2_000, messages=[{"role": "user", "content": ASK}], tools=[tool]
        ),
    )
    return _said([(b.name, b.input) for b in reply.content if b.type == "tool_use"])


# --- Gemini ----------------------------------------------------------------------------------------


def _gemini(settings: Settings, method: str, path: str, body: Any = None) -> httpx.Response:
    where = {
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "headers": {"x-goog-api-key": wire.key_of(settings)},
    }
    return _send(settings, method, path, body, **where)


def _gemini_models(settings: Settings) -> list[str]:
    names = _names(_gemini(settings, "GET", "/models?pageSize=1000"), "models", "name")
    return [n.removeprefix("models/") for n in names]


def _gemini_call(settings: Settings) -> str:
    declared = {"name": TOOL.name, "description": TOOL.description, "parameters": TOOL.schema}
    body = {
        "contents": [{"role": "user", "parts": [{"text": ASK}]}],
        "tools": [{"functionDeclarations": [declared]}],
    }
    response = _gemini(settings, "POST", f"/models/{settings.model_id}:generateContent", body)
    try:
        parts = response.json()["candidates"][0]["content"]["parts"]
        return _said([(p["functionCall"]["name"], p["functionCall"].get("args")) for p in parts if "functionCall" in p])
    except (ValueError, KeyError, IndexError, TypeError):
        return ""
