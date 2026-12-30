"""What is sent to an open model, and how its answer is read."""

import json

import pytest

from app.agents.registry import all_agents
from app.config import Settings
from app.providers import wire
from app.providers.wire import Call, Message
from app.schemas.contracts import output_schema

BASE = Settings(database_url="x", fixture_auth_secret="k" * 32, model_provider="ollama", model_id="m")
CALL = Call("c1", "search_news", {"query": "x"})
TALK = [Message("user", "hi"), Message("assistant", "", [CALL]), Message("tool", "{}", answers=CALL)]


@pytest.mark.parametrize("agent", sorted(all_agents()))
def test_the_outline_keeps_every_field_and_no_length_limit(agent):
    schema = output_schema(agent)
    short = wire.outline(schema)
    assert set(short["properties"]) == set(schema["properties"]) and short["required"] == schema["required"]
    assert not {"minLength", "maxLength", "maxItems", "pattern"} & rules(short)


def rules(schema):
    if isinstance(schema, list):
        return set().union(*map(rules, schema), set())
    if not isinstance(schema, dict):
        return set()
    found = set(schema)
    for name, value in schema.items():
        inner = list(value.values()) if name in ("properties", "$defs") else value
        found |= rules(inner)
    return found


def test_tool_calls_and_answers_in_both_formats():
    _, ollama = wire.request(BASE, TALK, [], 100, None)
    assert ollama["messages"][1]["tool_calls"][0]["function"]["arguments"] == {"query": "x"}
    assert ollama["messages"][2]["tool_name"] == "search_news"
    other = BASE.model_copy(update={"model_provider": "openai"})
    _, common = wire.request(other, TALK, [], 100, None)
    assert json.loads(common["messages"][1]["tool_calls"][0]["function"]["arguments"]) == {"query": "x"}
    assert common["messages"][2]["tool_call_id"] == "c1" and common["max_completion_tokens"] == 100


def test_a_call_can_be_demanded_in_both_formats():
    lookup = wire.Tool("search_news", "", {"type": "object", "$defs": {"D": {"type": "string"}}, "properties": {}})
    shape = wire.call_schema([lookup])
    assert shape["$defs"] == {"D": {"type": "string"}} and "$defs" not in shape["anyOf"][0]["properties"]["arguments"]
    _, ollama = wire.request(BASE, TALK, [lookup], 100, shape)
    assert "format" in ollama and "tools" not in ollama  # Ollama refuses both together
    other = BASE.model_copy(update={"model_provider": "openai"})
    _, common = wire.request(other, TALK, [lookup], 100, None, must_call=True)
    assert common["tool_choice"] == "required"
    written = wire.as_call(wire.Reply('{"name": "search_news", "arguments": {"query": "x"}}', [], 1, 2, False))
    assert (written.calls[0].name, written.calls[0].args, written.text) == ("search_news", {"query": "x"}, "")
    odd = wire.Reply("Hello", [], 1, 2, False)
    assert wire.as_call(odd) is odd


@pytest.mark.parametrize(
    "text",
    ['{"a": 1}', '<think>hm</think>\n{"a": 1}', '```json\n{"a": 1}\n```', '<think>x</think>```\n{"a": 1}\n```'],
)
def test_thinking_and_code_fences_are_taken_off(text):
    assert json.loads(wire.plain(text)) == {"a": 1}
