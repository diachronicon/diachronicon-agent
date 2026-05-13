from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from diachronicon_agent.core.config import ModelSpec, PipelineConfig


# Generous default ceiling on assistant output so analysis steps with
# long-form Russian descriptions are not truncated. The model stops itself
# when it has nothing more to say; we only pay for what it actually emits.
# Overridable via `extra = { max_tokens = N }` on a model alias.
DEFAULT_MAX_TOKENS = 32000

# Prompt caching is left off by default for Anthropic. The
# ``anthropic_cache_instructions`` toggle pins a cache breakpoint at the
# end of the system prompt, but since each step uses a distinct system
# prompt the cache writes never get read back — so the project pays the
# +25% write premium for no benefit. Users that want explicit prompt
# caching can re-enable it through the model's ``extra`` table in
# configs/models.toml.
_ANTHROPIC_CACHE_DEFAULTS: dict[str, Any] = {}


@dataclass
class BuiltModel:
    model: Model
    settings: ModelSettings


def build_model(spec: ModelSpec, *, config: PipelineConfig) -> BuiltModel:
    """Build a Pydantic AI ``Model`` from a config alias.

    The factory wires sensible prompt-caching defaults for Anthropic (Google's
    Gemini caches prompts implicitly, and OpenAI-compatible endpoints cache
    automatically when the prompt prefix is byte-stable). Anything in the
    spec's ``extra`` table is forwarded to the provider's settings class
    verbatim, so callers can flip thinking, reasoning effort, temperature,
    extra_body, etc. without touching code."""
    api_key = config.get_api_key(spec)

    if spec.service == "anthropic":
        provider = AnthropicProvider(api_key=api_key)
        model: Model = AnthropicModel(spec.model, provider=provider)
        merged: dict[str, Any] = {
            "max_tokens": DEFAULT_MAX_TOKENS,
            **_ANTHROPIC_CACHE_DEFAULTS,
            **spec.extra,
        }
        settings: ModelSettings = AnthropicModelSettings(**merged)
    elif spec.service == "google":
        provider = GoogleProvider(api_key=api_key)
        model = GoogleModel(spec.model, provider=provider)
        merged = {"max_tokens": DEFAULT_MAX_TOKENS, **spec.extra}
        settings = GoogleModelSettings(**merged)
    elif spec.service == "openai":
        if spec.base_url:
            provider = OpenAIProvider(api_key=api_key, base_url=spec.base_url)
        else:
            provider = OpenAIProvider(api_key=api_key)
        model = OpenAIChatModel(spec.model, provider=provider)
        merged = {"max_tokens": DEFAULT_MAX_TOKENS, **spec.extra}
        settings = OpenAIChatModelSettings(**merged)
    else:
        raise ValueError(f"Unknown service: {spec.service!r}")

    return BuiltModel(model=model, settings=settings)
