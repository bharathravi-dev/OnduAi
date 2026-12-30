"""The two request formats of open models: Ollama's own, and the one OpenAI made common.

A conversation is a list of plain messages: {"role", "text", "calls": [Call], "call": Call for a tool's answer}.
Ollama gets its own format because only there the length of the context can be set for each request.
"""

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.providers.catalog import PROVIDERS

OUTLINE = frozenset(
    {"type", "items", "required", "enum", "const", "anyOf", "oneOf", "$ref", "additionalProperties", "format"}
)


class ModelProblem(Exception):
    """A failure in words a person can act on. `code` is one of the agent error codes."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.failure, self.message = code, message


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Message:
    role: str  # system, user, assistant or tool
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    answers: Call | None = None  # for role tool: the call it answers


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class Reply:
    text: str
    calls: list[Call]
    tokens_in: int
    tokens_out: int
    cut_off: bool


def base_url(settings: Settings) -> str:
    """The address to call. Only the local providers take one from an admin, and only on the allowed hosts."""
    provider = PROVIDERS[settings.model_provider]
    if not provider.local:
        return provider.base_url
    given = settings.model_base_url or (settings.local_model_url if provider.id == "ollama" else "")
    if problem := address_problem(given, settings):
        raise ModelProblem("VALIDATION_ERROR", problem)
    return given.rstrip("/").removesuffix("/v1") if provider.id == "ollama" else given.rstrip("/")


def address_problem(url: str, settings: Settings) -> str | None:
    try:
        parts = urlsplit(url)
        host, _port = parts.hostname, parts.port
    except ValueError:
        return "The address is not valid"
    if parts.scheme not in ("http", "https") or not host:
        return "Give an address such as http://host.docker.internal:1234/v1"
    if parts.username or parts.password or parts.query or parts.fragment:
        return "The address may not hold a name, a password or extra values"
    if not re.fullmatch(r"(/v\d+)?/?", parts.path):
        return "The address may only end in a version, such as /v1"
    allowed = [h.strip().lower() for h in settings.local_model_hosts.split(",") if h.strip()]
    if host.lower() not in allowed:
        return f"A local model can only be at: {', '.join(allowed)}. The server's LOCAL_MODEL_HOSTS sets this list"
    return None


def key_of(settings: Settings) -> str | None:
    """The key of the provider in use. A provider that needs one never runs without it."""
    provider = PROVIDERS[settings.model_provider]
    secret = getattr(settings, provider.key_field) if provider.key_field else None
    if secret is None and provider.needs_key:
        raise ModelProblem("AUTH_REQUIRED", f"No API key is saved for {provider.title}")
    return secret.get_secret_value() if secret else None


def options(settings: Settings, seconds: float) -> dict[str, Any]:
    """For the HTTP client. A local address never goes through a proxy, and no redirect is followed with a key."""
    key = key_of(settings)
    return {
        "base_url": base_url(settings),
        "headers": {"Authorization": f"Bearer {key}"} if key else {},
        "timeout": httpx.Timeout(seconds, connect=10),
        "trust_env": not PROVIDERS[settings.model_provider].local,
    }


def request(
    settings: Settings,
    messages: list[Message],
    tools: list[Tool],
    max_tokens: int,
    schema: dict[str, Any] | None,
    must_call: bool = False,
) -> tuple[str, dict[str, Any]]:
    """The path and the body. With a `schema`, Ollama can only write text of that shape."""
    offered = [
        {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
        for t in tools
    ]
    if settings.model_provider == "ollama":
        body: dict[str, Any] = {
            "model": settings.model_id,
            "messages": [_ollama(m) for m in messages],
            "stream": False,
            "think": False,  # thinking takes minutes on a laptop
            "keep_alive": "10m",
            "options": {"num_ctx": settings.model_context_tokens, "num_predict": max_tokens, "temperature": 0.2},
        }
        if schema:
            body["format"] = outline(schema)  # Ollama refuses this together with tools
        elif offered:
            body["tools"] = offered
        return "/api/chat", body
    limit = "max_completion_tokens" if settings.model_provider == "openai" else "max_tokens"
    body = {"model": settings.model_id, "messages": [_openai(m) for m in messages], limit: max_tokens}
    if offered:
        body["tools"] = offered
        if must_call:
            body["tool_choice"] = "required"
    return "/chat/completions", body


def call_schema(tools: list[Tool]) -> dict[str, Any]:
    """The shape of a call to one of these tools."""
    shapes, shared = [], {}
    for tool in tools:
        arguments = dict(tool.schema)
        shared.update(arguments.pop("$defs", {}))
        fields = {"name": {"type": "string", "enum": [tool.name]}, "arguments": arguments}
        shapes.append({"type": "object", "properties": fields, "required": list(fields)})
    return {"anyOf": shapes} | ({"$defs": shared} if shared else {})


def as_call(reply: Reply) -> Reply:
    """A call that was written as text, as a real call. Anything else stays what it is."""
    if reply.calls:
        return reply
    try:
        written = json.loads(reply.text)
        call = Call(uuid.uuid4().hex, str(written["name"]), dict(written["arguments"]))
    except (ValueError, KeyError, TypeError):
        return reply
    return Reply("", [call], reply.tokens_in, reply.tokens_out, reply.cut_off)


def outline(schema: Any) -> Any:
    """The fields, types, choices and formats (dates, ids) only. Ollama turns length limits and patterns into rules
    that can take it many minutes for a single word. The full contract is checked afterwards in any case."""
    if isinstance(schema, list):
        return [outline(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for name, value in schema.items():
        if name in ("properties", "$defs"):  # here the names are fields, not rules
            out[name] = {field: outline(inner) for field, inner in value.items()}
        elif name in OUTLINE:
            out[name] = outline(value)
    return out


def _ollama(m: Message) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.text}
    if m.calls:
        out["tool_calls"] = [{"function": {"name": c.name, "arguments": c.args}} for c in m.calls]
    if m.answers:
        out["tool_name"] = m.answers.name
    return out


def _openai(m: Message) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.text}
    if m.calls:
        out["content"] = m.text or None
        out["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args)}}
            for c in m.calls
        ]
    if m.answers:
        out["tool_call_id"] = m.answers.id
    return out


def read(settings: Settings, response: httpx.Response) -> Reply:
    check_status(settings, response)
    try:
        data = response.json()
        if settings.model_provider == "ollama":
            message, reason = data["message"], data.get("done_reason")
            used = (data.get("prompt_eval_count") or 0, data.get("eval_count") or 0)
        else:
            choice, usage = data["choices"][0], data.get("usage") or {}
            message, reason = choice["message"], choice.get("finish_reason")
            used = (usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)
        calls = [_call(c) for c in message.get("tool_calls") or []]
        text = message.get("content") or ""
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ModelProblem("TRANSIENT_PROVIDER", "The model server gave an answer that cannot be read") from None
    return Reply(plain(text), calls, *used, cut_off=reason == "length")


def _call(raw: dict[str, Any]) -> Call:
    function = raw["function"]
    args = function.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}  # the gateway refuses the call and tells the model what is missing
    return Call(raw.get("id") or uuid.uuid4().hex, str(function["name"]), args if isinstance(args, dict) else {})


def plain(text: str) -> str:
    """The answer without the model's thinking and without a code fence around it."""
    text = re.sub(r"^\s*<think>.*?</think>", "", text, count=1, flags=re.S).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n?```", text, flags=re.S)
    return fenced.group(1).strip() if fenced else text


def check_status(settings: Settings, response: httpx.Response) -> None:
    """The server's own text is never passed on, because it can repeat the request."""
    status, title = response.status_code, PROVIDERS[settings.model_provider].title
    if status < 300:
        return
    if status in (401, 403):
        raise ModelProblem("AUTH_REQUIRED", f"{title} refused the API key, or it may not use this model")
    if status == 402:
        raise ModelProblem("AUTH_REQUIRED", f"The credit at {title} is used up")
    if status == 404:
        raise ModelProblem("VALIDATION_ERROR", f"{title} does not have the model {settings.model_id}")
    if status == 429:
        raise ModelProblem("RATE_LIMIT", f"{title} is limiting requests, or the credit is used up")
    if status >= 500:
        raise ModelProblem("TRANSIENT_PROVIDER", f"{title} had an error ({status})")
    raise ModelProblem("VALIDATION_ERROR", f"{title} did not accept the request ({status}). Try another model")


def unreachable(settings: Settings, error: httpx.HTTPError) -> ModelProblem:
    provider = PROVIDERS[settings.model_provider]
    if isinstance(error, httpx.TimeoutException) and not isinstance(error, httpx.ConnectTimeout):
        return ModelProblem("TIMEOUT", "The model took too long to answer")
    hint = " Check that it is running on this computer" if provider.local else ""
    where = urlsplit(base_url(settings)).netloc
    return ModelProblem("TRANSIENT_PROVIDER", f"{provider.title} cannot be reached at {where}.{hint}")
