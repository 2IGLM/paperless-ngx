"""
Tests for AI telemetry recording and token extraction.
"""

from dataclasses import dataclass
from dataclasses import field
from unittest.mock import patch

from django.test import TestCase

from paperless.models import AICallLog
from paperless_testing.factories import UserFactory


@dataclass
class FakeChatResponse:
    additional_kwargs: dict = field(default_factory=dict)
    raw: object = None


class TestExtractTokenCounts(TestCase):
    def test_openai_additional_kwargs(self) -> None:
        from paperless_ai.telemetry import extract_token_counts

        response = FakeChatResponse(
            additional_kwargs={
                "prompt_tokens": 120,
                "completion_tokens": 45,
                "total_tokens": 165,
            },
        )
        self.assertEqual(extract_token_counts(response), (120, 45))

    def test_ollama_raw_eval_counts(self) -> None:
        from paperless_ai.telemetry import extract_token_counts

        response = FakeChatResponse(
            raw={"prompt_eval_count": 300, "eval_count": 88},
        )
        self.assertEqual(extract_token_counts(response), (300, 88))

    def test_ollama_raw_usage_dict(self) -> None:
        from paperless_ai.telemetry import extract_token_counts

        response = FakeChatResponse(
            raw={
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
                "prompt_eval_count": 50,
                "eval_count": 10,
            },
        )
        self.assertEqual(extract_token_counts(response), (50, 10))

    def test_no_usage_information(self) -> None:
        from paperless_ai.telemetry import extract_token_counts

        response = FakeChatResponse(additional_kwargs={}, raw="some text")
        self.assertEqual(extract_token_counts(response), (None, None))


class TestRecordAICall(TestCase):
    def setUp(self) -> None:
        self.user = UserFactory()

    def test_records_row(self) -> None:
        from paperless_ai.telemetry import record_ai_call

        record_ai_call(
            AICallLog.CallerChoices.CLASSIFICATION_UI,
            backend="openai",
            model="gpt-4o-mini",
            prompt_tokens=10,
            completion_tokens=5,
            duration_ms=123,
            success=True,
            user=self.user,
        )
        self.assertEqual(AICallLog.objects.count(), 1)
        row = AICallLog.objects.get()
        self.assertEqual(row.caller, "classification_ui")
        self.assertEqual(row.prompt_tokens, 10)
        self.assertEqual(row.completion_tokens, 5)
        self.assertEqual(row.duration_ms, 123)
        self.assertTrue(row.success)
        self.assertEqual(row.user, self.user)

    def test_truncates_long_model_and_error_type(self) -> None:
        from paperless_ai.telemetry import record_ai_call

        record_ai_call(
            AICallLog.CallerChoices.CHAT,
            model="m" * 300,
            success=False,
            error_type="e" * 300,
        )
        row = AICallLog.objects.get()
        self.assertEqual(len(row.model), 128)
        self.assertEqual(len(row.error_type), 64)

    def test_failure_is_swallowed(self) -> None:
        from paperless_ai.telemetry import record_ai_call

        with patch.object(AICallLog.objects, "create", side_effect=RuntimeError("db")):
            # Must not raise: telemetry must never break the AI call.
            record_ai_call(AICallLog.CallerChoices.CONNECTION_TEST)
