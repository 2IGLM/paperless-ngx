"""
Tests for the AI telemetry aggregation API and the cleanup task.
"""

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from documents.tasks import cleanup_ai_telemetry
from paperless.models import AICallLog
from paperless_testing.dirs import DirectoriesMixin
from paperless_testing.factories import UserFactory


class TestAITelemetryEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/ai/telemetry/"

    def setUp(self) -> None:
        super().setUp()
        self.user = UserFactory(username="telemetry_user")
        self.admin = UserFactory(username="telemetry_admin", superuser=True)
        self.client.force_authenticate(user=self.user)

    def _create_log(self, caller, **kwargs) -> AICallLog:
        defaults = {
            "backend": "openai",
            "model": "gpt-4o-mini",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "duration_ms": 1000,
            "success": True,
        }
        defaults.update(kwargs)
        return AICallLog.objects.create(caller=caller, **defaults)

    def test_requires_authentication(self) -> None:
        self.client.force_authenticate(user=None)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_admin_forbidden(self) -> None:
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_allowed(self) -> None:
        staff = UserFactory(username="telemetry_staff", is_staff=True)
        self.client.force_authenticate(user=staff)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_summary_aggregation(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_log(
            AICallLog.CallerChoices.CLASSIFICATION_UI,
            prompt_tokens=100,
            completion_tokens=10,
            duration_ms=1000,
        )
        self._create_log(
            AICallLog.CallerChoices.CLASSIFICATION_UI,
            prompt_tokens=200,
            completion_tokens=20,
            duration_ms=2000,
        )
        self._create_log(
            AICallLog.CallerChoices.CHAT,
            success=False,
            error_type="TimeoutError",
            prompt_tokens=None,
            completion_tokens=None,
            duration_ms=3000,
        )

        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()

        summary = data["summary"]
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["success_count"], 2)
        self.assertEqual(summary["error_count"], 1)
        self.assertEqual(summary["avg_duration_ms"], 2000.0)
        self.assertEqual(summary["min_duration_ms"], 1000)
        self.assertEqual(summary["max_duration_ms"], 3000)
        # Token stats only cover rows with usage information
        self.assertEqual(summary["avg_prompt_tokens"], 150.0)
        self.assertEqual(summary["max_completion_tokens"], 20)

        # One row per distinct caller, no duplicates
        self.assertEqual(
            [row["caller"] for row in data["by_caller"]],
            ["chat", "classification_ui"],
        )
        callers = {row["caller"]: row for row in data["by_caller"]}
        self.assertEqual(callers["chat"]["count"], 1)
        self.assertEqual(callers["classification_ui"]["count"], 2)
        self.assertEqual(callers["classification_ui"]["sum_prompt_tokens"], 300)
        self.assertEqual(callers["classification_ui"]["sum_completion_tokens"], 30)

        self.assertEqual(len(data["series"]), 1)
        self.assertEqual(data["series"][0]["count"], 3)
        self.assertEqual(data["series"][0]["prompt_tokens"], 300)

    def test_period_filter(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_log(AICallLog.CallerChoices.CHAT)
        old = self._create_log(AICallLog.CallerChoices.CHAT)
        AICallLog.objects.filter(id=old.id).update(
            timestamp=timezone.now() - timedelta(days=40),
        )

        response = self.client.get(self.ENDPOINT, {"period": "day"})
        data = response.json()
        self.assertEqual(data["summary"]["count"], 1)

        response = self.client.get(self.ENDPOINT, {"period": "all"})
        data = response.json()
        self.assertEqual(data["summary"]["count"], 2)

    def test_weekly_interval_series(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_log(AICallLog.CallerChoices.CHAT)

        response = self.client.get(self.ENDPOINT, {"interval": "week"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(len(data["series"]), 1)


class TestAITelemetryErrorsEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/ai/telemetry/errors/"

    def setUp(self) -> None:
        super().setUp()
        self.user = UserFactory(username="errors_user")
        self.admin = UserFactory(username="errors_admin", superuser=True)

    def test_requires_authentication(self) -> None:
        self.client.force_authenticate(user=None)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_admin_forbidden(self) -> None:
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_recent_errors_newest_first(self) -> None:
        from paperless_ai.telemetry import record_ai_call

        self.client.force_authenticate(user=self.admin)
        # Start from a known-empty buffer so the test is order-independent
        from paperless_ai import telemetry

        telemetry._recent_errors.clear()

        record_ai_call(
            AICallLog.CallerChoices.CHAT,
            backend="openai",
            model="gpt-4o-mini",
            success=False,
            error_type="APIStatusError",
            error_message="429 rate limit exceeded",
            http_status=429,
        )
        record_ai_call(
            AICallLog.CallerChoices.CLASSIFICATION_UI,
            success=True,
        )
        record_ai_call(
            AICallLog.CallerChoices.CLASSIFICATION_UI,
            success=False,
            error_type="LLMTimeoutError",
            error_message="timed out",
        )

        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        errors = response.json()["errors"]
        # Only failures are listed, newest first
        self.assertEqual(
            [e["error_type"] for e in errors],
            ["LLMTimeoutError", "APIStatusError"],
        )
        self.assertEqual(errors[0]["caller"], "classification_ui")
        self.assertIsNone(errors[0]["http_status"])
        self.assertEqual(errors[1]["http_status"], 429)
        self.assertEqual(errors[1]["error_message"], "429 rate limit exceeded")

        # Cleanup so other tests never observe buffered errors
        telemetry._recent_errors.clear()


class TestCleanupAITelemetryTask(DirectoriesMixin, APITestCase):
    def _create_log(self) -> AICallLog:
        row = AICallLog.objects.create(
            caller=AICallLog.CallerChoices.CHAT,
            backend="ollama",
            model="llama3",
        )
        return row

    def test_deletes_old_rows_only(self) -> None:
        fresh = self._create_log()
        old = self._create_log()
        # auto_now_add resets on save, so update the timestamp via queryset
        AICallLog.objects.filter(id=old.id).update(
            timestamp=timezone.now() - timedelta(days=121),
        )

        cleanup_ai_telemetry()

        self.assertListEqual(
            list(AICallLog.objects.values_list("id", flat=True)),
            [fresh.id],
        )

    @override_settings(AI_TELEMETRY_RETENTION_DAYS=0)
    def test_zero_retention_keeps_everything(self) -> None:
        self._create_log()
        cleanup_ai_telemetry()
        self.assertEqual(AICallLog.objects.count(), 1)
