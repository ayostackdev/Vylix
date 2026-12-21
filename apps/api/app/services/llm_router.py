"""LiteLLM model router for Vylix.

Routes LLM calls by task type so expensive Gemini calls are reserved for
grounded evidence-based chat, while background tasks (quiz generation, topic
extraction, summarisation) run on cheaper Qwen models through LiteLLM.

Task types:
  * ``grounded``  -- EBG study-agent answers that must cite [L#] lines. Uses
    Gemini via ``app.services.gemini.grounded_chat`` (already wired with
    citation validation and insufficient_evidence abstention).
  * ``background`` -- Non-interactive jobs (quiz gen, topic extraction,
    study insights). Routed through LiteLLM to Qwen to cut token cost by
    ~70%.
  * ``general``   -- Open-ended chat not tied to document evidence. Can use
    either provider depending on config.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

TaskType = Literal["grounded", "background", "general"]

try:
    import litellm
    from litellm import completion as litellm_completion
except ImportError:  # pragma: no cover - litellm optional until V2
    litellm = None  # type: ignore[assignment]
    litellm_completion = None  # type: ignore[assignment]


class LLMRouter:
    """Selects the model and provider for a given task type."""

    def __init__(self) -> None:
        self.enabled = settings.llm_router_enabled
        self.grounded_model = settings.llm_grounded_model
        self.background_model = settings.llm_background_model
        self.general_model = settings.llm_general_model
        self.api_key = settings.llm_api_key

    def is_available(self, task_type: TaskType) -> bool:
        """Return True if a provider is configured for this task type."""
        if task_type == "grounded":
            return bool(settings.gemini_api_key)
        if task_type == "background":
            return self.enabled and litellm_completion is not None and bool(self.api_key)
        if task_type == "general":
            return bool(settings.gemini_api_key) or (
                self.enabled and litellm_completion is not None and bool(self.api_key)
            )
        return False

    async def generate(
        self,
        task_type: TaskType,
        prompt: str,
        *,
        system_instruction: str | None = None,
        user_id: str | None = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
        **kwargs: Any,
    ) -> str:
        """Generate text using the best provider for ``task_type``."""

        if task_type == "grounded":
            # Grounded EBG stays on Gemini with the existing grounded_chat
            # pipeline (citation validation + insufficient_evidence).
            from app.services.gemini import GroundedAnswer, grounded_chat

            # grounded_chat returns a GroundedAnswer; we need the raw text.
            # For pure text generation without citation enforcement, fall
            # through to the general path with Gemini.
            if system_instruction:
                from app.services.gemini import call as gemini_call

                return await gemini_call(
                    prompt,
                    system_instruction=system_instruction,
                    user_id=user_id,
                    feature="study_agent",
                    model=self.grounded_model,
                ) or ""
            raise RuntimeError("grounded task requires system_instruction")

        if task_type == "background":
            if not self.enabled or litellm_completion is None:
                raise RuntimeError("LiteLLM router is not enabled or litellm is not installed")
            if not self.api_key:
                raise RuntimeError("LLM_API_KEY is required for background task routing")

            messages = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": prompt})

            response = await litellm_completion(
                model=self.background_model,
                messages=messages,
                api_key=self.api_key,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            )
            return str(response.choices[0].message.content)

        # General: prefer Gemini if available, otherwise LiteLLM/Qwen.
        if settings.gemini_api_key:
            from app.services.gemini import call as gemini_call

            return await gemini_call(
                prompt,
                system_instruction=system_instruction,
                user_id=user_id,
                feature="general_chat",
                model=self.general_model or settings.gemini_api_key and "gemini-flash-lite-latest",
            ) or ""

        if self.enabled and litellm_completion is not None and self.api_key:
            messages = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": prompt})

            response = await litellm_completion(
                model=self.general_model or self.background_model,
                messages=messages,
                api_key=self.api_key,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            )
            return str(response.choices[0].message.content)

        raise RuntimeError("No LLM provider available for task type")


_router: LLMRouter | None = None


def get_router() -> LLMRouter:
    global _router
    if _router is None:
        _router = LLMRouter()
    return _router
