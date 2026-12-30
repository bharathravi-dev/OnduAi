"""Settings from the environment. Unsafe production settings stop the application at startup."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_PROVIDERS = frozenset({"ollama", "local-server"})  # they run on a machine of ours and cost nothing per token
WEAK = ("change_me", "changeme", "password", "local-only")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    app_env: Literal["local", "test", "production"] = "local"
    data_mode: Literal["fixture", "live"] = "fixture"
    live_data_enabled: bool = False
    external_outreach_enabled: Literal[False] = False  # the application never sends messages

    database_url: SecretStr
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    qdrant_url: str = "http://localhost:6333"

    auth_mode: Literal["fixture", "oidc"] = "fixture"
    fixture_auth_secret: SecretStr | None = None
    local_live_sign_in: bool = False  # lets the demo sign-in open live data, on one person's own computer only
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None

    model_provider: str = "fixture"
    model_id: str = "fixture"
    model_base_url: str = ""  # only for the local providers
    model_context_tokens: int = Field(16_384, ge=4_096, le=262_144)  # Ollama's own default is too short for agents
    model_settings_id: str | None = None  # the saved choice these values come from; None: from the environment
    local_model_url: str = "http://host.docker.internal:11434"  # Ollama on this computer, seen from a container
    local_model_hosts: str = "host.docker.internal,localhost,127.0.0.1,ollama"  # where a local model may be
    search_model_id: str = "claude-opus-5-6"  # searches the internet when the agents use another provider
    search_input_usd_per_million: float = Field(4, ge=0)
    search_output_usd_per_million: float = Field(20, ge=0)
    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    huggingface_api_key: SecretStr | None = None
    key_encryption_secret: SecretStr | None = None  # locks the keys that an admin saves in the app
    embedding_model: str = "BAAI/bge-small-en-v1.5"  # runs on this machine; no document text leaves it
    embedding_dimension: int = Field(384, gt=0)
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    model_cache_dir: str = ".models"
    file_dir: str = ".files"
    plugin_dir: str = "../plugins"

    traces_endpoint: str = ""  # an OpenTelemetry collector, such as http://jaeger:4318. Empty: no traces
    traces_headers: SecretStr | None = None  # name=value,name=value, if the collector wants a sign-in

    max_companies: int = Field(20, ge=1, le=100)
    max_parallel_companies: int = Field(5, ge=1, le=20)
    max_run_tool_calls: int = Field(200, ge=0)
    max_task_tool_calls: int = Field(15, ge=0)
    max_run_seconds: int = Field(900, ge=1)
    max_run_cost_usd: float = Field(0, ge=0)
    max_run_tokens: int = Field(500_000, ge=0)
    max_output_tokens: int = Field(8_192, ge=256)
    max_agent_seconds: int = Field(120, ge=1)
    local_agent_seconds: int = Field(900, ge=1)  # a model on a laptop is slow, and its time is free
    local_run_seconds: int = Field(7_200, ge=1)
    local_run_tokens: int = Field(3_000_000, ge=0)
    model_input_usd_per_million: float = Field(0, ge=0)  # the provider's price, used to stop a run at its budget
    model_output_usd_per_million: float = Field(0, ge=0)
    worker_runs: int = Field(2, ge=1, le=10)
    fetch_allowed_domains: str = ""  # comma-separated: more sites agents may read in live mode, besides those found

    @property
    def allowed_domains(self) -> frozenset[str]:
        return frozenset(d.strip().lower() for d in self.fetch_allowed_domains.split(",") if d.strip())

    @property
    def demo_prefix(self) -> str:
        """Live data has its own local organisation, so it never mixes with the invented companies."""
        return "local-live" if self.data_mode == "live" else "demo"

    @property
    def is_local_model(self) -> bool:
        return self.model_provider in LOCAL_PROVIDERS

    @property
    def agent_seconds(self) -> int:
        return max(self.max_agent_seconds, self.local_agent_seconds) if self.is_local_model else self.max_agent_seconds

    @property
    def run_seconds(self) -> int:
        return max(self.max_run_seconds, self.local_run_seconds) if self.is_local_model else self.max_run_seconds

    @property
    def run_tokens(self) -> int:
        return max(self.max_run_tokens, self.local_run_tokens) if self.is_local_model else self.max_run_tokens

    @property
    def parallel_companies(self) -> int:
        return 1 if self.is_local_model else self.max_parallel_companies  # one model answers one question at a time

    @field_validator("*", mode="before")
    @classmethod
    def _empty_key_is_no_key(cls, value: object, info: ValidationInfo) -> object:
        return None if value == "" and str(info.field_name).endswith(("_api_key", "encryption_secret")) else value

    @model_validator(mode="after")
    def _safe(self) -> "Settings":
        problems = []
        if self.auth_mode == "fixture":
            secret = self.fixture_auth_secret
            if secret is None or len(secret.get_secret_value()) < 32:
                problems.append("FIXTURE_AUTH_SECRET needs at least 32 characters")
            if self.data_mode == "live" and not (self.local_live_sign_in and self.app_env == "local"):
                problems.append("live data cannot use fixture sign-in")
        elif not (self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url):
            problems.append("OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URL are required")
        elif not self.oidc_jwks_url.startswith("https://"):
            problems.append("OIDC_JWKS_URL must use https")
        if self.key_encryption_secret and len(self.key_encryption_secret.get_secret_value()) < 32:
            problems.append("KEY_ENCRYPTION_SECRET needs at least 32 characters")
        if self.model_provider != "fixture" and not self.is_local_model:
            if self.max_run_cost_usd <= 0:
                problems.append("a real model needs MAX_RUN_COST_USD above 0")
            if not (self.model_input_usd_per_million and self.model_output_usd_per_million):
                problems.append("a real model needs its MODEL_INPUT_ and MODEL_OUTPUT_USD_PER_MILLION prices")
        if self.data_mode == "live" and not self.live_data_enabled:
            problems.append("live data needs LIVE_DATA_ENABLED=true")
            # The model, its key and the cost limit can also be chosen in the app. `not_ready` checks them per run.
        if self.app_env == "production":
            if self.auth_mode == "fixture":
                problems.append("production cannot use fixture sign-in")
            urls = (self.database_url.get_secret_value() + self.redis_url.get_secret_value()).lower()
            if any(word in urls for word in WEAK):
                problems.append("production cannot use a default password")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def not_ready(self) -> str | None:
        """Why no live run may start yet. Live data never goes with canned answers or without a cost limit."""
        if self.data_mode != "live":
            return None
        if "fixture" in (self.model_provider, self.model_id):
            return "Live search needs a real model. An admin can choose one in Settings"
        if self.anthropic_api_key is None:
            return "Live search needs a Claude API key, because Claude searches the internet. An admin can save one"
        if self.max_run_cost_usd <= 0:
            return "Live search needs a cost limit per run. An admin can set one in Settings"
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
