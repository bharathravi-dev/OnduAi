"""Ollama, Hugging Face, OpenAI and other servers with the OpenAI format, as models for Google ADK."""

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.adk.models.anthropic_llm import function_declaration_to_tool_param
from google.genai import types
from pydantic import Field

from app.providers import wire
from app.providers.wire import Call, Message, ModelProblem, Reply, Tool

LOCAL_OUTPUT = 4_096  # tokens; the longest correct answers are far shorter
SECONDS = 3_600  # the agent's own time limit ends a call earlier


class OpenModel(BaseLlm):
    settings: Any = Field(exclude=True, repr=False)  # a Settings; it was checked when it was made
    wants_schema: bool = False  # the runtime then says which shape the answer must have
    can_force_tools: bool = True  # after an answer without any look-up, the runtime asks for a tool call

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        config = llm_request.config
        messages, tools = _messages(llm_request), _tools(config)
        limit, schema = config.max_output_tokens or 8_192, config.response_json_schema if self.wants_schema else None
        must_call = bool(tools) and _must_call(config)
        async with httpx.AsyncClient(**wire.options(self.settings, SECONDS)) as client:
            if must_call and self.settings.model_provider == "ollama":
                # Ollama cannot be told to use a tool. It can be told to write only the shape of a call.
                reply = wire.as_call(await self._ask(client, messages, [], limit, wire.call_schema(tools)))
            else:
                reply = await self._ask(client, messages, tools, limit, None if tools else schema, must_call)
            if schema and tools and not reply.calls and not _is_json(reply.text):
                # A small model often explains its answer. Asked again, it can only write the right shape.
                again = await self._ask(client, messages, [], limit, schema)
                reply = Reply(
                    again.text,
                    [],
                    reply.tokens_in + again.tokens_in,
                    reply.tokens_out + again.tokens_out,
                    again.cut_off,
                )
        yield _response(reply)

    async def _ask(
        self,
        client: httpx.AsyncClient,
        messages: list[Message],
        tools: list[Tool],
        limit: int,
        schema: dict[str, Any] | None,
        must_call: bool = False,
    ) -> Reply:
        path, body = wire.request(self.settings, messages, tools, limit, schema, must_call)
        if self.settings.model_provider == "ollama":
            body["options"]["num_predict"] = self._room(body, limit)
        try:
            response = await client.post(path, json=body)
        except httpx.HTTPError as error:
            raise wire.unreachable(self.settings, error) from None
        return wire.read(self.settings, response)

    def _room(self, body: dict[str, Any], limit: int) -> int:
        """Ollama drops the start of a conversation that is too long, and the rules are at the start. Stop instead."""
        context = self.settings.model_context_tokens
        used = len(json.dumps([body["messages"], body.get("tools"), body.get("format")], ensure_ascii=False)) // 4
        if context - used < 1_000:
            message = f"The text is too long for a context of {context} tokens. An admin can raise it in Settings"
            raise ModelProblem("BUDGET_EXCEEDED", message)
        return min(limit, LOCAL_OUTPUT, context - used)


def _must_call(config: types.GenerateContentConfig) -> bool:
    rule = config.tool_config.function_calling_config if config.tool_config else None
    return bool(rule and rule.mode == types.FunctionCallingConfigMode.ANY)


def _is_json(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _messages(request: LlmRequest) -> list[Message]:
    found = []
    system = request.config.system_instruction
    if system:
        found.append(Message("system", system if isinstance(system, str) else str(system)))
    for content in request.contents:
        parts = content.parts or []
        text = "".join(p.text for p in parts if p.text and not p.thought)
        calls = [_call(p.function_call) for p in parts if p.function_call]
        for part in parts:
            if done := part.function_response:
                answer = json.dumps(done.response or {}, ensure_ascii=False)
                found.append(Message("tool", answer, answers=Call(done.id or "", done.name or "", {})))
        if text or calls:
            found.append(Message("assistant" if content.role == "model" else "user", text, calls))
    return found


def _call(call: types.FunctionCall) -> Call:
    return Call(call.id or "", call.name or "", dict(call.args or {}))


def _tools(config: types.GenerateContentConfig) -> list[Tool]:
    found = []
    for tool in config.tools or []:
        for declared in getattr(tool, "function_declarations", None) or []:
            made: Any = function_declaration_to_tool_param(declared)
            found.append(Tool(made["name"], made["description"], made["input_schema"]))
    return found


def _response(reply: Reply) -> LlmResponse:
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=reply.tokens_in,
        candidates_token_count=reply.tokens_out,
        total_token_count=reply.tokens_in + reply.tokens_out,
    )
    parts = [types.Part(text=reply.text)] if reply.text or not reply.calls else []
    parts += [types.Part(function_call=types.FunctionCall(id=c.id, name=c.name, args=c.args)) for c in reply.calls]
    return LlmResponse(content=types.Content(role="model", parts=parts), usage_metadata=usage)
