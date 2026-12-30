"""What each provider is, what it needs and where its price list is."""

from dataclasses import dataclass, field

from app.config import LOCAL_PROVIDERS


@dataclass(frozen=True)
class Provider:
    id: str
    title: str
    about: str
    key_field: str | None = None  # the setting that holds its key
    key_page: str | None = None
    price_page: str | None = None
    base_url: str = ""
    needs_key: bool = True
    default_model: str = ""
    # USD per million tokens, input and output, checked on 29 December 2026. Others are typed in by the admin.
    prices: dict[str, tuple[float, float]] = field(default_factory=dict)

    @property
    def local(self) -> bool:
        return self.id in LOCAL_PROVIDERS


PROVIDERS = {
    p.id: p
    for p in (
        Provider(
            "fixture",
            "Sample answers",
            "Canned answers for the invented companies. No model runs, and it costs nothing.",
            needs_key=False,
            default_model="fixture",
        ),
        Provider(
            "ollama",
            "Local model with Ollama",
            "A model on your own computer. It needs no key, costs nothing per run, and no text leaves the computer. "
            "It is slower and makes more mistakes than a large model.",
            needs_key=False,
            default_model="qwen3:8b",
        ),
        Provider(
            "local-server",
            "Other local model server",
            "LM Studio, vLLM, llama.cpp or any other server on your own computer with an OpenAI-style address.",
            needs_key=False,
        ),
        Provider(
            "huggingface",
            "Hugging Face",
            "Open models that run at Hugging Face and its partners. Paid by use, with your Hugging Face token.",
            key_field="huggingface_api_key",
            key_page="https://huggingface.co/settings/tokens",
            price_page="https://huggingface.co/inference/models",
            base_url="https://router.huggingface.co/v1",
        ),
        Provider(
            "claude",
            "Anthropic Claude",
            "Claude models with an API key from the Claude Console. The same key can search the internet.",
            key_field="anthropic_api_key",
            key_page="https://platform.claude.com/settings/keys",
            price_page="https://platform.claude.com/docs/en/about-claude/pricing",
            default_model="claude-opus-5-6",
            prices={"claude-opus-5-6": (4, 20), "claude-sonnet-5-6": (2, 10)},
        ),
        Provider(
            "gemini",
            "Google Gemini",
            "Gemini models with an API key from Google AI Studio.",
            key_field="google_api_key",
            key_page="https://aistudio.google.com/apikey",
            price_page="https://ai.google.dev/gemini-api/docs/pricing",
        ),
        Provider(
            "openai",
            "OpenAI",
            "OpenAI models with an API key from the OpenAI platform.",
            key_field="openai_api_key",
            key_page="https://platform.openai.com/api-keys",
            price_page="https://openai.com/api/pricing/",
            base_url="https://api.openai.com/v1",
        ),
    )
}
