"""Choosing the AI model: locked keys, the connection test, and agents on a stand-in for a local model server."""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.agents.canned import CannedModel
from app.agents.models import build_model
from app.agents.open_models import OpenModel
from app.config import Settings
from app.db import tenant_session
from app.main import create_app
from app.models import tables as t
from app.providers import probe as probing
from app.providers import wire
from app.seed import fixed_id
from app.services import model_settings as service
from app.worker import Worker

KEY = "sk-secret-value-123456"
ORG = fixed_id("org")


class Server(BaseHTTPRequestHandler):
    """Speaks both formats. `answer` decides what the model says."""

    seen: list = []
    status = 200
    talks = False

    def do_GET(self):
        ollama = self.path == "/api/tags"
        self._send({"models": [{"name": "qwen3:8b"}]} if ollama else {"data": [{"id": "small"}, {"id": "large"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, dict(self.headers), body))
        name = body["tools"][0]["function"]["name"] if body.get("tools") else None
        args = {"status": "ready"}
        if self.path == "/api/chat":
            message = {"role": "assistant", "content": "Hello" if self.talks or not name else ""}
            if name and not self.talks:
                message["tool_calls"] = [{"function": {"name": name, "arguments": args}}]
            self._send({"message": message, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": 3})
        else:
            call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            self._send({"choices": [{"message": message, "finish_reason": "tool_calls"}], "usage": {}})

    def _send(self, data):
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def log_message(self, *_args):
        pass


@pytest.fixture
def server():
    kind = type("Fresh", (Server,), {"seen": []})
    running = ThreadingHTTPServer(("127.0.0.1", 0), kind)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    kind.url = f"http://127.0.0.1:{running.server_port}"
    yield kind
    running.shutdown()
    running.server_close()


@pytest.fixture
def local(settings, server, owner_engine):
    yield settings.model_copy(
        update={
            "local_model_url": server.url,
            "key_encryption_secret": Settings(
                database_url="x", fixture_auth_secret="k" * 32, key_encryption_secret="e" * 40
            ).key_encryption_secret,
        }
    )
    with Session(owner_engine) as session, session.begin():
        session.execute(delete(t.ModelSetting))
        session.execute(delete(t.ProviderKey))


@pytest.fixture
def client(owner_engine, local):
    return create_app(local).test_client()


def outcome(reply):
    assert reply.status_code == 200, reply.get_json()
    return {c["name"]: c["passed"] for c in reply.get_json()["checks"]}


def provider(settings, name):
    return next(p for p in settings["providers"] if p["id"] == name)


def test_only_an_admin_sees_or_changes_the_model(client, sign_in):
    for role in ("SALES", "VIEWER"):
        headers = sign_in(role)
        assert client.get("/api/v1/model-settings", headers=headers).status_code == 403
        assert client.post("/api/v1/model-settings", json={"provider": "fixture"}, headers=headers).status_code == 403
        assert client.put("/api/v1/model-settings/keys/openai", json={"key": KEY}, headers=headers).status_code == 403


def test_a_saved_key_is_locked_and_never_comes_back(client, get, sign_in, owner_engine, caplog):
    headers = sign_in("ADMIN")
    assert provider(get("/model-settings", "ADMIN"), "openai")["key"] == "MISSING"
    saved = client.put("/api/v1/model-settings/keys/openai", json={"key": f" {KEY} "}, headers=headers)
    assert provider(saved.get_json(), "openai")["key"] == "SAVED"
    assert KEY not in saved.text + json.dumps(get("/model-settings", "ADMIN")) + json.dumps(get("/settings", "ADMIN"))
    assert KEY not in caplog.text
    with Session(owner_engine) as session:
        row = session.scalars(select(t.ProviderKey)).one()
        assert KEY.encode() not in row.locked_key
        audit = session.scalars(select(t.AuditLog).where(t.AuditLog.action == "SAVE_PROVIDER_KEY")).all()
        assert audit and KEY not in json.dumps([a.details for a in audit])
    gone = client.delete("/api/v1/model-settings/keys/openai", headers=headers)
    assert provider(gone.get_json(), "openai")["key"] == "MISSING"
    assert client.delete("/api/v1/model-settings/keys/openai", headers=headers).status_code == 404


def test_a_refused_key_is_not_repeated_in_the_error(client, sign_in):
    bad = client.put("/api/v1/model-settings/keys/openai", json={"key": "sk with spaces"}, headers=sign_in("ADMIN"))
    assert bad.status_code == 422 and "sk with" not in bad.text
    assert (
        client.put("/api/v1/model-settings/keys/ollama", json={"key": KEY}, headers=sign_in("ADMIN")).status_code == 422
    )


def test_a_key_opens_only_with_the_same_secret_for_the_same_organisation(engine, local, client, sign_in):
    from app.db import tenant_session

    client.put("/api/v1/model-settings/keys/claude", json={"key": KEY}, headers=sign_in("ADMIN"))
    other = local.model_copy(update={"key_encryption_secret": local.fixture_auth_secret})
    with tenant_session(engine, ORG) as session:
        assert service.with_keys(session, local).anthropic_api_key.get_secret_value() == KEY
        assert service.with_keys(session, other).anthropic_api_key is None
    with tenant_session(engine, fixed_id("org:other")) as session:
        assert service.with_keys(session, local).anthropic_api_key is None
        session.execute(text("SELECT 1"))
    state = create_app(other).test_client().get("/api/v1/model-settings", headers=sign_in("ADMIN")).get_json()
    assert provider(state, "claude")["key"] == "UNREADABLE"


def test_keys_cannot_be_saved_without_the_servers_secret(settings, owner_engine, sign_in):
    bare = create_app(settings).test_client()
    assert bare.get("/api/v1/model-settings", headers=sign_in("ADMIN")).get_json()["canSaveKeys"] is False
    reply = bare.put("/api/v1/model-settings/keys/openai", json={"key": KEY}, headers=sign_in("ADMIN"))
    assert reply.status_code == 409 and "make setup" in reply.text


def test_ollama_is_listed_tested_and_chosen(client, post, get, server):
    listed = post("/model-settings/test", {"provider": "ollama"}, "ADMIN").get_json()
    assert listed["models"] == ["qwen3:8b"] and listed["passed"]
    missing = outcome(post("/model-settings/test", {"provider": "ollama", "modelId": "llama9"}, "ADMIN"))
    assert missing == {"The server answers": True, "The model is installed": False}
    done = post("/model-settings", {"provider": "ollama", "modelId": "qwen3:8b"}, "ADMIN").get_json()
    assert done["saved"] and done["settings"]["current"]["modelId"] == "qwen3:8b"
    assert server.seen[-1][2]["options"]["num_ctx"] == 16_384
    me = get("/me")
    assert me["model"] == {"title": "Local model with Ollama", "modelId": "qwen3:8b", "sample": False, "local": True}
    assert me["runLimits"]["maxSeconds"] == 7200
    back = post("/model-settings", {"provider": "fixture"}, "ADMIN").get_json()
    assert back["saved"] and get("/me")["model"]["sample"]


def test_a_model_that_cannot_call_tools_is_not_chosen(client, post, get, server):
    server.talks = True
    reply = post("/model-settings", {"provider": "ollama", "modelId": "qwen3:8b"}, "ADMIN").get_json()
    assert not reply["saved"] and "text" in reply["test"]["checks"][-1]["detail"]
    assert get("/me")["model"]["sample"]


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/v1",
        "http://postgres:5432",
        "https://example.com/v1",
        "http://user:pass@127.0.0.1/v1",
        "http://127.0.0.1/admin",
        "http://127.0.0.1@example.com/v1",
        "file:///etc/passwd",
        "http://[bad/v1",
    ],
)
def test_a_local_model_can_only_be_on_an_allowed_host(client, post, url):
    body = {"provider": "local-server", "modelId": "x", "baseUrl": url}
    assert post("/model-settings/test", body, "ADMIN").status_code == 422


def test_other_local_servers_use_the_common_format(client, post, server):
    body = {"provider": "local-server", "baseUrl": f"{server.url}/v1"}
    assert post("/model-settings/test", body, "ADMIN").get_json()["models"] == ["large", "small"]
    assert all(outcome(post("/model-settings/test", body | {"modelId": "small"}, "ADMIN")).values())
    path, headers, sent = server.seen[-1]
    assert path == "/v1/chat/completions" and "Authorization" not in headers and sent["max_tokens"]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({}, "both prices"),
        ({"inputUsdPerMillion": 1, "outputUsdPerMillion": 2}, "one run may cost"),
        ({"baseUrl": "http://127.0.0.1/v1"}, "fixed address"),
        ({"maxRunCostUsd": 1_000}, "Invalid"),
    ],
)
def test_a_paid_model_needs_its_prices_and_a_limit(client, post, change, words):
    reply = post("/model-settings", {"provider": "openai", "modelId": "gpt"} | change, "ADMIN")
    assert reply.status_code == 422 and words in reply.text


def test_a_provider_without_a_key_says_so(client, post):
    for name in ("openai", "huggingface", "claude", "gemini"):
        reply = post("/model-settings/test", {"provider": name, "modelId": "x"}, "ADMIN").get_json()
        assert not reply["passed"] and "No API key" in reply["checks"][0]["detail"]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "AUTH_REQUIRED"),
        (402, "AUTH_REQUIRED"),
        (404, "VALIDATION_ERROR"),
        (429, "RATE_LIMIT"),
        (500, "TRANSIENT_PROVIDER"),
    ],
)
def test_provider_errors_are_put_in_our_words(local, status, code):
    chosen = local.model_copy(update={"model_provider": "huggingface", "model_id": "m"})
    with pytest.raises(wire.ModelProblem) as caught:
        wire.read(chosen, httpx.Response(status, text=f"your key {KEY} is wrong"))
    assert caught.value.failure == code and KEY not in caught.value.message


def test_the_key_goes_only_to_the_providers_own_address(monkeypatch, local):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://elsewhere.example/"})

    real = httpx.Client
    monkeypatch.setattr(
        probing.httpx,
        "Client",
        lambda **o: real(transport=httpx.MockTransport(handler), **{k: v for k, v in o.items() if k != "trust_env"}),
    )
    chosen = local.model_copy(
        update={"model_provider": "huggingface", "model_id": "m", "huggingface_api_key": local.fixture_auth_secret}
    )
    assert not probing.probe(chosen).passed
    assert [r.url.host for r in seen] == ["router.huggingface.co"]
    assert seen[0].headers["Authorization"].startswith("Bearer ")


def test_a_model_that_answers_without_looking_is_made_to_look(
    client, post, get, local, engine, start, embedder, server
):
    """Seen with qwen3:8b: it said that there are no services, and then invented some, without calling a tool."""
    empty = {"capabilities": [], "gaps": ["No approved records found"]}
    lookup = {"name": "get_capability_profile", "arguments": {"capabilityVersionId": str(fixed_id("capabilities:1"))}}
    formats = []

    def answer(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, {}, body))
        shape, name = body.get("format"), next(iter(t["function"]["name"] for t in body.get("tools", [])), "")
        formats.append(bool(shape and "anyOf" in shape))
        message = {"role": "assistant", "content": json.dumps(lookup if formats[-1] else empty)}
        if name == "report_status":  # the test in Settings
            message = {"content": "", "tool_calls": [{"function": {"name": name, "arguments": {"status": "ready"}}}]}
        self._send({"message": message, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": 3})

    server.do_POST = answer
    post("/model-settings", {"provider": "ollama", "modelId": "qwen3:8b"}, "ADMIN")
    _campaign, run, _headers = start(limit=1)
    worker = Worker(engine, local)
    worker._index._embedder = embedder
    while not get(f"/executions/{run}")["finishedAt"]:
        assert worker.run_next()
    assert True in formats
    with tenant_session(engine, ORG) as session:
        used = session.scalars(
            select(t.AgentToolCall.tool_name)
            .join(t.AgentTask, t.AgentTask.id == t.AgentToolCall.task_id)
            .where(t.AgentTask.execution_id == uuid.UUID(run), t.AgentTask.agent_code == "AG-002")
        ).all()
    assert used and set(used) == {"get_capability_profile"}


def test_a_run_keeps_the_model_it_was_requested_with(client, post, get, local, engine, start, embedder, server):
    """The agents really talk to the stand-in server. Its answers are nonsense, so the run ends with a clear reason."""
    post("/model-settings", {"provider": "ollama", "modelId": "qwen3:8b"}, "ADMIN")
    _campaign, run, _headers = start(limit=1)
    post("/model-settings", {"provider": "fixture"}, "ADMIN")
    server.seen.clear()
    worker = Worker(engine, local)
    worker._index._embedder = embedder
    while not (state := get(f"/executions/{run}"))["finishedAt"]:
        assert worker.run_next()
    assert state["status"] == "FAILED"
    agents = [body for path, _headers, body in server.seen if path == "/api/chat"]
    assert agents and agents[0]["model"] == "qwen3:8b"
    assert any(b.get("format", {}).get("type") == "object" for b in agents)  # asked again in the right shape
    _campaign, second, _headers = start(limit=1)
    while not (state := get(f"/executions/{second}"))["finishedAt"]:
        assert worker.run_next()
    assert state["status"] == "COMPLETED"  # back on the sample answers


def test_live_searches_wait_until_the_model_is_ready(settings, owner_engine, client):
    live = settings.model_copy(update={"data_mode": "live", "model_provider": "fixture"})
    with pytest.raises(Exception, match="real model"):
        service.refuse_unready(live)


def test_every_provider_can_be_built(local):
    key = local.fixture_auth_secret
    keys = dict.fromkeys(("anthropic_api_key", "google_api_key", "openai_api_key", "huggingface_api_key"), key)
    for name in service.PROVIDERS:
        chosen = local.model_copy(
            update=keys | {"model_provider": name, "model_id": "m", "model_base_url": "http://localhost:1/v1"}
        )
        model = build_model(chosen)
        assert type(model).__name__ != "Unusable"
        if name in ("openai", "huggingface", "ollama", "local-server"):
            assert isinstance(model, OpenModel)
    assert isinstance(build_model(local), CannedModel)
    assert type(build_model(local.model_copy(update={"model_provider": "openai"}))).__name__ == "Unusable"
    assert uuid.UUID(str(ORG))
