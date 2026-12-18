"""
Tests for the upload statistics aggregation API.
"""

import datetime

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from documents.models import Document
from paperless_testing.dirs import DirectoriesMixin
from paperless_testing.factories import UserFactory


class TestUploadStatsEndpoint(DirectoriesMixin, APITestCase):
    ENDPOINT = "/api/upload_stats/"

    def setUp(self) -> None:
        super().setUp()
        self.user = UserFactory(username="upload_user")
        self.admin = UserFactory(username="upload_admin", superuser=True)

    def _create_document(self, added_offset_days: int = 0, filename=None):
        added = timezone.now() - datetime.timedelta(days=added_offset_days)
        return Document.objects.create(
            title=f"Upload stats doc {added_offset_days}",
            content="test content",
            checksum=f"checksum{added_offset_days}{filename or ''}",
            filename=filename,
            added=added,
        )

    def _write_original(self, filename: str, size: int) -> None:
        path = self.dirs.originals_dir / filename
        path.write_bytes(b"x" * size)

    def test_requires_authentication(self) -> None:
        self.client.force_authenticate(user=None)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_admin_forbidden(self) -> None:
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_allowed(self) -> None:
        staff = UserFactory(username="upload_staff", is_staff=True)
        self.client.force_authenticate(user=staff)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_empty_response(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["summary"]["count"], 0)
        self.assertEqual(response.data["summary"]["total_size"], 0)
        self.assertEqual(response.data["series"], [])

    def test_series_counts_per_day(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_document(added_offset_days=0)
        self._create_document(added_offset_days=1)
        self._create_document(added_offset_days=1)

        response = self.client.get(self.ENDPOINT)
        series = {point["date"]: point["count"] for point in response.data["series"]}
        today = timezone.localdate()
        yesterday = today - datetime.timedelta(days=1)
        self.assertEqual(series.get(today.isoformat()), 1)
        self.assertEqual(series.get(yesterday.isoformat()), 2)
        self.assertEqual(response.data["summary"]["count"], 3)

    def test_period_filters_series(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_document(added_offset_days=0)
        self._create_document(added_offset_days=45)

        response = self.client.get(self.ENDPOINT, {"period": "month"})
        self.assertEqual(response.data["summary"]["count"], 1)
        for point in response.data["series"]:
            self.assertNotEqual(point["date"], "1970-01-01")

    def test_invalid_interval_ignored(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.ENDPOINT, {"interval": "bogus"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_total_size_from_originals_dir(self) -> None:
        self.client.force_authenticate(user=self.admin)
        doc = self._create_document(filename="0000001.pdf")
        self._write_original("0000001.pdf", 1234)

        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.data["summary"]["total_size"], 1234)
        self.assertEqual(response.data["summary"]["sized_count"], 1)

    def test_missing_original_file_counts_as_unsized(self) -> None:
        self.client.force_authenticate(user=self.admin)
        self._create_document(filename="0000002.pdf")

        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.data["summary"]["count"], 1)
        self.assertEqual(response.data["summary"]["total_size"], 0)
        self.assertEqual(response.data["summary"]["sized_count"], 0)

    def test_child_documents_excluded(self) -> None:
        self.client.force_authenticate(user=self.admin)
        root = self._create_document()
        Document.objects.create(
            title="Child version",
            content="child",
            checksum="childchecksum",
            root_document=root,
        )
        response = self.client.get(self.ENDPOINT)
        self.assertEqual(response.data["summary"]["count"], 1)
