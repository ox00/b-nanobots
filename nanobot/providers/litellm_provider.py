"""LiteLLM provider implementation for multi-provider support."""

import os
from typing import Any

import litellm
from litellm import acompletion

from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest


class LiteLLMProvider(LLMProvider):
    """
    LLM provider using LiteLLM for multi-provider support.
    
    Supports OpenRouter, Anthropic, OpenAI, Gemini, and many other providers through
    a unified interface.
    """
    
    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        default_model: str = "anthropic/claude-opus-4-5",
        provider_name: str | None = None,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.provider_name = (provider_name or "").lower()
        self.request_timeout_s = float(os.getenv("NANOBOT_LLM_TIMEOUT_S", "120").strip() or "120")
        
        # Detect OpenRouter by explicit provider or api_key prefix / api_base
        self.is_openrouter = (
            self.provider_name == "openrouter"
            or (api_key and api_key.startswith("sk-or-"))
            or (api_base and "openrouter" in api_base)
        )
        
        # Track explicit provider types
        self.is_vllm = self.provider_name == "vllm"
        self.is_gemini = self.provider_name == "gemini"
        self.is_zhipu = self.provider_name in {"zhipu", "zai"}
        self.is_openai = self.provider_name == "openai"
        self.is_anthropic = self.provider_name == "anthropic"
        self.is_groq = self.provider_name == "groq"
        
        # Configure LiteLLM based on provider (explicit provider takes priority)
        if api_key:
            if self.is_openrouter:
                os.environ["OPENROUTER_API_KEY"] = api_key
            elif self.is_vllm or self.is_openai:
                # OpenAI-compatible endpoint (vLLM or custom base URL)
                os.environ.setdefault("OPENAI_API_KEY", api_key)
            elif self.is_anthropic:
                os.environ.setdefault("ANTHROPIC_API_KEY", api_key)
            elif self.is_gemini:
                os.environ.setdefault("GEMINI_API_KEY", api_key)
            elif self.is_zhipu:
                os.environ.setdefault("ZHIPUAI_API_KEY", api_key)
            elif self.is_groq:
                os.environ.setdefault("GROQ_API_KEY", api_key)
            else:
                # Fallback to model-based detection (legacy behavior)
                if "anthropic" in default_model:
                    os.environ.setdefault("ANTHROPIC_API_KEY", api_key)
                elif "openai" in default_model or "gpt" in default_model:
                    os.environ.setdefault("OPENAI_API_KEY", api_key)
                elif "gemini" in default_model.lower():
                    os.environ.setdefault("GEMINI_API_KEY", api_key)
                elif "zhipu" in default_model or "glm" in default_model or "zai" in default_model:
                    os.environ.setdefault("ZHIPUAI_API_KEY", api_key)
                elif "groq" in default_model:
                    os.environ.setdefault("GROQ_API_KEY", api_key)
        
        if api_base:
            litellm.api_base = api_base
        
        # Disable LiteLLM logging noise
        litellm.suppress_debug_info = True
    
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        """
        Send a chat completion request via LiteLLM.
        
        Args:
            messages: List of message dicts with 'role' and 'content'.
            tools: Optional list of tool definitions in OpenAI format.
            model: Model identifier (e.g., 'anthropic/claude-sonnet-4-5').
            max_tokens: Maximum tokens in response.
            temperature: Sampling temperature.
        
        Returns:
            LLMResponse with content and/or tool calls.
        """
        model = model or self.default_model
        
        # Provider-specific model prefixing
        if self.is_openrouter and not model.startswith("openrouter/"):
            model = f"openrouter/{model}"

        if self.is_zhipu and not (model.startswith("zhipu/") or model.startswith("zai/")):
            model = f"zhipu/{model}"

        if self.is_vllm and not model.startswith("openai/"):
            # vLLM expects OpenAI-compatible naming
            model = f"openai/{model}"

        if self.is_gemini and not model.startswith("gemini/"):
            model = f"gemini/{model}"

        # Legacy heuristic when provider not specified
        if not self.provider_name:
            if self.is_openrouter and not model.startswith("openrouter/"):
                model = f"openrouter/{model}"
            if ("glm" in model.lower() or "zhipu" in model.lower()) and not (
                model.startswith("zhipu/") or model.startswith("zai/") or model.startswith("openrouter/")
            ):
                model = f"zhipu/{model}"
            if self.is_vllm and not model.startswith("openai/"):
                model = f"openai/{model}"
            if "gemini" in model.lower() and not model.startswith("gemini/"):
                model = f"gemini/{model}"

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if self.request_timeout_s > 0:
            kwargs["timeout"] = self.request_timeout_s

        # Pass api_base and api_key directly for custom endpoints (vLLM, etc.)
        if self.api_base:
            kwargs["api_base"] = self.api_base
        if self.is_vllm and self.api_key:
            kwargs["api_key"] = self.api_key
        
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        
        try:
            response = await acompletion(**kwargs)
            return self._parse_response(response)
        except Exception as e:
            detail = str(e)
            if "timed out" in detail.lower() or "timeout" in e.__class__.__name__.lower():
                detail = (
                    f"LLM request timeout after {int(self.request_timeout_s)}s. "
                    "Please retry or reduce prompt/context size."
                )
            # Return error as content for graceful handling
            return LLMResponse(
                content=f"Error calling LLM: {detail}",
                finish_reason="error",
            )
    
    def _parse_response(self, response: Any) -> LLMResponse:
        """Parse LiteLLM response into our standard format."""
        choice = response.choices[0]
        message = choice.message
        
        tool_calls = []
        if hasattr(message, "tool_calls") and message.tool_calls:
            for tc in message.tool_calls:
                # Parse arguments from JSON string if needed
                args = tc.function.arguments
                if isinstance(args, str):
                    import json
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {"raw": args}
                
                tool_calls.append(ToolCallRequest(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=args,
                ))
        
        usage = {}
        if hasattr(response, "usage") and response.usage:
            usage = {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "total_tokens": response.usage.total_tokens,
            }
        
        return LLMResponse(
            content=message.content,
            tool_calls=tool_calls,
            finish_reason=choice.finish_reason or "stop",
            usage=usage,
        )
    
    def get_default_model(self) -> str:
        """Get the default model."""
        return self.default_model
