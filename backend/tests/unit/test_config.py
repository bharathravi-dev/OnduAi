import pytest
from pydantic import ValidationError

from app.config import Settings

BASE = {"database_url": "postgresql+psycopg://app:s3cure-value@db/x", "fixture_auth_secret": "k" * 32}
OIDC = {
    "auth_mode": "oidc",
    "oidc_issuer": "https://id.invalid",
    "oidc_audience": "onduai",
    "oidc_jwks_url": "https://id.invalid/jwks",
}

LIVE = {
    "data_mode": "live",
    "live_data_enabled": True,
    "local_live_sign_in": True,
    "model_provider": "claude",
    "model_id": "claude-opus-5-6",
    "model_input_usd_per_million": 4,
    "model_output_usd_per_million": 20,
    "max_run_cost_usd": 1,
}


def test_live_data_opens_locally_only_with_every_switch_on():
    assert Settings(**BASE, **LIVE).demo_prefix == "local-live"
    assert Settings(**BASE).demo_prefix == "demo"


def test_local_fixture_and_production_oidc_start():
    assert Settings(**BASE).data_mode == "fixture"
    assert Settings(**BASE, **OIDC, app_env="production").auth_mode == "oidc"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"app_env": "production"}, "fixture sign-in"),
        ({"fixture_auth_secret": "short"}, "32 characters"),
        ({"fixture_auth_secret": None}, "32 characters"),
        ({"auth_mode": "oidc"}, "required"),
        (OIDC | {"oidc_jwks_url": "http://id.invalid/jwks"}, "https"),
        (OIDC | {"app_env": "production", "database_url": "postgresql://a:CHANGE_ME@db/x"}, "default password"),
        (OIDC | {"data_mode": "live"}, "LIVE_DATA_ENABLED"),
        ({"data_mode": "live", "local_live_sign_in": False}, "fixture sign-in"),
        ({"data_mode": "live", "local_live_sign_in": True, "app_env": "test"}, "fixture sign-in"),
        ({"local_live_sign_in": True, "app_env": "production"}, "production cannot use fixture"),
        ({"key_encryption_secret": "short"}, "KEY_ENCRYPTION_SECRET"),
        ({"model_provider": "gemini"}, "MAX_RUN_COST_USD"),
        ({"model_provider": "gemini", "max_run_cost_usd": 1}, "PER_MILLION"),
        ({"external_outreach_enabled": True}, "Input should be False"),
    ],
)
def test_unsafe_settings_stop_startup(change, message):
    with pytest.raises(ValidationError, match=message):
        Settings(**(BASE | change))


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"model_provider": "fixture", "model_id": "fixture"}, "real model"),
        ({"anthropic_api_key": None}, "Claude API key"),
        ({"max_run_cost_usd": 0, "model_provider": "ollama"}, "cost limit"),
        ({"model_provider": "ollama", "model_id": "qwen3:8b"}, None),
        ({}, None),
    ],
)
def test_no_live_run_without_a_real_model_a_search_key_and_a_limit(change, problem):
    found = Settings(**BASE | LIVE | {"anthropic_api_key": "sk-test"} | change).not_ready()
    assert (found is None) if problem is None else (problem in found)


def test_an_empty_key_in_the_environment_is_no_key():
    assert Settings(**BASE, openai_api_key="", key_encryption_secret="").openai_api_key is None


def test_a_local_model_is_free_and_gets_more_time_for_one_company_at_a_time():
    local = Settings(**BASE, model_provider="ollama", model_id="qwen3:8b")
    assert (local.agent_seconds, local.run_seconds, local.parallel_companies) == (900, 7200, 1)
    assert (Settings(**BASE).agent_seconds, Settings(**BASE).parallel_companies) == (120, 5)
