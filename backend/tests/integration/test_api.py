from datetime import timedelta

import jwt
import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import tables as t
from app.seed import fixed_id


def test_ready_reports_every_dependency(client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "checks": {"postgres": True, "redis": True, "qdrant": True}}


@pytest.mark.parametrize("role", ["ADMIN", "SALES", "VIEWER"])
def test_demo_sign_in_gives_the_role_stored_in_the_database(client, sign_in, role):
    me = client.get("/api/v1/me", headers=sign_in(role)).get_json()
    assert (me["role"], me["mode"], me["organisationId"]) == (role, "FIXTURE", str(fixed_id("org")))


def test_agent_list_and_filters(client, sign_in):
    headers = sign_in("VIEWER")
    page = client.get("/api/v1/agents", headers=headers).get_json()
    assert (page["total"], page["nextCursor"]) == (15, None)
    assert client.get("/api/v1/agents?priority=P0&enabled=true", headers=headers).get_json()["total"] == 8
    assert client.get("/api/v1/agents?priority=P9", headers=headers).status_code == 422
    assert all(a["does"] and a["when"] and a["bmad"]["useWhen"] for a in page["items"])
    assert (page["bmadOn"], len(page["builders"])) == (False, 6)


@pytest.mark.parametrize("header", [None, "Bearer", "Bearer nonsense", "Basic abc"])
def test_missing_or_bad_token_is_refused(client, header):
    response = client.get("/api/v1/me", headers={"Authorization": header} if header else {})
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "AUTH_REQUIRED"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_expired_forged_and_unsigned_tokens_are_refused(app, client):
    tokens = app.extensions["onduai"].tokens
    claims = {"sub": "demo|admin", "iss": "onduai-fixture", "aud": "onduai", "exp": 4102444800}
    bad = [
        tokens.issue_fixture_token("demo|admin", timedelta(seconds=-1)),
        jwt.encode(claims, "w" * 40, algorithm="HS256"),
        jwt.encode(claims, None, algorithm="none"),
        jwt.encode(claims | {"aud": "someone-else"}, "t" * 40, algorithm="HS256"),
    ]
    for token in bad:
        assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_unknown_and_deactivated_accounts_are_refused(app, client, owner_engine):
    tokens = app.extensions["onduai"].tokens

    def status(subject):
        header = {"Authorization": f"Bearer {tokens.issue_fixture_token(subject)}"}
        return client.get("/api/v1/me", headers=header).status_code

    assert status("nobody") == 403
    assert status("other|admin") == 200

    def set_active(value):
        with Session(owner_engine) as session, session.begin():
            session.execute(update(t.User).where(t.User.id == fixed_id("user:other")).values(active=value))

    set_active(False)
    try:
        assert status("other|admin") == 403
    finally:
        set_active(True)


def test_errors_share_one_format_and_hide_details(client, sign_in):
    for response, status in (
        (client.get("/api/v1/nothing"), 404),
        (client.post("/api/v1/auth/demo", json={"role": "ADMIN", "organisationId": "x"}), 422),
        (client.post("/api/v1/auth/demo", data="{", content_type="application/json"), 400),
    ):
        error = response.get_json()["error"]
        assert response.status_code == status, error
        assert set(error) == {"code", "message", "details", "traceId", "retryable"}
        assert error["traceId"] == response.headers["X-Trace-Id"]
        assert "Traceback" not in response.get_data(as_text=True)


def test_openapi_describes_the_routes(client):
    paths = client.get("/openapi/openapi.json").get_json()["paths"]
    assert {"/api/v1/agents", "/api/v1/me", "/api/v1/auth/demo", "/health/ready"} <= set(paths)
