import logging

import httpx

from paperless.models import LLMBackend
from paperless.network import PinnedHostHTTPTransport
from paperless.network import create_pinned_httpx_client
from paperless.network import validate_outbound_http_url

logger = logging.getLogger("paperless_ai.connection")

DEFAULT_OLLAMA_ENDPOINT = "http://localhost:11434"
DEFAULT_OPENAI_LIKE_MODEL = "gpt-3.5-turbo"

# openai-python rejects empty keys since 2.34.0, "fake" is the stand-in from
# llama-index's own OpenAILike docs https://docs.llamaindex.ai/en/stable/api_reference/llms/openai_like/
PLACEHOLDER_API_KEY = "fake"


class LLMConnectionError(Exception):
    """The connection test against the configured LLM backend failed."""


def test_llm_connection(
    *,
    backend: str,
    model: str | None = None,
    api_key: str | None = None,
    endpoint: str | None = None,
    timeout: float | None = None,
    allow_internal: bool = False,
    deep: bool = False,
    temperature: float | None = None,
    extra_params: dict | None = None,
) -> str:
    """
    Verifies that the configured LLM backend is reachable and usable.

    With ``deep=True`` an Ollama backend additionally generates a minimal
    chat completion (the plain test only lists models there). The
    OpenAI-like backend always performs a minimal completion, so ``deep``
    has no additional effect there. The deep completion additionally uses
    the given temperature and extra parameters, so an invalid parameter
    combination is reported instead of silently breaking document
    classification later on.

    Returns a human readable success message. Raises LLMConnectionError with a
    human readable message when the connection or configuration is at fault.
    """
    if backend == LLMBackend.OLLAMA:
        return _test_ollama_connection(
            model=model,
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
            deep=deep,
            temperature=temperature,
            extra_params=extra_params,
        )
    elif backend == LLMBackend.OPENAI_LIKE:
        return _test_openai_like_connection(
            model=model,
            api_key=api_key,
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
            temperature=temperature,
            extra_params=extra_params,
        )
    raise LLMConnectionError(f"Unsupported LLM backend: {backend}")


def test_embedding_connection(
    *,
    backend: str,
    model: str | None = None,
    api_key: str | None = None,
    endpoint: str | None = None,
    timeout: float | None = None,
    allow_internal: bool = False,
    deep: bool = True,
) -> str:
    """
    Verifies that the configured embedding backend is reachable and (with
    ``deep=True``) that the embedding model actually produces embeddings.
    Returns a human readable success message. Raises LLMConnectionError with
    a human readable message when the connection or configuration is at fault.
    """
    if backend == LLMBackend.OLLAMA:
        return _test_ollama_embedding_connection(
            model=model,
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
            deep=deep,
        )
    elif backend == LLMBackend.OPENAI_LIKE:
        return _test_openai_like_embedding_connection(
            model=model,
            api_key=api_key,
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
            deep=deep,
        )
    raise LLMConnectionError(f"Unsupported embedding backend: {backend}")


def list_llm_models(
    *,
    backend: str,
    api_key: str | None = None,
    endpoint: str | None = None,
    timeout: float | None = None,
    allow_internal: bool = False,
) -> list[str]:
    """
    Returns the model identifiers available at the configured endpoint, or
    raises LLMConnectionError if the endpoint could not be queried.
    """
    if backend == LLMBackend.OLLAMA:
        return _list_ollama_models(
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
        )
    elif backend == LLMBackend.OPENAI_LIKE:
        return _list_openai_like_models(
            api_key=api_key,
            endpoint=endpoint,
            timeout=timeout,
            allow_internal=allow_internal,
        )
    raise LLMConnectionError(f"Unsupported LLM backend: {backend}")


def _test_ollama_embedding_connection(
    *,
    model: str | None,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
    deep: bool = True,
) -> str:
    from ollama import Client

    endpoint = endpoint or DEFAULT_OLLAMA_ENDPOINT
    try:
        client = Client(
            host=endpoint,
            timeout=timeout,
            transport=PinnedHostHTTPTransport(allow_internal=allow_internal),
        )
        available = client.list()
    except Exception as exc:
        raise LLMConnectionError(
            f"Error connecting to the Ollama server at {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc

    model_names = [m.model for m in available.models]
    if not model:
        return (
            f"Connected to the Ollama server at {endpoint}. "
            "No embedding model configured."
        )
    if model not in model_names:
        available_str = ", ".join(model_names) or "none"
        raise LLMConnectionError(
            f"Embedding model '{model}' is not available on the Ollama server "
            f"at {endpoint}. Available models: {available_str}",
        )
    if not deep:
        return (
            f"Connected to Ollama at {endpoint}, embedding model '{model}' "
            "is available."
        )
    try:
        client.embed(model=model, input="paperless")
    except Exception as exc:
        raise LLMConnectionError(
            f"Error generating a test embedding with model '{model}' at "
            f"{endpoint}: {type(exc).__name__}: {exc}",
        ) from exc
    return (
        f"Connected to Ollama at {endpoint}, embedding model '{model}' "
        "produced a test embedding."
    )


def _test_openai_like_embedding_connection(
    *,
    model: str | None,
    api_key: str | None,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
    deep: bool = True,
) -> str:
    from openai import APIStatusError
    from openai import APITimeoutError

    client = _create_openai_like_client(
        endpoint=endpoint,
        api_key=api_key,
        timeout=timeout,
        allow_internal=allow_internal,
    )

    try:
        model_names = [m.id for m in client.models.list().data]
    except Exception as exc:
        raise LLMConnectionError(
            f"Error fetching the model list from {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc

    if not model:
        return (
            f"Connected to the endpoint at {endpoint}. No embedding model configured."
        )
    if model_names and model not in model_names:
        available_str = ", ".join(model_names[:20]) or "none"
        raise LLMConnectionError(
            f"Embedding model '{model}' was not found at {endpoint}. "
            f"Models available there: {available_str}",
        )
    if not deep:
        return f"Connected to the endpoint at {endpoint}."

    try:
        client.embeddings.create(model=model, input="paperless")
    except APITimeoutError as exc:
        raise LLMConnectionError(
            f"Timed out generating a test embedding at {endpoint}.",
        ) from exc
    except APIStatusError as exc:
        raise LLMConnectionError(
            f"The endpoint rejected the embedding request "
            f"({exc.status_code}): {exc.message}",
        ) from exc
    except Exception as exc:
        raise LLMConnectionError(
            f"Error generating a test embedding with model '{model}' at "
            f"{endpoint}: {type(exc).__name__}: {exc}",
        ) from exc
    return (
        f"Connected to the endpoint at {endpoint}, embedding model "
        f"'{model}' produced a test embedding."
    )


def _list_ollama_models(
    *,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
) -> list[str]:
    from ollama import Client

    endpoint = endpoint or DEFAULT_OLLAMA_ENDPOINT
    try:
        client = Client(
            host=endpoint,
            timeout=timeout,
            transport=PinnedHostHTTPTransport(allow_internal=allow_internal),
        )
        available = client.list()
    except httpx.TimeoutException as exc:
        raise LLMConnectionError(
            f"Timed out connecting to Ollama at {endpoint}.",
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMConnectionError(
            f"Could not connect to Ollama at {endpoint}: {exc}",
        ) from exc
    except Exception as exc:
        raise LLMConnectionError(
            f"Error fetching the Ollama model list at {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc
    return [m.model for m in available.models]


def _create_openai_like_client(
    *,
    endpoint: str | None,
    api_key: str | None,
    timeout: float | None,
    allow_internal: bool,
):
    """Builds an OpenAI client, wiring up the pinned transport for custom endpoints."""
    from openai import OpenAI

    client_kwargs: dict = {}
    if endpoint:
        try:
            validate_outbound_http_url(endpoint, allow_internal=allow_internal)
            client_kwargs["http_client"] = create_pinned_httpx_client(
                endpoint,
                allow_internal=allow_internal,
                timeout=timeout,
            )
        except ValueError as exc:
            raise LLMConnectionError(f"Invalid endpoint: {exc}") from exc

    return OpenAI(
        base_url=endpoint,
        api_key=api_key or PLACEHOLDER_API_KEY,
        timeout=timeout,
        **client_kwargs,
    )


def _list_openai_like_models(
    *,
    api_key: str | None,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
) -> list[str]:
    client = _create_openai_like_client(
        endpoint=endpoint,
        api_key=api_key,
        timeout=timeout,
        allow_internal=allow_internal,
    )
    try:
        models = client.models.list()
    except Exception as exc:
        raise LLMConnectionError(
            f"Error fetching the model list from {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc
    return [m.id for m in models.data]


def _test_ollama_connection(
    *,
    model: str | None,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
    deep: bool = False,
    temperature: float | None = None,
    extra_params: dict | None = None,
) -> str:
    from ollama import Client

    endpoint = endpoint or DEFAULT_OLLAMA_ENDPOINT
    try:
        validate_outbound_http_url(endpoint, allow_internal=allow_internal)
        client = Client(
            host=endpoint,
            timeout=timeout,
            transport=PinnedHostHTTPTransport(allow_internal=allow_internal),
        )
        available = client.list()
    except httpx.TimeoutException as exc:
        raise LLMConnectionError(
            f"Timed out connecting to Ollama at {endpoint}.",
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMConnectionError(
            f"Could not connect to Ollama at {endpoint}: {exc}",
        ) from exc
    except Exception as exc:
        # Catch-all: the ollama library wraps transport errors in its own
        # exception types (e.g. ollama.ConnectionError), which are not
        # subclasses of the httpx errors above. A connection test must never
        # raise an unhandled exception back to the caller.
        raise LLMConnectionError(
            f"Error testing the Ollama connection at {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc

    model_names = [m.model for m in available.models]
    if model:
        if model not in model_names:
            available_str = ", ".join(model_names) or "none"
            raise LLMConnectionError(
                f"Model '{model}' is not available on the Ollama server "
                f"at {endpoint}. Available models: {available_str}",
            )
        if not deep:
            return f"Connected to Ollama at {endpoint}, model '{model}' is available."
    if not deep:
        return f"Connected to Ollama at {endpoint}."

    # Deep test: generate a minimal completion so a model that fails to
    # load on the server is actually detected. The configured temperature
    # and extra parameters are passed through so an invalid combination
    # is reported here instead of later during classification.
    chat_options: dict = {"messages": [{"role": "user", "content": "OK"}]}
    if temperature is not None:
        chat_options["options"] = {"temperature": temperature}
    if extra_params:
        chat_options.update(extra_params)
    try:
        client.chat(model=model, **chat_options)
    except Exception as exc:
        raise LLMConnectionError(
            f"Error generating a test completion with model '{model}' at "
            f"{endpoint}: {type(exc).__name__}: {exc}",
        ) from exc
    return (
        f"Connected to Ollama at {endpoint}, model '{model}' generated a "
        "test completion."
    )


def _test_openai_like_connection(
    *,
    model: str | None,
    api_key: str | None,
    endpoint: str | None,
    timeout: float | None,
    allow_internal: bool,
    temperature: float | None = None,
    extra_params: dict | None = None,
) -> str:
    from openai import APIStatusError
    from openai import APITimeoutError

    client = _create_openai_like_client(
        endpoint=endpoint,
        api_key=api_key,
        timeout=timeout,
        allow_internal=allow_internal,
    )

    completion_kwargs: dict = {
        "model": model or DEFAULT_OPENAI_LIKE_MODEL,
        "messages": [
            {"role": "user", "content": "Reply with the single word: OK"},
        ],
        "max_tokens": 8,
    }
    if temperature is not None:
        completion_kwargs["temperature"] = temperature
    if extra_params:
        completion_kwargs.update(extra_params)
    try:
        client.chat.completions.create(**completion_kwargs)
    except APITimeoutError as exc:
        raise LLMConnectionError(
            f"Timed out connecting to the LLM backend at {endpoint}.",
        ) from exc
    except APIStatusError as exc:
        raise LLMConnectionError(
            f"The LLM backend rejected the request ({exc.status_code}): {exc.message}",
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMConnectionError(
            f"Could not connect to the LLM backend at {endpoint}: {exc}",
        ) from exc
    except Exception as exc:
        # Catch-all: the openai library wraps connection failures in
        # APIConnectionError (not an httpx.HTTPError subclass) and invalid
        # responses in APIResponseValidationError. Show the real reason
        # instead of letting the exception bubble up as a server error.
        raise LLMConnectionError(
            f"Error testing the LLM connection at {endpoint}: "
            f"{type(exc).__name__}: {exc}",
        ) from exc

    return "Successfully sent a test request to the LLM backend."
