import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from llama_index.core.base.llms.types import ChatResponse

    from documents.models import Document

logger = logging.getLogger("paperless_ai.telemetry")


def extract_token_counts(response: "ChatResponse") -> tuple[int | None, int | None]:
    """
    Extract (prompt_tokens, completion_tokens) from a llama-index chat
    response, whichever backend produced it.

    The OpenAI integration puts usage into ChatResponse.additional_kwargs,
    the Ollama integration keeps the raw API response (with
    prompt_eval_count/eval_count and a usage dict) in ChatResponse.raw.
    Returns None for values the backend did not report.
    """
    additional_kwargs = getattr(response, "additional_kwargs", None) or {}
    prompt = additional_kwargs.get("prompt_tokens")
    completion = additional_kwargs.get("completion_tokens")

    if prompt is None or completion is None:
        raw = getattr(response, "raw", None)
        if isinstance(raw, dict):
            usage = raw.get("usage")
            if isinstance(usage, dict):
                prompt = usage.get("prompt_tokens", prompt)
                completion = usage.get("completion_tokens", completion)
            prompt = raw.get("prompt_eval_count", prompt)
            completion = raw.get("eval_count", completion)

    def _as_int(value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return _as_int(prompt), _as_int(completion)


def record_ai_call(
    caller: str,
    *,
    backend: str = "",
    model: str = "",
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    duration_ms: int | None = None,
    success: bool = True,
    error_type: str = "",
    document: "Document | None" = None,
    user: "User | None" = None,
) -> None:
    """
    Persist one AI call telemetry row. Best-effort only: a telemetry
    failure must never break the AI call it describes.
    """
    try:
        from paperless.models import AICallLog

        AICallLog.objects.create(
            caller=caller,
            backend=backend or "",
            model=(model or "")[:128],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_ms=duration_ms,
            success=success,
            error_type=error_type[:64] if error_type else "",
            document=document,
            user=user,
        )
    except Exception:
        logger.warning("Failed to record AI telemetry entry", exc_info=True)
