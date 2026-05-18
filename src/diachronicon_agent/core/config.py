from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIGS = PROJECT_ROOT / "configs"
DEFAULT_PROMPTS = PROJECT_ROOT / "prompts"
DEFAULT_TEMPLATES = PROJECT_ROOT / "templates"
DEFAULT_RUNS = PROJECT_ROOT / "runs"

Service = Literal["anthropic", "google", "openai"]
StepName = Literal[
    "step1_query_planner",
    "step3_stage_analysis",
    "step5_consolidation",
    "step6_pinning",
]


class ModelSpec(BaseModel):
    """One model alias declared in ``configs/models.toml``.

    ``extra`` is a free-form dict of keyword arguments forwarded straight to the
    provider's ``ModelSettings`` (``AnthropicModelSettings`` /
    ``GoogleModelSettings`` / ``OpenAIChatModelSettings``). That is where users
    set things like ``anthropic_thinking``, ``google_thinking_config``,
    ``openai_reasoning_effort``, ``extra_body``, ``temperature`` …"""

    service: Service
    api_key_env: str
    model: str
    base_url: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class ModelsConfig(BaseModel):
    models: dict[str, ModelSpec] = Field(default_factory=dict)
    assignments: dict[str, str] = Field(
        default_factory=dict,
        description="Per-step aliases; the special key 'default' is the fallback.",
    )

    def resolve(self, step: StepName) -> ModelSpec:
        alias = self.assignments.get(step) or self.assignments.get("default")
        if not alias:
            raise ValueError(
                f"No model is configured for {step!r} and no default is set. "
                "Edit configs/models.toml to add an [assignments] entry."
            )
        if alias not in self.models:
            raise ValueError(
                f"Model alias {alias!r} (used for {step!r}) is not declared "
                "in configs/models.toml under [models]."
            )
        return self.models[alias]


class CorporaConfig(BaseModel):
    allowed: list[str] = Field(default_factory=lambda: ["MAIN", "PANCHRON"])


class RetrievalConfig(BaseModel):
    max_examples_per_query: int = 800
    max_total_examples: int = 1500
    sampler_seed: int = 17


class FollowupsConfig(BaseModel):
    enabled: bool = True
    max_iterations: int = 1


class StagesConfig(BaseModel):
    min_examples_for_stage: int = 3
    gap_probe_threshold_years: int = 30


class PinningConfig(BaseModel):
    batched: bool = False


class PipelineConfig(BaseModel):
    corpora: CorporaConfig = Field(default_factory=CorporaConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    followups: FollowupsConfig = Field(default_factory=FollowupsConfig)
    stages: StagesConfig = Field(default_factory=StagesConfig)
    pinning: PinningConfig = Field(default_factory=PinningConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)

    mcp_url: str = Field(default="")
    rnc_api_token: str = Field(default="")

    prompts_dir: Path = Field(default=DEFAULT_PROMPTS)
    templates_dir: Path = Field(default=DEFAULT_TEMPLATES)
    runs_dir: Path = Field(default=DEFAULT_RUNS)
    configs_dir: Path = Field(default=DEFAULT_CONFIGS)

    @model_validator(mode="after")
    def _materialise_paths(self) -> "PipelineConfig":
        self.prompts_dir = Path(self.prompts_dir)
        self.templates_dir = Path(self.templates_dir)
        self.runs_dir = Path(self.runs_dir)
        self.configs_dir = Path(self.configs_dir)
        return self

    def get_api_key(self, spec: ModelSpec) -> str:
        key = os.environ.get(spec.api_key_env)
        if not key:
            raise RuntimeError(
                f"Environment variable {spec.api_key_env} is not set, but it is "
                f"required by model {spec.model!r}."
            )
        return key

    @classmethod
    def load(
        cls,
        *,
        configs_dir: Path | None = None,
        env_path: Path | None = None,
        dotenv_override: bool = False,
    ) -> "PipelineConfig":
        configs_dir = configs_dir or DEFAULT_CONFIGS
        if env_path is not None:
            load_dotenv(env_path, override=dotenv_override)
        else:
            load_dotenv(PROJECT_ROOT / ".env", override=dotenv_override)

        pipeline_raw = _read_toml(configs_dir / "pipeline.toml")
        models_raw = _read_toml(configs_dir / "models.toml")

        models_table = models_raw.get("models", {}) or {}
        models = {alias: ModelSpec(**body) for alias, body in models_table.items()}
        assignments = models_raw.get("assignments", {}) or {}

        cfg = cls(
            corpora=CorporaConfig(**(pipeline_raw.get("corpora", {}) or {})),
            retrieval=RetrievalConfig(**(pipeline_raw.get("retrieval", {}) or {})),
            followups=FollowupsConfig(**(pipeline_raw.get("followups", {}) or {})),
            stages=StagesConfig(**(pipeline_raw.get("stages", {}) or {})),
            pinning=PinningConfig(**(pipeline_raw.get("pinning", {}) or {})),
            models=ModelsConfig(models=models, assignments=assignments),
            mcp_url=os.environ.get("MCP_URL", ""),
            rnc_api_token=os.environ.get("RNC_API_TOKEN", ""),
            configs_dir=configs_dir,
        )
        return cfg


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)
