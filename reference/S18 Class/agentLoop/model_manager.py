import os
import json
import yaml
from pathlib import Path
from typing import Any

import aiohttp
from dotenv import load_dotenv
from google import genai
from google.genai.errors import ServerError
from openai import AsyncOpenAI

try:
    from openai import APIConnectionError, APITimeoutError, RateLimitError
except ImportError:  # pragma: no cover
    APIConnectionError = Exception
    APITimeoutError = Exception
    RateLimitError = Exception

ROOT = Path(__file__).resolve().parent.parent

for _env in (
    ROOT.parent.parent.parent / ".env",
    ROOT.parent.parent / ".env",
    ROOT.parent / ".env",
    ROOT / ".env",
):
    if _env.is_file():
        load_dotenv(_env, override=True)
load_dotenv()

MODELS_JSON = ROOT / "config" / "models.json"
PROFILE_YAML = ROOT / "config" / "profiles.yaml"

_DEFAULT_FALLBACK_ORDER = ("cerebras", "openrouter", "longcat")


def _should_failover(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status in (401, 402, 403, 429, 500, 502, 503, 529)
    if isinstance(exc, (APIConnectionError, APITimeoutError)):
        return True
    if isinstance(exc, RateLimitError):
        return True
    err = str(exc).lower()
    return any(
        x in err
        for x in (
            "402",
            "429",
            "insufficient credits",
            "rate limit",
            "billing",
            "payment",
            "credit",
            "quota",
            "overloaded",
        )
    )


class ModelManager:
    """
    Text + multimodal generation. Supports:
    - openai_compatible (OpenRouter / Cerebras / Longcat) with failover
    - gemini (Google GenAI SDK)
    - ollama
    """

    def __init__(self, model_name: str | None = None):
        self.config = json.loads(MODELS_JSON.read_text())
        self.profile = yaml.safe_load(PROFILE_YAML.read_text())

        if model_name:
            self.text_model_key = model_name
        else:
            self.text_model_key = self.profile["llm"]["text_generation"]

        if self.text_model_key not in self.config["models"]:
            available_models = list(self.config["models"].keys())
            raise ValueError(
                f"Model '{self.text_model_key}' not found in models.json. Available: {available_models}"
            )

        self.model_info = self.config["models"][self.text_model_key]
        self.model_type = self.model_info["type"]
        self.client = None
        self._last_provider_used: str | None = None

        if self.model_type == "gemini":
            api_key = os.getenv("GEMINI_API_KEY")
            self.client = genai.Client(api_key=api_key)

    def _fallback_chain(self) -> list[str]:
        raw = (os.getenv("LLM_FALLBACK_ORDER") or "").strip()
        if raw:
            order = [p.strip() for p in raw.split(",") if p.strip()]
        else:
            order = list(_DEFAULT_FALLBACK_ORDER)
        primary = self.text_model_key
        seen: set[str] = set()
        chain: list[str] = []
        for key in [primary] + order:
            if key in seen:
                continue
            if key not in self.config["models"]:
                continue
            if self.config["models"][key].get("type") != "openai_compatible":
                continue
            seen.add(key)
            chain.append(key)
        return chain

    async def _call_openai_compatible(
        self, model_key: str, messages: list[dict[str, Any]], *, max_tokens: int = 1024
    ) -> str:
        info = self.config["models"][model_key]
        api_key = (os.getenv(info["api_key_env"]) or "").strip().strip('"').strip("'")
        if not api_key:
            raise RuntimeError(f"MISSING_KEY:{info['api_key_env']}")

        client_kw: dict[str, Any] = {
            "api_key": api_key,
            "base_url": info["base_url"].rstrip("/"),
        }
        headers = {k: v for k, v in (info.get("headers") or {}).items() if v}
        if headers:
            client_kw["default_headers"] = headers

        client = AsyncOpenAI(**client_kw)
        try:
            response = await client.chat.completions.create(
                model=info["model"],
                messages=messages,
                temperature=0.2,
                max_tokens=max_tokens,
            )
            return (response.choices[0].message.content or "").strip()
        finally:
            await client.close()

    def _truncate_prompt_for_context(self, prompt: str, *, max_chars: int = 12000) -> str:
        """
        Naive safety truncation to avoid `context_length_exceeded`.
        Keeps the beginning (instructions) and the end (question/context).
        """
        if len(prompt) <= max_chars:
            return prompt
        # Keep head + tail with a marker in between.
        # Head is instructions/system prompt; tail has user question + recent context.
        head_chars = min(8000, max_chars - 2000)
        tail_chars = max_chars - head_chars
        head = prompt[:head_chars]
        tail = prompt[-tail_chars:]
        return f"{head}\n\n[TRUNCATED]\n{tail}"

    async def _openai_compatible_generate(self, prompt: str) -> str:
        prompt_to_send = self._truncate_prompt_for_context(prompt)
        messages = [{"role": "user", "content": prompt_to_send}]
        chain = self._fallback_chain()
        if not chain:
            raise RuntimeError(
                "No openai_compatible providers configured. Check config/models.json and profiles.yaml."
            )

        last_error: Exception | None = None
        tried: list[str] = []

        for model_key in chain:
            env_name = self.config["models"][model_key]["api_key_env"]
            if not (os.getenv(env_name) or "").strip():
                print(f"[llm] skip {model_key}: {env_name} not set")
                continue

            try:
                text = await self._call_openai_compatible(model_key, messages, max_tokens=1024)
                if model_key != self.text_model_key and tried:
                    print(f"[llm] failover OK: using {model_key} (after: {', '.join(tried)})")
                self._last_provider_used = model_key
                return text
            except Exception as e:
                err = str(e).lower()
                # Retry once with more aggressive truncation if the context window was exceeded.
                if "context_length_exceeded" in err or "maximum context length" in err:
                    prompt2 = self._truncate_prompt_for_context(prompt, max_chars=9000)
                    messages2 = [{"role": "user", "content": prompt2}]
                    text = await self._call_openai_compatible(model_key, messages2, max_tokens=512)
                    self._last_provider_used = model_key
                    return text
                if isinstance(e, RuntimeError) and str(e).startswith("MISSING_KEY:"):
                    continue
                last_error = e
                tried.append(f"{model_key}: {e!s}")
                if not _should_failover(e):
                    raise
                print(f"[llm] {model_key} failed: {e!s} — trying next provider...")

        msg = (
            "All LLM providers failed or had no API key. "
            "Set OPENROUTER_API_KEY, CEREBRAS_API_KEY, and/or LONGCAT_API_KEY in .env. "
            f"Tried chain: {chain}. Details: {tried or last_error}"
        )
        raise RuntimeError(msg) from last_error

    async def _openai_compatible_generate_multimodal(self, contents: list) -> str:
        """contents: str and/or OpenAI-style dicts with type text | image_url."""
        content_parts: list[dict[str, Any]] = []
        for c in contents:
            if isinstance(c, str):
                content_parts.append({"type": "text", "text": c})
            elif isinstance(c, dict) and c.get("type") in ("text", "image_url"):
                content_parts.append(c)
            else:
                content_parts.append({"type": "text", "text": str(c)})

        messages: list[dict[str, Any]] = [{"role": "user", "content": content_parts}]
        chain = self._fallback_chain()
        last_error: Exception | None = None
        tried: list[str] = []

        for model_key in chain:
            env_name = self.config["models"][model_key]["api_key_env"]
            if not (os.getenv(env_name) or "").strip():
                print(f"[llm] skip {model_key}: {env_name} not set")
                continue
            try:
                text = await self._call_openai_compatible(model_key, messages)
                self._last_provider_used = model_key
                return text
            except Exception as e:
                if isinstance(e, RuntimeError) and str(e).startswith("MISSING_KEY:"):
                    continue
                last_error = e
                tried.append(f"{model_key}: {e!s}")
                if not _should_failover(e):
                    raise
                print(f"[llm] {model_key} failed: {e!s} — trying next provider...")

        raise RuntimeError(
            "Multimodal generation failed for all providers. "
            f"Details: {tried or last_error}"
        ) from last_error

    async def generate_text(self, prompt: str) -> str:
        if self.model_type == "openai_compatible":
            return await self._openai_compatible_generate(prompt)
        if self.model_type == "gemini":
            return await self._gemini_generate(prompt)
        if self.model_type == "ollama":
            return await self._ollama_generate(prompt)
        raise NotImplementedError(f"Unsupported model type: {self.model_type}")

    async def generate_content(self, contents: list) -> str:
        if self.model_type == "openai_compatible":
            return await self._openai_compatible_generate_multimodal(contents)
        if self.model_type == "gemini":
            return await self._gemini_generate_content(contents)
        if self.model_type == "ollama":
            text_content = ""
            for content in contents:
                if isinstance(content, str):
                    text_content += content
            return await self._ollama_generate(text_content)
        raise NotImplementedError(f"Unsupported model type: {self.model_type}")

    async def _gemini_generate(self, prompt: str) -> str:
        try:
            response = await self.client.aio.models.generate_content(
                model=self.model_info["model"],
                contents=prompt,
            )
            return response.text.strip()
        except ServerError as e:
            raise e
        except Exception as e:
            raise RuntimeError(f"Gemini generation failed: {str(e)}") from e

    async def _gemini_generate_content(self, contents: list) -> str:
        try:
            response = await self.client.aio.models.generate_content(
                model=self.model_info["model"],
                contents=contents,
            )
            return response.text.strip()
        except ServerError as e:
            raise e
        except Exception as e:
            raise RuntimeError(f"Gemini content generation failed: {str(e)}") from e

    async def _ollama_generate(self, prompt: str) -> str:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                self.model_info["url"]["generate"],
                json={
                    "model": self.model_info["model"],
                    "prompt": prompt,
                    "stream": False,
                },
            ) as response:
                response.raise_for_status()
                result = await response.json()
                return result["response"].strip()

    def _count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def _calculate_cost(self, prompt: str, response: str) -> float:
        return 0.0

    async def generate_text_with_usage(self, prompt: str):
        response = await self.generate_text(prompt)
        usage_metadata = {
            "cost": self._calculate_cost(prompt, response),
            "input_tokens": self._count_tokens(prompt),
            "output_tokens": self._count_tokens(response),
            "total_tokens": self._count_tokens(prompt) + self._count_tokens(response),
        }
        return response, usage_metadata
