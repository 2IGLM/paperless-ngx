"""
Tests for the LLM connection test endpoint.
"""

from unittest.mock import patch

from rest_framework import status
from rest_framework.test import APITestCase

from paperless.models import ApplicationConfiguration
from paperless.models import LLMBackend
from paperless_testing.dirs import DirectoriesMixin
from paperless_testing.factories import UserFactory
from paperless_testing.permissions import grant_global


class TestLLMConnectionEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/config/test-connection/"

    def setUp(self) -> None:
        super().setUp()
        user = UserFactory(username="test_admin", superuser=True)
        self.client.force_authenticate(user=user)

    def test_connection_requires_change_permission(self) -> None:
        user = UserFactory()
        grant_global(user, "view_applicationconfiguration")
        self.client.force_authenticate(user=user)

        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_connection_unsupported_backend(self) -> None:
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": "invalid"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        data = response.json()
        self.assertFalse(data["success"])
        self.assertIn("Unsupported LLM backend", data["message"])

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_ollama_success(self, mock_test) -> None:
        mock_test.return_value = "Connected to Ollama at http://localhost:11434."
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OLLAMA},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIn("Connected", data["message"])

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_ollama_failure(self, mock_test) -> None:
        from paperless_ai.connection import LLMConnectionError

        mock_test.side_effect = LLMConnectionError(
            "Could not connect to Ollama at http://localhost:11434",
        )
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OLLAMA},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertFalse(data["success"])
        self.assertIn("Could not connect", data["message"])

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_openai_like_success(self, mock_test) -> None:
        mock_test.return_value = "Successfully sent a test request."
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OPENAI_LIKE},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["success"])

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_uses_stored_config(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OLLAMA
        config.llm_model = "stored-model"
        config.save()

        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["backend"], LLMBackend.OLLAMA)
        self.assertEqual(call_kwargs["model"], "stored-model")

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_request_overrides_stored_config(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OLLAMA
        config.llm_model = "stored-model"
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {
                "llm_backend": LLMBackend.OPENAI_LIKE,
                "llm_model": "override-model",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["backend"], LLMBackend.OPENAI_LIKE)
        self.assertEqual(call_kwargs["model"], "override-model")

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_deep_flag_forwarded(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OLLAMA, "deep": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(mock_test.call_args.kwargs["deep"])

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_forwards_temperature_and_extra_params(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OPENAI_LIKE
        config.llm_temperature = 0.3
        config.llm_extra_params = {"top_p": 0.5}
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OPENAI_LIKE},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["temperature"], 0.3)
        self.assertEqual(call_kwargs["extra_params"], {"top_p": 0.5})

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_timeout_override(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        response = self.client.post(
            self.ENDPOINT,
            {"llm_backend": LLMBackend.OLLAMA, "llm_request_timeout": 42},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_test.call_args.kwargs["timeout"], 42)

    @patch("paperless_ai.connection.test_llm_connection")
    def test_connection_obfuscated_api_key_uses_stored(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OPENAI_LIKE
        config.llm_api_key = "stored-secret"
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {"llm_api_key": "********"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["api_key"], "stored-secret")


class TestListLLMModelsEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/config/list-models/"

    def setUp(self) -> None:
        super().setUp()
        user = UserFactory(username="test_admin", superuser=True)
        self.client.force_authenticate(user=user)

    @patch("paperless_ai.connection.list_llm_models")
    def test_list_models_success(self, mock_list) -> None:
        mock_list.return_value = ["qwen4", "gpt-4o"]
        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["models"], ["qwen4", "gpt-4o"])
        self.assertNotIn("message", data)

    @patch("paperless_ai.connection.list_llm_models")
    def test_list_models_error_returns_message(self, mock_list) -> None:
        from paperless_ai.connection import LLMConnectionError

        mock_list.side_effect = LLMConnectionError("Could not connect")
        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["models"], [])
        self.assertIn("Could not connect", data["message"])

    @patch("paperless_ai.connection.list_llm_models")
    def test_list_models_embedding_kind_uses_embedding_config(
        self,
        mock_list,
    ) -> None:
        mock_list.return_value = ["nomic-embed-text"]
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OPENAI_LIKE
        config.llm_endpoint = "http://llm.example:1234/v1"
        config.llm_embedding_backend = LLMBackend.OPENAI_LIKE
        config.llm_embedding_endpoint = "http://embed.example:1234/v1"
        config.llm_embedding_api_key = "embed-secret"
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {"kind": "embedding"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        call_kwargs = mock_list.call_args.kwargs
        self.assertEqual(call_kwargs["endpoint"], "http://embed.example:1234/v1")
        self.assertEqual(call_kwargs["api_key"], "embed-secret")

    def test_list_models_requires_change_permission(self) -> None:
        user = UserFactory()
        grant_global(user, "view_applicationconfiguration")
        self.client.force_authenticate(user=user)

        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    @patch("paperless_ai.connection.list_llm_models")
    def test_list_models_request_overrides_stored_config(self, mock_list) -> None:
        mock_list.return_value = ["new-model"]
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_backend = LLMBackend.OLLAMA
        config.llm_endpoint = "http://stored.example:11434"
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {
                "llm_backend": LLMBackend.OPENAI_LIKE,
                "llm_endpoint": "http://form.example:1234/v1",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        call_kwargs = mock_list.call_args.kwargs
        self.assertEqual(call_kwargs["backend"], LLMBackend.OPENAI_LIKE)
        self.assertEqual(call_kwargs["endpoint"], "http://form.example:1234/v1")


class TestEmbeddingConnectionEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/config/test-embedding-connection/"

    def setUp(self) -> None:
        super().setUp()
        user = UserFactory(username="test_admin", superuser=True)
        self.client.force_authenticate(user=user)

    @patch("paperless_ai.connection.test_embedding_connection")
    def test_embedding_connection_success(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        response = self.client.post(
            self.ENDPOINT,
            {"llm_embedding_backend": LLMBackend.OPENAI_LIKE},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["success"])

    def test_embedding_connection_unsupported_backend(self) -> None:
        response = self.client.post(
            self.ENDPOINT,
            {"llm_embedding_backend": "invalid"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.json()["success"])

    @patch("paperless_ai.connection.test_embedding_connection")
    def test_embedding_connection_uses_stored_config(self, mock_test) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_embedding_backend = LLMBackend.OPENAI_LIKE
        config.llm_embedding_endpoint = "http://embed.example:1234/v1"
        config.llm_embedding_model = "nomic-embed-text"
        config.save()

        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["backend"], LLMBackend.OPENAI_LIKE)
        self.assertEqual(call_kwargs["endpoint"], "http://embed.example:1234/v1")
        self.assertEqual(call_kwargs["model"], "nomic-embed-text")

    @patch("paperless_ai.connection.test_embedding_connection")
    def test_embedding_connection_request_overrides_stored_config(
        self,
        mock_test,
    ) -> None:
        mock_test.return_value = "Connected."
        config = ApplicationConfiguration.objects.get_or_create()[0]
        config.llm_embedding_backend = LLMBackend.OPENAI_LIKE
        config.save()

        response = self.client.post(
            self.ENDPOINT,
            {
                "llm_embedding_backend": LLMBackend.OLLAMA,
                "llm_embedding_endpoint": "http://form.example:11434",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        call_kwargs = mock_test.call_args.kwargs
        self.assertEqual(call_kwargs["backend"], LLMBackend.OLLAMA)
        self.assertEqual(call_kwargs["endpoint"], "http://form.example:11434")

    def test_embedding_connection_requires_change_permission(self) -> None:
        user = UserFactory()
        grant_global(user, "view_applicationconfiguration")
        self.client.force_authenticate(user=user)

        response = self.client.post(self.ENDPOINT, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
