"""The model behind the agents. An admin chooses it in Settings, or MODEL_PROVIDER and MODEL_ID in the environment do.

To add a provider, describe it in `app/providers/catalog.py` and build it here.
"""

from collections.abc import AsyncGenerator, Callable

from google.adk.models import BaseLlm, LlmRequest, LlmResponse

from app.config import Settings
from app.providers.wire import ModelProblem, base_url, key_of


def _canned(settings: Settings) -> BaseLlm:
    from app.agents.canned import CannedModel

    return CannedModel(model="fixture")


def _gemini(settings: Settings) -> BaseLlm:
    from google.adk.models import Gemini

    return Gemini(model=settings.model_id, client_kwargs={"api_key": key_of(settings)})


def _claude(settings: Settings) -> BaseLlm:
    from anthropic import AsyncAnthropic
    from google.adk.models.anthropic_llm import AnthropicLlm

    client = AsyncAnthropic(api_key=key_of(settings))
    return AnthropicLlm(model=settings.model_id, max_tokens=settings.max_output_tokens, client=client)


def _open(settings: Settings) -> BaseLlm:
    from app.agents.open_models import OpenModel

    key_of(settings)
    base_url(settings)
    return OpenModel(model=settings.model_id, settings=settings, wants_schema=settings.model_provider == "ollama")


PROVIDERS: dict[str, Callable[[Settings], BaseLlm]] = {
    "fixture": _canned,
    "gemini": _gemini,
    "claude": _claude,
    "openai": _open,
    "huggingface": _open,
    "ollama": _open,
    "local-server": _open,
}


class Unusable(BaseLlm):
    """Stands in for a model that is not set up fully, so the run ends with the reason instead of not starting."""

    problem: ModelProblem

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        raise self.problem
        yield  # makes this a generator


def build_model(settings: Settings) -> BaseLlm:
    if settings.model_provider not in PROVIDERS:
        known = ", ".join(sorted(PROVIDERS))
        raise ValueError(f"unknown MODEL_PROVIDER {settings.model_provider}; use one of {known}")
    try:
        return PROVIDERS[settings.model_provider](settings)
    except ModelProblem as problem:
        return Unusable(model=settings.model_id, problem=problem)
