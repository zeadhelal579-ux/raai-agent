# Loads validated settings for the local API, worker and model runtime.
import os
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_FOLDERS = (
    "01-project-overview",
    "02-business-plan",
    "03-business-model",
    "04-market-research",
    "05-interviews",
    "06-surveys-validation",
    "07-financials",
    "08-technical-architecture",
    "09-ai-experiments",
    "10-presentations",
    "11-competitions-and-incubators",
    "12-meetings-and-decisions",
    "13-team-and-impact",
    "99-other",
)


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runtime_base_url: str = "http://127.0.0.1:11445"
    model_tag: str = Field(default="qwen3.5:9b-q4_K_M", max_length=120)
    model_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    context_tokens: int = Field(default=4096, ge=2048, le=32768)
    thinking_mode: bool = False
    model_timeout_seconds: int = Field(default=600, ge=5, le=1800)

    @field_validator("runtime_base_url")
    @classmethod
    def local_runtime(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme != "http"
            or url.hostname not in {"127.0.0.1", "::1"}
            or url.username is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or not url.port
        ):
            raise ValueError("Use a numeric loopback HTTP address and port")
        local_runtime = os.environ.get("RAAI_RUNTIME_URL")
        if local_runtime and value.rstrip("/") != local_runtime:
            raise ValueError("Use the Ollama instance launched for this workspace")
        return value.rstrip("/")

    @field_validator("model_tag")
    @classmethod
    def local_tag(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", value) or "cloud" in value.casefold():
            raise ValueError("Use an installed local model tag")
        return value


class Config(ModelProfile):
    workspace_root: Path = PROJECT / "RAAI_Files"
    api_port: int = Field(default=8765, ge=1024, le=65535)
    max_file_mib: int = Field(default=100, ge=1, le=1024)
    max_batch_mib: int = Field(default=1024, ge=1, le=4096)
    ui_language: str = Field(default="en", pattern="^(en|ar)$")
    output_language: str = Field(default="en", pattern="^(en|ar)$")
    ocr_language: str = Field(default="eng", pattern="^(eng|ara|eng[+]ara|ara[+]eng)$")

    def profile(self) -> ModelProfile:
        return ModelProfile.model_validate(self.model_dump(include=set(ModelProfile.model_fields)))


def load_config() -> Config:
    path = PROJECT / "config.toml"
    values = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if root := os.environ.get("RAAI_WORKSPACE"):
        values["workspace_root"] = root
    if port := os.environ.get("RAAI_PORT"):
        values["api_port"] = port
    workspace = Path(values.get("workspace_root", PROJECT / "RAAI_Files"))
    values["workspace_root"] = PROJECT / workspace
    if not values["workspace_root"].resolve().is_relative_to(PROJECT):
        raise ValueError("Workspace data must remain within the project directory.")
    if runtime := os.environ.get("RAAI_RUNTIME_URL"):
        values["runtime_base_url"] = runtime
    return Config.model_validate(values)
