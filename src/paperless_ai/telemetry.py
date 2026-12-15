import logging
from collections import deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from llama_index.core.base.llms.types import ChatResponse

    from documents.models import Document

logger = logging.getLogger("paperless_ai.telemetry")

# In-memory ring buffer of recent AI call errors. Deliberately not
# persisted: it only covers errors since the process started and is
# cleared on restart.
_RECENT_ERROR_MAX = 100
_recent_errors: deque = deque(maxlen=_RECENT_ERROR_MAX)


def get_recent_ai_errors() -> list[dict]:
    """
    Return recent AI call errors, newest first. Only lives in memory,
    so each process only knows about its own errors.
    """
    return list(reversed(_recent_errors))


def extract_http_status(exc: BaseException) -> int | None:
    """
    Best-effort extraction of an HTTP status code from an exception,
    covering httpx.HTTPStatusError and OpenAI SDK APIStatusError shapes.
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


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
    error_message: str = "",
    http_status: int | None = None,
    document: "Document | None" = None,
    user: "User | None" = None,
) -> None:
    """
    Persist one AI call telemetry row. Best-effort only: a telemetry
    failure must never break the AI call it describes.
    """
    if not success:
        from django.utils import timezone

        _recent_errors.append(
            {
                "timestamp": timezone.now().isoformat(),
                "caller": caller,
                "backend": backend or "",
                "model": (model or "")[:128],
                "http_status": http_status,
                "error_type": (error_type or "")[:64],
                "error_message": (error_message or "")[:500],
            },
        )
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
