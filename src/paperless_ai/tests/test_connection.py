"""
Tests for paperless_ai.connection module.
"""

from unittest.mock import Mock
from unittest.mock import patch

from django.test import TestCase

from paperless.models import LLMBackend
from paperless_ai import connection
from paperless_ai.connection import LLMConnectionError
from paperless_ai.connection import list_llm_models


class TestLLMConnection(TestCase):
    def test_unsupported_backend_raises_error(self) -> None:
        with self.assertRaises(LLMConnectionError) as cm:
            connection.test_llm_connection(backend="invalid")
        self.assertIn("Unsupported LLM backend", str(cm.exception))

    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    @patch("ollama.Client.list")
    def test_ollama_connection_success(
        self,
        mock_list,
        mock_transport,
        mock_validate,
    ) -> None:
        mock_client = Mock()
        mock_client.list.return_value = Mock(
            models=[Mock(model="llama3.1"), Mock(model="mistral")],
        )

        with patch("ollama.Client", return_value=mock_client):
            message = connection.test_llm_connection(
                backend=LLMBackend.OLLAMA,
                model="llama3.1",
            )
        self.assertIn("Connected to Ollama", message)
        self.assertIn("llama3.1", message)

    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    @patch("ollama.Client.list")
    def test_ollama_model_not_found(
        self,
        mock_list,
        mock_transport,
        mock_validate,
    ) -> None:
        mock_client = Mock()
        mock_client.list.return_value = Mock(models=[Mock(model="llama3.1")])

        with patch("ollama.Client", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(
                    backend=LLMBackend.OLLAMA,
                    model="nonexistent",
                )
        self.assertIn("not available", str(cm.exception))
        self.assertIn("llama3.1", str(cm.exception))

    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    def test_ollama_connection_timeout(self, mock_transport, mock_validate) -> None:
        import httpx

        mock_client = Mock()
        mock_client.list.side_effect = httpx.TimeoutException("timed out")

        with patch("ollama.Client", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(backend=LLMBackend.OLLAMA)
        self.assertIn("Timed out", str(cm.exception))

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    @patch("openai.OpenAI")
    def test_openai_like_success(self, mock_openai, mock_create_client) -> None:
        mock_client = Mock()
        mock_client.chat.completions.create.return_value = Mock()

        with patch("openai.OpenAI", return_value=mock_client):
            message = connection.test_llm_connection(
                backend=LLMBackend.OPENAI_LIKE,
                model="gpt-4",
                api_key="test-key",
            )
        self.assertIn("Successfully sent", message)

    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    @patch("ollama.Client.list")
    def test_ollama_deep_test_passes_temperature_and_extra_params(
        self,
        mock_list,
        mock_transport,
        mock_validate,
    ) -> None:
        mock_client = Mock()
        mock_client.list.return_value = Mock(models=[Mock(model="llama3.1")])

        with patch("ollama.Client", return_value=mock_client):
            connection.test_llm_connection(
                backend=LLMBackend.OLLAMA,
                model="llama3.1",
                deep=True,
                temperature=0.3,
                extra_params={"top_p": 0.5},
            )
        kwargs = mock_client.chat.call_args.kwargs
        self.assertEqual(kwargs["options"], {"temperature": 0.3})
        self.assertEqual(kwargs["top_p"], 0.5)

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    @patch("openai.OpenAI")
    def test_openai_like_deep_test_passes_temperature_and_extra_params(
        self,
        mock_openai,
        mock_create_client,
    ) -> None:
        mock_client = Mock()
        mock_client.chat.completions.create.return_value = Mock()

        with patch("openai.OpenAI", return_value=mock_client):
            connection.test_llm_connection(
                backend=LLMBackend.OPENAI_LIKE,
                model="gpt-4",
                temperature=0.3,
                extra_params={"top_p": 0.5},
            )
        kwargs = mock_client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["temperature"], 0.3)
        self.assertEqual(kwargs["top_p"], 0.5)

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    @patch("openai.OpenAI")
    def test_openai_like_status_error(self, mock_openai, mock_create_client) -> None:
        import httpx
        from openai import APIStatusError

        request = httpx.Request("POST", "http://test-url/v1/chat/completions")
        response = httpx.Response(401, request=request, text="Unauthorized")

        mock_client = Mock()
        mock_client.chat.completions.create.side_effect = APIStatusError(
            "Invalid API key",
            response=response,
            body=None,
        )

        with patch("openai.OpenAI", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(
                    backend=LLMBackend.OPENAI_LIKE,
                    api_key="invalid",
                )
        self.assertIn("rejected", str(cm.exception))

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    @patch("openai.OpenAI")
    def test_openai_like_timeout(self, mock_openai, mock_create_client) -> None:
        import httpx
        from openai import APITimeoutError

        mock_client = Mock()
        mock_client.chat.completions.create.side_effect = APITimeoutError(
            request=httpx.Request("POST", "http://test-url/v1/chat/completions"),
        )

        with patch("openai.OpenAI", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(backend=LLMBackend.OPENAI_LIKE)
        self.assertIn("Timed out", str(cm.exception))

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    @patch("openai.OpenAI")
    def test_openai_like_connection_error(
        self,
        mock_openai,
        mock_create_client,
    ) -> None:
        # Regression test: openai wraps transport failures in
        # APIConnectionError, which is not an httpx.HTTPError subclass and
        # used to bubble up as an unhandled server error (HTTP 500).
        import httpx
        from openai import APIConnectionError

        mock_client = Mock()
        mock_client.chat.completions.create.side_effect = APIConnectionError(
            request=httpx.Request("POST", "http://test-url/v1/chat/completions"),
            message="Connection error.",
        )

        with patch("openai.OpenAI", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(backend=LLMBackend.OPENAI_LIKE)
        self.assertIn("Error testing the LLM connection", str(cm.exception))

    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    def test_ollama_unexpected_error_is_wrapped(
        self,
        mock_transport,
        mock_validate,
    ) -> None:
        mock_client = Mock()
        mock_client.list.side_effect = RuntimeError("boom")

        with patch("ollama.Client", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                connection.test_llm_connection(backend=LLMBackend.OLLAMA)
        self.assertIn("RuntimeError", str(cm.exception))
        self.assertIn("boom", str(cm.exception))


class TestListLLMModels(TestCase):
    @patch("paperless_ai.connection.validate_outbound_http_url")
    @patch("paperless_ai.connection.PinnedHostHTTPTransport")
    def test_ollama_list_models(self, mock_transport, mock_validate) -> None:
        mock_client = Mock()
        mock_client.list.return_value = Mock(
            models=[Mock(model="llama3.1"), Mock(model="qwen3")],
        )

        with patch("ollama.Client", return_value=mock_client):
            models = list_llm_models(backend=LLMBackend.OLLAMA)
        self.assertEqual(models, ["llama3.1", "qwen3"])

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    def test_openai_like_list_models(self, mock_create_client) -> None:
        mock_client = Mock()
        mock_client.models.list.return_value = Mock(
            data=[Mock(id="qwen4"), Mock(id="gpt-4o")],
        )

        with patch("openai.OpenAI", return_value=mock_client):
            models = list_llm_models(backend=LLMBackend.OPENAI_LIKE)
        self.assertEqual(models, ["qwen4", "gpt-4o"])

    @patch("paperless_ai.connection.create_pinned_httpx_client")
    def test_openai_like_list_models_error_wrapped(
        self,
        mock_create_client,
    ) -> None:
        mock_client = Mock()
        mock_client.models.list.side_effect = RuntimeError("boom")

        with patch("openai.OpenAI", return_value=mock_client):
            with self.assertRaises(LLMConnectionError) as cm:
                list_llm_models(backend=LLMBackend.OPENAI_LIKE)
        self.assertIn("Error fetching the model list", str(cm.exception))

    def test_unsupported_backend_raises_error(self) -> None:
        with self.assertRaises(LLMConnectionError):
            list_llm_models(backend="invalid")
