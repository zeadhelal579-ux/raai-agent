# Runs schema-constrained inference against an installed loopback Ollama model.
import json
import os
from collections.abc import Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from raai.config import ModelProfile
from raai.db import Problem
from raai.prompts import SYSTEM


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=1800)
    quote: str = Field(min_length=1, max_length=1400)
    evidence_id: str = Field(min_length=1, max_length=80)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[Claim] = Field(max_length=8)
    unknowns: list[str] = Field(max_length=12)


class Ollama:
    def __init__(self, profile: ModelProfile) -> None:
        self.profile = profile

    def identify(self) -> dict:
        if os.environ.get("RAAI_LIBRARY_ONLY") == "1":
            raise Problem("MODEL_UNAVAILABLE", "Restart the workspace with its local Ollama runtime.", 503)
        try:
            with httpx.Client(base_url=self.profile.runtime_base_url, timeout=4, trust_env=False) as client:
                tags = client.get("/api/tags").raise_for_status().json()["models"]
                version = client.get("/api/version").raise_for_status().json()["version"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise Problem(
                "MODEL_UNAVAILABLE", "Start the local Ollama runtime and try again.", 503
            ) from error
        model = next(
            (
                item
                for item in tags
                if str(item.get("name", "")).casefold() == self.profile.model_tag.casefold()
            ),
            None,
        )
        if model is None or not model.get("digest"):
            raise Problem("MODEL_MISSING", "Download the selected local model in Ollama and try again.", 503)
        digest = str(model["digest"]).removeprefix("sha256:")
        if self.profile.model_digest and self.profile.model_digest != digest:
            raise Problem(
                "MODEL_DIGEST_MISMATCH", "The installed model differs from the saved revision.", 409
            )
        return {
            "model_tag": self.profile.model_tag,
            "model_digest": digest,
            "runtime_version": version,
            "num_ctx": self.profile.context_tokens,
            "thinking_mode": self.profile.thinking_mode,
            "compute_mode": os.environ.get("RAAI_COMPUTE_MODE", "auto"),
        }

    def generate(self, prompt: str, cancel: Callable[[], None]) -> Draft:
        payload = {
            "model": self.profile.model_tag,
            "stream": True,
            "think": self.profile.thinking_mode,
            "format": Draft.model_json_schema(),
            "options": {"num_ctx": self.profile.context_tokens, "temperature": 0, "num_predict": 900},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        }
        try:
            fragments = []
            complete = False
            with httpx.Client(
                base_url=self.profile.runtime_base_url,
                trust_env=False,
                timeout=httpx.Timeout(self.profile.model_timeout_seconds, connect=4),
            ) as client:
                with client.stream("POST", "/api/chat", json=payload) as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        cancel()
                        data = json.loads(line)
                        if data.get("error"):
                            raise Problem(
                                "MODEL_INFERENCE_FAILED", "Ollama could not generate a response.", 503
                            )
                        fragments.append(data.get("message", {}).get("content", ""))
                        if data.get("done"):
                            complete = data.get("done_reason") != "length"
                            break
            if not complete:
                raise Problem(
                    "MODEL_OUTPUT_INCOMPLETE", "Model response was incomplete. Try a smaller task.", 503
                )
            return Draft.model_validate_json("".join(fragments))
        except httpx.TimeoutException as error:
            raise Problem("MODEL_TIMEOUT", "The local model timed out.", 503) from error
        except httpx.HTTPStatusError as error:
            if error.response.status_code >= 500:
                raise Problem(
                    "MODEL_RUNTIME_FAILED",
                    "Ollama could not load or run the model. Check its local log.",
                    503,
                ) from error
            raise Problem(
                "MODEL_REQUEST_REJECTED", "Ollama rejected the configured model request.", 503
            ) from error
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise Problem(
                "MODEL_OUTPUT_INVALID", "The model did not return a usable structured response.", 503
            ) from error
