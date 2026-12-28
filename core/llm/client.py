from __future__ import annotations

import os
import asyncio
import json
import traceback
from urllib.parse import urlparse
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx
import openai

from pydantic_ai import Agent, capture_run_messages
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded, UserError
from pydantic_ai.direct import model_request
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest as PaiModelRequest,
    ModelResponse as PaiModelResponse,
    SystemPromptPart,
    TextPart,
    UserPromptPart,
    BinaryContent,
    ImageUrl,
    ToolReturnPart,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.output import OutputSpec
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.usage import RequestUsage, UsageLimits

from .usage import UsageRecord, is_free, set_cost, valid_usd, weakest_source

REPORTED_USD = "reported_usd"

class _OpenAIChatModel(OpenAIChatModel):
    def _map_usage(self, response):
        raw = response.usage
        if raw is None:
            return RequestUsage()
        prompt = raw.prompt_tokens_details
        completion = raw.completion_tokens_details
        prompt_tokens = raw.prompt_tokens or 0
        details = completion.model_dump(exclude_none=True) if completion else {}
        reported = self._reported_usd(raw)
        if reported is not None:
            details[REPORTED_USD] = reported
        return RequestUsage(
            input_tokens=prompt_tokens,
            output_tokens=max(raw.completion_tokens or 0, (raw.total_tokens or 0) - prompt_tokens),
            cache_read_tokens=getattr(prompt, "cached_tokens", 0) or 0,
            input_audio_tokens=getattr(prompt, "audio_tokens", 0) or 0,
            output_audio_tokens=getattr(completion, "audio_tokens", 0) or 0,
            details=details,
        )

    @staticmethod
    def _reported_usd(raw):
        ticks = valid_usd(getattr(raw, "cost_in_usd_ticks", None))
        return None if ticks is None else ticks / 10 ** 10


class _OpenRouterModel(OpenRouterModel):
    _map_usage = _OpenAIChatModel._map_usage

    @staticmethod
    def _reported_usd(raw):
        cost = valid_usd(raw.cost)
        if cost is None or not raw.is_byok:
            return cost
        upstream = valid_usd(raw.cost_details.upstream_inference_cost) if raw.cost_details else None
        return None if upstream is None else cost + upstream


PROVIDER_ALIASES: Dict[str, str] = {
    "oai": "openai",
    "claude": "anthropic",
    "anth": "anthropic",
}

DEFAULT_PROVIDER = "xai"
DEFAULT_MAX_TOKENS = 3000
REASONING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
REASONING_CHECK_TIMEOUT = 60

DEFAULT_PROVIDERS: Dict[str, Any] = {
    "xai": {
        "name": "xAI Grok",
        "base_url": "https://api.x.ai/v1",
        "default_model": "grok-4-fast",
        "models": {
            "grok-4-fast": {},
            "grok-4.3": {},
        },
    },
    "openai": {
        "name": "OpenAI",
        "base_url": None,
        "default_model": "gpt-5.4-mini",
        "models": {
            "gpt-5.4-mini": {},
            "gpt-5.4": {},
        },
    },
    "anthropic": {
        "name": "Anthropic Claude",
        "api_type": "anthropic",
        "default_model": "claude-haiku-4-5",
        "models": {
            "claude-haiku-4-5": {},
            "claude-sonnet-5": {},
        },
    },
    "openrouter": {
        "name": "OpenRouter (free tier)",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "models": {
            "nvidia/nemotron-3-ultra-550b-a55b:free": {
                "vision": False, "max_completion_tokens": 8000},
            "google/gemma-4-31b-it:free": {},
            "minimax/minimax-m3.1-flash:free": {
                "max_completion_tokens": 8000},
            "nvidia/nemotron-3.5-super-vl:free": {
                "max_completion_tokens": 8000},
            "dots-studio/dots-3-note-preview:free": {
                "max_completion_tokens": 8000},
            "poolside/laguna-s-2.1:free": {
                "vision": False, "max_completion_tokens": 8000},
        },
    },
    "ollama": {
        "name": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "requires_api_key": False,
        "default_model": "qwen3.5:4b",
        "models": {
            "qwen3.5:4b": {"reasoning_effort": "none", "vision": True},
        },
    },
}


def set_all_providers(config, all_providers: Dict[str, Any]) -> None:
    config.set(None, "ai_providers", all_providers, scope="global")


@dataclass
class ProviderConfig:
    provider: str
    model: Optional[str]
    provider_info: Dict[str, Any]
    all_providers: Dict[str, Any]

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    usage: Optional[UsageRecord] = None
    raw: Any = None


class AgentRunLimitExceeded(UsageLimitExceeded):
    def __init__(self, completed_results):
        super().__init__("Agent run exceeded its usage limit.")
        self.completed_results = completed_results


class LLMClient:
    def __init__(self, config, logger=None, on_usage=None):
        self.config = config
        self.on_usage = on_usage
        self.logger = logger or _NullLogger()

    def get_all_providers(self) -> Dict[str, Any]:
        stored = self.config.get(None, "ai_providers", scope="global")
        if stored:
            return stored
        import copy
        return copy.deepcopy(DEFAULT_PROVIDERS)

    def set_all_providers(self, all_providers: Dict[str, Any]) -> None:
        set_all_providers(self.config, all_providers)

    def get_provider_config(self, ctx) -> ProviderConfig:
        config = self.config

        all_providers = self.get_all_providers()

        current_provider = config.get(ctx, "current_ai_provider") or DEFAULT_PROVIDER
        current_provider = PROVIDER_ALIASES.get(current_provider, current_provider)

        current_model = config.get(ctx, "current_ai_model") or None

        provider_info = all_providers.get(current_provider)
        if not provider_info:
            self.logger.warning(
                f"Provider {current_provider} not found in config, falling back to {DEFAULT_PROVIDER}"
            )
            current_provider = DEFAULT_PROVIDER
            provider_info = all_providers.get(DEFAULT_PROVIDER, {})

        if not current_model:
            current_model = provider_info.get("default_model")

        return ProviderConfig(
            provider=current_provider,
            model=current_model,
            provider_info=provider_info,
            all_providers=all_providers,
        )

    def _get_api_key(self, provider: str) -> Optional[str]:
        api_key_name = f"{provider.upper()}_API_KEY"
        return self.config.get(None, api_key_name, scope="global") or os.environ.get(api_key_name)

    def error_details(self, error: BaseException) -> str:
        return self._redact("".join(traceback.format_exception(error)).strip())

    def provider_message(self, error: BaseException) -> str:
        if not isinstance(error, ModelHTTPError):
            return self._redact(str(error)) or type(error).__name__
        if error.status_code == 401:
            return "The API key was rejected (HTTP 401)."
        body = error.body
        if isinstance(body, dict):
            body = body.get("error") or body.get("message") or body
        if isinstance(body, dict):
            body = body.get("message") or body
        return self._redact(f"{body or 'No details given.'} (HTTP {error.status_code})")

    def _redact(self, text: str) -> str:
        for provider in {DEFAULT_PROVIDER, *self.get_all_providers()}:
            key = (self._get_api_key(provider) or "").strip()
            if key:
                for written in (key, repr(key)[1:-1]):
                    text = text.replace(written, "[API key]")
        return text

    def _resolve_api_key(self, provider: str, provider_info: Dict[str, Any]) -> str:
        api_key = self._get_api_key(provider)
        if not api_key:
            if not provider_info.get("requires_api_key", True):
                api_key = "not-needed"
            else:
                raise ValueError(f"No API key found for provider {provider}")
        return api_key

    def _build_model(
        self,
        provider: str,
        model: str,
        provider_info: Dict[str, Any],
        api_key: str,
    ) -> Model:
        api_type = provider_info.get("api_type", "openai")

        if api_type == "anthropic":
            return AnthropicModel(model, provider=AnthropicProvider(api_key=api_key))

        base_url = provider_info.get("base_url")
        if provider == "openrouter":
            return _OpenRouterModel(model, provider=OpenRouterProvider(api_key=api_key))
        if provider == "ollama":
            return _OpenAIChatModel(
                model,
                provider=OllamaProvider(base_url=base_url, api_key=api_key),
                profile=OpenAIModelProfile(openai_chat_supports_max_completion_tokens=False),
            )

        if base_url:
            model_info = (provider_info.get("models", {}) or {}).get(model, {})
            if "max_completion_tokens" not in model_info:
                return _OpenAIChatModel(
                    model,
                    provider=OpenAIProvider(base_url=base_url, api_key=api_key),
                    profile=OpenAIModelProfile(openai_chat_supports_max_completion_tokens=False),
                )
            return _OpenAIChatModel(model, provider=OpenAIProvider(base_url=base_url, api_key=api_key))
        return _OpenAIChatModel(model, provider=OpenAIProvider(api_key=api_key))

    def _build_settings(
        self,
        provider: str,
        provider_info: Dict[str, Any],
        model: str,
        metadata: Optional[Dict],
    ) -> ModelSettings:
        api_type = provider_info.get("api_type", "openai")
        models_info = provider_info.get("models", {})
        model_info = models_info.get(model, {})

        max_tokens = model_info.get(
            "max_completion_tokens", model_info.get("max_tokens", DEFAULT_MAX_TOKENS)
        )
        settings: Dict[str, Any] = {"max_tokens": max_tokens}

        level = model_info.get("reasoning_effort")
        if level:
            if api_type == "anthropic":
                if level == "none":
                    settings["anthropic_thinking"] = {"type": "disabled"}
                else:
                    settings["anthropic_thinking"] = {"type": "adaptive"}
                    settings["anthropic_effort"] = level
            elif provider == "openrouter":
                settings["openrouter_reasoning"] = {"effort": level}
            else:
                settings["openai_reasoning_effort"] = level

        if api_type != "anthropic":
            if metadata is not None:
                settings["extra_body"] = {"metadata": metadata}
                settings["openai_store"] = True
                host = urlparse(provider_info.get("base_url") or "").hostname or ""
                if (host == "api.x.ai" or host.endswith(".api.x.ai")) and metadata.get("channel"):
                    settings["extra_headers"] = {
                        "x-grok-conv-id": f"literallybot:{metadata.get('guild', 'DM')}:{metadata['channel']}:{model}"
                    }

        return settings

    async def check_reasoning_level(self, provider: str, model: str, level: str) -> None:
        provider_info = self.get_all_providers()[provider]
        models = provider_info.get("models") or {}
        provider_info = {**provider_info, "models": {
            **models, model: {**(models.get(model) or {}), "reasoning_effort": level}}}
        pai_model = self._build_model(provider, model, provider_info,
                                      self._resolve_api_key(provider, provider_info))
        pai_model.client.max_retries = 0
        settings = self._build_settings(provider, provider_info, model, None)
        if provider == "openrouter":
            settings["openrouter_provider"] = {"require_parameters": True}
        tool = ToolDefinition(name="stay_quiet", description="End without a reply.",
                              parameters_json_schema={"type": "object", "properties": {}})

        async def request():
            async with pai_model:
                return await model_request(
                    pai_model, [PaiModelRequest(parts=[UserPromptPart(content="Reply with OK.")])],
                    model_settings=settings,
                    model_request_parameters=ModelRequestParameters(function_tools=[tool]),
                )

        try:
            response = await asyncio.wait_for(request(), REASONING_CHECK_TIMEOUT)
        except BaseException as error:
            self._log_unanswered(provider, model, error, None)
            if not isinstance(error, asyncio.TimeoutError):
                raise
            raise TimeoutError(f"No answer within {REASONING_CHECK_TIMEOUT} seconds.") from None
        usage = _usage_from_pai(response.usage, provider=provider, model=model,
                                model_info=_model_info(provider_info, model))
        self._log_usage(usage, None)
        if level == "none" and usage.reasoning_tokens:
            raise ValueError("The provider accepted 'none' but the model still used reasoning tokens.")

    async def chat(
        self,
        provider_config: ProviderConfig,
        messages: List[Dict],
        metadata: Optional[Dict] = None,
    ) -> LLMResponse:
        provider = provider_config.provider
        model = provider_config.model
        provider_info = provider_config.provider_info

        api_key = self._resolve_api_key(provider, provider_info)

        pai_model = self._build_model(provider, model, provider_info, api_key)
        settings = self._build_settings(provider, provider_info, model, metadata)
        if any(message.get("images") for message in messages):
            settings["openai_store"] = False

        async with pai_model:
            response = await model_request(
                pai_model,
                _to_pai_messages(messages),
                model_settings=settings,
            )

        text = "".join(
            part.content for part in response.parts if isinstance(part, TextPart)
        ).strip()
        usage = _usage_from_pai(response.usage, provider=provider, model=model,
                                model_info=_model_info(provider_info, model))

        self._log_usage(usage, metadata)
        return LLMResponse(text=text, provider=provider, model=model, usage=usage, raw=response)

    async def run_agent(
        self,
        provider_config: ProviderConfig,
        messages: List[Dict],
        tools: List[Tool],
        metadata: Optional[Dict] = None,
        user_prompt: Optional[str] = None,
        max_tool_calls: int = 8,
        *,
        output_type: OutputSpec[str] = str,
        max_retries: Optional[int] = None,
        on_usage=None,
    ) -> LLMResponse:
        provider = provider_config.provider
        model = provider_config.model
        provider_info = provider_config.provider_info

        api_key = self._resolve_api_key(provider, provider_info)

        pai_model = self._build_model(provider, model, provider_info, api_key)
        if max_retries is not None:
            if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
                raise ValueError("max_retries must be a nonnegative integer.")
            pai_model.client.max_retries = max_retries
        settings = self._build_settings(provider, provider_info, model, metadata)
        if any(message.get("images") for message in messages):
            settings["openai_store"] = False

        agent = Agent(model=pai_model, tools=tools, model_settings=settings,
                      output_type=output_type)
        records = []

        def settle(error=None):
            for message in transcript:
                if isinstance(message, PaiModelResponse) and message.run_id is not None:
                    records.append(self._log_usage(
                        _usage_from_pai(message.usage, provider=provider, model=model,
                                        model_info=_model_info(provider_info, model)), metadata))
            if error is not None and transcript and isinstance(transcript[-1], PaiModelRequest):
                records.append(self._log_unanswered(provider, model, error, metadata))
            for record in filter(None, records):
                if on_usage:
                    on_usage(record)

        with capture_run_messages() as transcript:
            try:
                async with pai_model:
                    result = await agent.run(
                        user_prompt,
                        message_history=_to_pai_messages(messages),
                        usage_limits=UsageLimits(request_limit=max_tool_calls + 2),
                    )
            except UsageLimitExceeded:
                settle()
                completed = [
                    {"tool": part.tool_name, "result": part.model_response_str()}
                    for message in transcript if isinstance(message, PaiModelRequest)
                    for part in message.parts if isinstance(part, ToolReturnPart)
                ]
                raise AgentRunLimitExceeded(completed) from None
            except BaseException as error:
                settle(error)
                raise
            settle()

        usage = _usage_from_pai(result.usage, provider=provider, model=model,
                                model_info=_model_info(provider_info, model))
        if usage and records:
            usage.cost_usd = sum(record.cost_usd for record in records)
            usage.cost_source = weakest_source(record.cost_source for record in records)
        text = (result.output or "").strip()
        return LLMResponse(text=text, provider=provider, model=model, usage=usage, raw=result)

    def _log_unanswered(self, provider, model, error, metadata):
        info = _model_info(self.get_all_providers().get(provider, {}), model)
        if _was_not_billed(error) or is_free(provider, model, info):
            return None
        return self._log_usage(UsageRecord(provider=provider, model=model, prompt_tokens=0,
                                           completion_tokens=0, total_tokens=0), metadata)

    def _log_usage(self, usage, metadata):
        if usage is None:
            return None
        if self.on_usage:
            self.on_usage(usage, metadata)
        self.logger.info("llm_usage %s", json.dumps({
            "provider": usage.provider, "model": usage.model,
            "guild": (metadata or {}).get("guild"),
            "channel": (metadata or {}).get("channel"),
            "message": (metadata or {}).get("message"),
            "sender": (metadata or {}).get("sender"),
            "prompt_tokens": usage.prompt_tokens,
            "cached_prompt_tokens": usage.cached_prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "reasoning_tokens": usage.reasoning_tokens,
            "cost_usd": usage.cost_usd,
            "cost_source": usage.cost_source,
        }, separators=(",", ":")))
        return usage

    async def discover_models(self, provider: str, api_key: str, provider_info: Dict) -> List[str]:
        discovered = []

        if provider == "anthropic":
            pc = ProviderConfig(
                provider="anthropic",
                model=provider_info.get("default_model") or "claude-haiku-4-5",
                provider_info=provider_info,
                all_providers={},
            )
            await self.chat(pc, [{"role": "user", "content": "Hi"}],
                            metadata={"service": "literallybot",
                                      "purpose": "key-validation"})
            self.logger.info("Anthropic API key validated successfully")
        else:
            client = openai.OpenAI(api_key=api_key,
                                   base_url=provider_info.get("base_url"))
            models = await asyncio.to_thread(client.models.list)

            for model in models.data:
                model_id = model.id
                if provider == "openai" and not (
                    model_id.startswith("gpt-") or model_id.startswith("o")
                    or model_id.startswith("chatgpt")
                ):
                    continue
                if provider == "openrouter" and not model_id.endswith(":free"):
                    continue

                discovered.append(model_id)
                models_dict = provider_info.setdefault("models", {})
                models_dict.setdefault(model_id, {})

        if discovered:
            all_providers = self.get_all_providers()
            all_providers[provider] = provider_info
            self.set_all_providers(all_providers)

        return discovered


class _NullLogger:
    def debug(self, *a, **k): pass
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass


def _model_info(provider_info: Dict[str, Any], model: str) -> Dict[str, Any]:
    return (provider_info.get("models") or {}).get(model) or {}


def _was_not_billed(error: Optional[BaseException]) -> bool:
    if isinstance(error, (ModelHTTPError, UserError)):
        return True
    while error is not None:
        if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
            return True
        error = error.__cause__ or error.__context__
    return False


def _image_part(image):
    if isinstance(image, dict):
        return BinaryContent(data=image["data"], media_type=image["media_type"])
    return ImageUrl(image)


def _to_pai_messages(messages: List[Dict]) -> List[ModelMessage]:
    pai_messages: List[ModelMessage] = []
    request_parts: List[Any] = []

    for msg in messages:
        role = msg.get("role")
        content = msg.get("content") or ""
        if role == "assistant":
            if request_parts:
                pai_messages.append(PaiModelRequest(parts=request_parts))
                request_parts = []
            pai_messages.append(PaiModelResponse(parts=[TextPart(content=content)]))
            if msg.get("images"):
                request_parts.append(UserPromptPart(content=[
                    "[Images from the preceding bot message]",
                    *[_image_part(i) for i in msg["images"]],
                ]))
        elif role == "system":
            request_parts.append(SystemPromptPart(content=content))
        else:
            request_parts.append(UserPromptPart(content=([content, *[_image_part(i) for i in msg["images"]]]
                                                       if msg.get("images") else content)))

    if request_parts:
        pai_messages.append(PaiModelRequest(parts=request_parts))

    return pai_messages


def _usage_from_pai(usage: Optional[RequestUsage], provider: str, model: str,
                    model_info: Optional[Dict] = None) -> Optional[UsageRecord]:
    if usage is None:
        return None
    prompt_tokens = usage.input_tokens or 0
    completion_tokens = usage.output_tokens or 0
    record = UsageRecord(
        provider=provider,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        tool_calls=getattr(usage, "tool_calls", 0) or 0,
        cached_prompt_tokens=getattr(usage, "cache_read_tokens", 0) or 0,
        reasoning_tokens=(getattr(usage, "details", {}) or {}).get("reasoning_tokens", 0),
        requests=getattr(usage, "requests", 1) or 1,
    )
    set_cost(record, model_info, valid_usd((usage.details or {}).get(REPORTED_USD)))
    return record
