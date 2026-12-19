import datetime
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from allauth.mfa import signals
from allauth.mfa.adapter import get_adapter as get_mfa_adapter
from allauth.mfa.base.internal.flows import delete_and_cleanup
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.flows import auto_generate_recovery_codes
from allauth.mfa.totp.internal import auth as totp_auth
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.auth.models import User
from django.contrib.staticfiles.storage import staticfiles_storage
from django.db.models.functions import Lower
from django.http import FileResponse
from django.http import HttpResponseBadRequest
from django.http import HttpResponseForbidden
from django.http import HttpResponseNotFound
from django.views.generic import View
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from drf_spectacular.utils import extend_schema_view
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError
from rest_framework.fields import BooleanField
from rest_framework.filters import OrderingFilter
from rest_framework.generics import GenericAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from documents.models import PaperlessTask
from documents.permissions import PaperlessModelPermissions
from documents.permissions import PaperlessObjectPermissions
from documents.tasks import llmindex_index
from paperless.config import AIConfig
from paperless.fields import is_obfuscated_password
from paperless.filters import GroupFilterSet
from paperless.filters import UserFilterSet
from paperless.models import ApplicationConfiguration
from paperless.models import LLMBackend
from paperless.serialisers import ApplicationConfigurationSerializer
from paperless.serialisers import GroupSerializer
from paperless.serialisers import PaperlessAuthTokenSerializer
from paperless.serialisers import ProfileSerializer
from paperless.serialisers import TOTPActivationSerializer
from paperless.serialisers import UserSerializer


class PaperlessObtainAuthTokenView(ObtainAuthToken):
    serializer_class = PaperlessAuthTokenSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


class StandardPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100000

    def _get_api_version(self) -> int:
        request = getattr(self, "request", None)
        default_version = settings.REST_FRAMEWORK["DEFAULT_VERSION"]
        return int(request.version if request else default_version)

    def _should_include_all(self) -> bool:
        # TODO: remove legacy `all` support when API v9 is dropped.
        return self._get_api_version() < 10

    def get_paginated_response(self, data):
        response_data = [
            ("count", self.page.paginator.count),
            ("next", self.get_next_link()),
            ("previous", self.get_previous_link()),
        ]
        if self._should_include_all():
            response_data.append(("all", self.get_all_result_ids()))
        response_data.append(("results", data))

        return Response(
            OrderedDict(response_data),
        )

    def get_all_result_ids(self):
        from documents.search import TantivyRelevanceList

        query = self.page.paginator.object_list
        if isinstance(query, TantivyRelevanceList):
            return query.get_all_ids()
        return self.page.paginator.object_list.values_list("pk", flat=True)

    def get_paginated_response_schema(self, schema):
        response_schema = super().get_paginated_response_schema(schema)
        if self._should_include_all():
            response_schema["properties"]["all"] = {
                "type": "array",
                "example": "[1, 2, 3]",
                "items": {"type": "integer"},
            }
        else:
            response_schema["properties"].pop("all", None)
        return response_schema


class FaviconView(View):
    def get(self, request, *args, **kwargs):
        try:
            path = Path(staticfiles_storage.path("paperless/img/favicon.ico"))
            return FileResponse(path.open("rb"), content_type="image/x-icon")
        except FileNotFoundError:
            return HttpResponseNotFound("favicon.ico not found")


class UserViewSet(ModelViewSet[User]):
    _BOOL_NOT_PROVIDED = object()
    model = User

    queryset = User.objects.exclude(
        username__in=["consumer", "AnonymousUser"],
    ).order_by(Lower("username"))

    serializer_class = UserSerializer
    pagination_class = StandardPagination
    permission_classes = (IsAuthenticated, PaperlessObjectPermissions)
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = UserFilterSet
    ordering_fields = ("username",)

    @staticmethod
    def _parse_requested_bool(data, key: str):
        if key not in data:
            return UserViewSet._BOOL_NOT_PROVIDED
        try:
            return BooleanField().to_internal_value(data.get(key))
        except ValidationError:
            # Let serializer validation report invalid values as 400 responses
            return UserViewSet._BOOL_NOT_PROVIDED

    def create(self, request, *args, **kwargs):
        requested_is_superuser = self._parse_requested_bool(
            request.data,
            "is_superuser",
        )
        requested_is_staff = self._parse_requested_bool(request.data, "is_staff")

        if not request.user.is_superuser:
            if requested_is_superuser is True:
                return HttpResponseForbidden(
                    "Superuser status can only be granted by a superuser",
                )
            if requested_is_staff is True:
                return HttpResponseForbidden(
                    "Staff status can only be granted by a superuser",
                )

        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        user_to_update: User = self.get_object()

        if not request.user.is_superuser and user_to_update.is_superuser:
            return HttpResponseForbidden(
                "Superusers can only be modified by other superusers",
            )

        requested_is_superuser = self._parse_requested_bool(
            request.data,
            "is_superuser",
        )
        requested_is_staff = self._parse_requested_bool(request.data, "is_staff")

        if (
            not request.user.is_superuser
            and requested_is_superuser is not self._BOOL_NOT_PROVIDED
            and requested_is_superuser != user_to_update.is_superuser
        ):
            return HttpResponseForbidden(
                "Superuser status can only be changed by a superuser",
            )
        if (
            not request.user.is_superuser
            and requested_is_staff is not self._BOOL_NOT_PROVIDED
            and requested_is_staff != user_to_update.is_staff
        ):
            return HttpResponseForbidden(
                "Staff status can only be changed by a superuser",
            )
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        user_to_delete: User = self.get_object()

        if not request.user.is_superuser and user_to_delete.is_superuser:
            return HttpResponseForbidden(
                "Superusers can only be deleted by other superusers",
            )

        return super().destroy(request, *args, **kwargs)

    @extend_schema(
        request=None,
        responses={
            200: OpenApiTypes.BOOL,
            404: OpenApiTypes.STR,
        },
    )
    @action(detail=True, methods=["post"])
    def deactivate_totp(self, request, pk=None):
        request_user = request.user
        user = User.objects.get(pk=pk)
        if not request_user.is_superuser and request_user != user:
            return HttpResponseForbidden(
                "You do not have permission to deactivate TOTP for this user",
            )
        authenticator = Authenticator.objects.filter(
            user=user,
            type=Authenticator.Type.TOTP,
        ).first()
        if authenticator is not None:
            delete_and_cleanup(request, authenticator)
            return Response(data=True)
        else:
            return HttpResponseNotFound("TOTP not found")


class GroupViewSet(ModelViewSet[Group]):
    model = Group

    queryset = Group.objects.order_by(Lower("name"))

    serializer_class = GroupSerializer
    pagination_class = StandardPagination
    permission_classes = (IsAuthenticated, PaperlessObjectPermissions)
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = GroupFilterSet
    ordering_fields = ("name",)


class ProfileView(GenericAPIView[Any]):
    """
    User profile view, only available when logged in
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ProfileSerializer

    def get(self, request, *args, **kwargs):
        user = self.request.user

        serializer = self.get_serializer(data=request.data)
        return Response(serializer.to_representation(user))

    def patch(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = self.request.user if hasattr(self.request, "user") else None

        password = serializer.validated_data.pop("password", None)
        if password and not is_obfuscated_password(password):
            user.set_password(password)
            user.save()

        for key, value in serializer.validated_data.items():
            setattr(user, key, value)
        user.save()

        return Response(serializer.to_representation(user))


@extend_schema_view(
    get=extend_schema(
        description="Generate a new TOTP secret, its otpauth URL and a QR code",
        responses={
            (200, "application/json"): inline_serializer(
                name="TotpSetup",
                fields={
                    "url": serializers.CharField(),
                    "qr_svg": serializers.CharField(help_text="QR code as an SVG"),
                    "secret": serializers.CharField(),
                },
            ),
        },
    ),
    post=extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "secret": {"type": "string"},
                    "code": {"type": "string"},
                },
                "required": ["secret", "code"],
            },
        },
        responses={
            (200, "application/json"): inline_serializer(
                name="TotpActivation",
                fields={
                    "success": serializers.BooleanField(),
                    "recovery_codes": serializers.ListField(
                        child=serializers.CharField(),
                        allow_null=True,
                        help_text="Only returned when the code was valid",
                    ),
                },
            ),
        },
    ),
    delete=extend_schema(
        responses={
            (200, "application/json"): OpenApiTypes.BOOL,
            404: OpenApiTypes.STR,
        },
    ),
)
class TOTPView(GenericAPIView[Any]):
    """
    TOTP views
    """

    permission_classes = [IsAuthenticated]
    serializer_class = TOTPActivationSerializer

    def get(self, request, *args, **kwargs):
        """
        Generates a new TOTP secret and returns the URL and SVG
        """
        user = self.request.user
        mfa_adapter = get_mfa_adapter()
        secret = totp_auth.get_totp_secret(regenerate=True)
        url = mfa_adapter.build_totp_url(user, secret)
        svg = mfa_adapter.build_totp_svg(url)
        return Response(
            {
                "url": url,
                "qr_svg": svg,
                "secret": secret,
            },
        )

    def post(self, request, *args, **kwargs):
        """
        Validates a TOTP code and activates the TOTP authenticator
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        secret = serializer.validated_data["secret"]
        valid = totp_auth.validate_totp_code(
            secret,
            serializer.validated_data["code"],
        )
        recovery_codes = None
        if valid:
            auth = totp_auth.TOTP.activate(
                request.user,
                secret,
            ).instance
            signals.authenticator_added.send(
                sender=Authenticator,
                request=request,
                user=request.user,
                authenticator=auth,
            )
            rc_auth: Authenticator = auto_generate_recovery_codes(request)
            if rc_auth:
                recovery_codes = rc_auth.wrap().get_unused_codes()
        return Response(
            {
                "success": valid,
                "recovery_codes": recovery_codes,
            },
        )

    def delete(self, request, *args, **kwargs):
        """
        Deactivates the TOTP authenticator
        """
        user = self.request.user
        authenticator = Authenticator.objects.filter(
            user=user,
            type=Authenticator.Type.TOTP,
        ).first()
        if authenticator is not None:
            delete_and_cleanup(request, authenticator)
            return Response(data=True)
        else:
            return HttpResponseNotFound("TOTP not found")


@extend_schema_view(
    post=extend_schema(
        request={
            "application/json": None,
        },
        responses={
            (200, "application/json"): OpenApiTypes.STR,
        },
    ),
)
class GenerateAuthTokenView(GenericAPIView[Any]):
    """
    Generates (or re-generates) an auth token, requires a logged in user
    unlike the default DRF endpoint
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        user = self.request.user

        existing_token = Token.objects.filter(user=user).first()
        if existing_token is not None:
            existing_token.delete()
        token = Token.objects.create(user=user)
        return Response(
            token.key,
        )


@extend_schema_view(
    list=extend_schema(
        description="Get the application configuration",
        external_docs={
            "description": "Application Configuration",
            "url": "https://docs.paperless-ngx.com/configuration/",
        },
    ),
)
class ApplicationConfigurationViewSet(ModelViewSet[ApplicationConfiguration]):
    model = ApplicationConfiguration

    queryset = ApplicationConfiguration.objects

    serializer_class = ApplicationConfigurationSerializer
    permission_classes = (IsAuthenticated, PaperlessModelPermissions)

    @extend_schema(exclude=True)
    def create(self, request, *args, **kwargs):
        return Response(status=405)  # Not Allowed

    @extend_schema(
        request=inline_serializer(
            "LLMConnectionTestRequest",
            {
                "llm_backend": serializers.CharField(required=False),
                "llm_model": serializers.CharField(required=False),
                "llm_api_key": serializers.CharField(required=False),
                "llm_endpoint": serializers.CharField(required=False),
                "llm_request_timeout": serializers.IntegerField(required=False),
                "llm_temperature": serializers.FloatField(required=False),
                "llm_extra_params": serializers.DictField(required=False),
                "llm_extra_instructions": serializers.CharField(required=False),
                "deep": serializers.BooleanField(required=False),
            },
        ),
        responses={
            (200, "application/json"): inline_serializer(
                "LLMConnectionTestResponse",
                {
                    "success": serializers.BooleanField(),
                    "message": serializers.CharField(),
                },
            ),
        },
    )
    @action(detail=False, methods=["post"], url_path="test-connection")
    def test_llm_connection(self, request, *args, **kwargs):
        """
        Tests the connection to the configured LLM backend. Values in the
        request body override the stored configuration, so unsaved edits can
        be tested without saving them first.

        With ``deep=true`` a minimal chat completion is generated instead of
        only listing models (for OpenAI-like backends) or checking the model
        list (for Ollama). The deep completion also uses the configured
        temperature and extra parameters, so a bad parameter combination is
        detected before it breaks document classification.
        """
        from paperless_ai.connection import LLMConnectionError
        from paperless_ai.connection import test_llm_connection

        ai_config = AIConfig()
        data = request.data if isinstance(request.data, dict) else {}

        def _effective(key: str):
            value = data.get(key)
            if value in (None, ""):
                return getattr(ai_config, key)
            # A masked key means "keep the stored value"
            if (
                key == "llm_api_key"
                and isinstance(value, str)
                and is_obfuscated_password(value)
            ):
                return getattr(ai_config, key)
            return value

        backend = _effective("llm_backend")
        if backend not in LLMBackend.values:
            return Response(
                {
                    "success": False,
                    "message": f"Unsupported LLM backend: {backend}",
                },
                status=400,
            )

        timeout_value = data.get("llm_request_timeout")
        if isinstance(timeout_value, (int, float)) and 0 < timeout_value <= 3600:
            timeout = timeout_value
        else:
            timeout = ai_config.llm_request_timeout

        from paperless.models import AICallLog
        from paperless_ai.telemetry import record_ai_call

        start = time.monotonic()
        model = _effective("llm_model") or ""
        try:
            message = test_llm_connection(
                backend=backend,
                model=_effective("llm_model"),
                api_key=_effective("llm_api_key"),
                endpoint=_effective("llm_endpoint"),
                timeout=timeout,
                allow_internal=ai_config.llm_allow_internal_endpoints,
                deep=bool(data.get("deep")),
                temperature=_effective("llm_temperature"),
                extra_params=_effective("llm_extra_params"),
            )
        except LLMConnectionError as exc:
            record_ai_call(
                AICallLog.CallerChoices.CONNECTION_TEST,
                backend=backend or "",
                model=model,
                duration_ms=int((time.monotonic() - start) * 1000),
                success=False,
                error_type="LLMConnectionError",
                error_message=str(exc),
                user=request.user,
            )
            return Response({"success": False, "message": str(exc)})
        record_ai_call(
            AICallLog.CallerChoices.CONNECTION_TEST,
            backend=backend or "",
            model=model,
            duration_ms=int((time.monotonic() - start) * 1000),
            user=request.user,
        )
        return Response({"success": True, "message": message})

    @extend_schema(
        request=inline_serializer(
            "EmbeddingConnectionTestRequest",
            {
                "kind": serializers.CharField(required=False),
                "deep": serializers.BooleanField(required=False),
                "llm_embedding_backend": serializers.CharField(required=False),
                "llm_embedding_model": serializers.CharField(required=False),
                "llm_embedding_api_key": serializers.CharField(required=False),
                "llm_embedding_endpoint": serializers.CharField(required=False),
            },
        ),
        responses={
            (200, "application/json"): inline_serializer(
                "EmbeddingConnectionTestResponse",
                {
                    "success": serializers.BooleanField(),
                    "message": serializers.CharField(),
                },
            ),
        },
    )
    @action(detail=False, methods=["post"], url_path="test-embedding-connection")
    def test_embedding_connection(self, request, *args, **kwargs):
        """
        Tests the connection to the configured embedding backend, including
        whether the configured embedding model actually produces embeddings.
        Values in the request body override the stored configuration.
        """
        from paperless_ai.connection import LLMConnectionError
        from paperless_ai.connection import test_embedding_connection

        ai_config = AIConfig()
        data = request.data if isinstance(request.data, dict) else {}

        def _effective(key: str):
            value = data.get(key)
            if value in (None, ""):
                return getattr(ai_config, key)
            # A masked key means "keep the stored value"
            if (
                key == "llm_embedding_api_key"
                and isinstance(value, str)
                and is_obfuscated_password(value)
            ):
                return getattr(ai_config, key)
            return value

        backend = _effective("llm_embedding_backend")
        if backend not in LLMBackend.values:
            return Response(
                {
                    "success": False,
                    "message": f"Unsupported embedding backend: {backend}",
                },
                status=400,
            )

        timeout_value = data.get("llm_request_timeout")
        if isinstance(timeout_value, (int, float)) and 0 < timeout_value <= 3600:
            timeout = timeout_value
        else:
            timeout = ai_config.llm_request_timeout

        try:
            message = test_embedding_connection(
                backend=backend,
                model=_effective("llm_embedding_model"),
                api_key=(_effective("llm_embedding_api_key") or ai_config.llm_api_key),
                endpoint=(
                    _effective("llm_embedding_endpoint") or ai_config.llm_endpoint
                ),
                timeout=timeout,
                allow_internal=ai_config.llm_allow_internal_endpoints,
                deep=bool(data.get("deep")),
            )
        except LLMConnectionError as exc:
            return Response({"success": False, "message": str(exc)})
        return Response({"success": True, "message": message})

    @extend_schema(
        request=inline_serializer(
            "LLMModelListRequest",
            {
                "kind": serializers.CharField(required=False),
                "llm_backend": serializers.CharField(required=False),
                "llm_api_key": serializers.CharField(required=False),
                "llm_endpoint": serializers.CharField(required=False),
                "llm_embedding_backend": serializers.CharField(required=False),
                "llm_embedding_api_key": serializers.CharField(required=False),
                "llm_embedding_endpoint": serializers.CharField(required=False),
            },
        ),
        responses={
            (200, "application/json"): inline_serializer(
                "LLMModelListResponse",
                {
                    "models": serializers.ListField(child=serializers.CharField()),
                    "message": serializers.CharField(required=False),
                },
            ),
        },
    )
    @action(detail=False, methods=["post"], url_path="list-models")
    def list_llm_models(self, request, *args, **kwargs):
        """
        Lists the models available at the configured LLM endpoints.
        kind='embedding' queries the embedding endpoint, anything else the
        chat LLM endpoint. Values in the request body override the stored
        configuration, so unsaved edits can be queried without saving.
        """
        from paperless_ai.connection import LLMConnectionError
        from paperless_ai.connection import list_llm_models

        ai_config = AIConfig()
        data = request.data if isinstance(request.data, dict) else {}

        def _effective(key: str):
            value = data.get(key)
            if value in (None, ""):
                return getattr(ai_config, key)
            # A masked key means "keep the stored value"
            if (
                key.endswith("_api_key")
                and isinstance(value, str)
                and is_obfuscated_password(value)
            ):
                return getattr(ai_config, key)
            return value

        if data.get("kind") == "embedding":
            backend = _effective("llm_embedding_backend")
            endpoint = _effective("llm_embedding_endpoint") or ai_config.llm_endpoint
            api_key = (
                _effective("llm_embedding_api_key")
                or _effective("llm_api_key")
                or ai_config.llm_api_key
            )
        else:
            backend = _effective("llm_backend")
            endpoint = _effective("llm_endpoint")
            api_key = _effective("llm_api_key")

        timeout_value = data.get("llm_request_timeout")
        if isinstance(timeout_value, (int, float)) and 0 < timeout_value <= 3600:
            timeout = timeout_value
        else:
            timeout = ai_config.llm_request_timeout

        try:
            models = list_llm_models(
                backend=backend,
                api_key=api_key,
                endpoint=endpoint,
                timeout=timeout,
                allow_internal=ai_config.llm_allow_internal_endpoints,
            )
        except LLMConnectionError as exc:
            return Response({"models": [], "message": str(exc)})
        return Response({"models": models})

    def perform_update(self, serializer):
        old_instance = ApplicationConfiguration.objects.all().first()
        old_llm_embedding_backend = (
            old_instance.llm_embedding_backend or settings.LLM_EMBEDDING_BACKEND
        )
        old_llm_embedding_chunk_size = (
            old_instance.llm_embedding_chunk_size or settings.LLM_EMBEDDING_CHUNK_SIZE
        )
        old_llm_embedding_endpoint = (
            old_instance.llm_embedding_endpoint or settings.LLM_EMBEDDING_ENDPOINT
        )
        old_llm_embedding_model = (
            old_instance.llm_embedding_model or settings.LLM_EMBEDDING_MODEL
        )
        old_llm_context_size = (
            old_instance.llm_context_size or settings.LLM_CONTEXT_SIZE
        )

        new_instance: ApplicationConfiguration = serializer.save()
        new_llm_embedding_backend = (
            new_instance.llm_embedding_backend or settings.LLM_EMBEDDING_BACKEND
        )
        new_ai_enabled = (
            new_instance.ai_enabled
            if new_instance.ai_enabled is not None
            else settings.AI_ENABLED
        )
        new_ai_index_enabled = bool(
            new_ai_enabled and new_llm_embedding_backend,
        )
        new_llm_embedding_chunk_size = (
            new_instance.llm_embedding_chunk_size or settings.LLM_EMBEDDING_CHUNK_SIZE
        )
        new_llm_embedding_endpoint = (
            new_instance.llm_embedding_endpoint or settings.LLM_EMBEDDING_ENDPOINT
        )
        new_llm_embedding_model = (
            new_instance.llm_embedding_model or settings.LLM_EMBEDDING_MODEL
        )
        new_llm_context_size = (
            new_instance.llm_context_size or settings.LLM_CONTEXT_SIZE
        )

        embedding_config_changed = (
            old_llm_embedding_backend != new_llm_embedding_backend
            or old_llm_embedding_chunk_size != new_llm_embedding_chunk_size
            or old_llm_embedding_endpoint != new_llm_embedding_endpoint
            or old_llm_embedding_model != new_llm_embedding_model
            or old_llm_context_size != new_llm_context_size
        )
        from paperless_ai.indexing import llm_index_exists

        rebuild_needed = new_ai_index_enabled and (
            not llm_index_exists() or embedding_config_changed
        )

        if rebuild_needed:
            llmindex_index.apply_async(
                kwargs={"rebuild": True},
                headers={"trigger_source": PaperlessTask.TriggerSource.SYSTEM},
            )


@extend_schema_view(
    post=extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                },
                "required": ["id"],
            },
        },
        responses={
            (200, "application/json"): OpenApiTypes.INT,
            400: OpenApiTypes.STR,
        },
    ),
)
class DisconnectSocialAccountView(GenericAPIView[Any]):
    """
    Disconnects a social account provider from the user account
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        user = self.request.user

        try:
            account = user.socialaccount_set.get(pk=request.data["id"])
            account_id = account.id
            account.delete()
            return Response(account_id)
        except SocialAccount.DoesNotExist:
            return HttpResponseBadRequest("Social account not found")


@extend_schema_view(
    get=extend_schema(
        responses={
            (200, "application/json"): inline_serializer(
                name="SocialAccountProvider",
                fields={
                    "name": serializers.CharField(),
                    "login_url": serializers.CharField(),
                },
                many=True,
            ),
        },
    ),
)
class SocialAccountProvidersView(GenericAPIView[Any]):
    """
    List of social account providers
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        adapter = get_adapter()
        providers = adapter.list_providers(request)
        resp = [
            {"name": p.name, "login_url": p.get_login_url(request, process="connect")}
            for p in providers
            if p.id != "openid"
        ]

        for openid_provider in filter(lambda p: p.id == "openid", providers):
            resp += [
                {
                    "name": b["name"],
                    "login_url": openid_provider.get_login_url(
                        request,
                        process="connect",
                        openid=b["openid_url"],
                    ),
                }
                for b in openid_provider.get_brands()
            ]

        return Response(sorted(resp, key=lambda p: p["name"]))


@extend_schema(
    responses={
        (200, "application/json"): inline_serializer(
            "AITelemetryResponse",
            {
                "summary": serializers.DictField(),
                "by_caller": serializers.ListField(child=serializers.DictField()),
                "series": serializers.ListField(child=serializers.DictField()),
                "retention_days": serializers.IntegerField(),
            },
        ),
    },
)
class AITelemetryView(APIView):
    """
    Aggregated AI usage telemetry for administrators. Only metadata counts
    are returned, never document content or prompts.
    """

    permission_classes = (IsAuthenticated,)

    def _is_admin(self, user) -> bool:
        return (
            user is not None
            and user.is_active
            and (
                getattr(user, "is_superuser", False) or getattr(user, "is_staff", False)
            )
        )

    def get(self, request, *args, **kwargs):
        if not self._is_admin(request.user):
            return Response(status=403)

        from django.conf import settings
        from django.db.models import Avg
        from django.db.models import Count
        from django.db.models import Max
        from django.db.models import Min
        from django.db.models import Q
        from django.db.models import Sum
        from django.db.models.functions import TruncDay
        from django.db.models.functions import TruncWeek
        from django.utils import timezone

        from paperless.models import AICallLog

        success_q = Q(success=True)

        period = request.query_params.get("period", "all")
        interval = request.query_params.get("interval", "day")

        queryset = AICallLog.objects.all()
        now = timezone.now()
        if period == "day":
            queryset = queryset.filter(timestamp__gte=now - datetime.timedelta(days=1))
        elif period == "week":
            queryset = queryset.filter(timestamp__gte=now - datetime.timedelta(weeks=1))
        elif period == "month":
            queryset = queryset.filter(timestamp__gte=now - datetime.timedelta(days=30))

        def _stats(qs):
            agg = qs.aggregate(
                count=Count("id"),
                success_count=Count("id", filter=success_q),
                avg_duration_ms=Avg("duration_ms"),
                min_duration_ms=Min("duration_ms"),
                max_duration_ms=Max("duration_ms"),
                avg_prompt_tokens=Avg("prompt_tokens"),
                min_prompt_tokens=Min("prompt_tokens"),
                max_prompt_tokens=Max("prompt_tokens"),
                sum_prompt_tokens=Sum("prompt_tokens"),
                avg_completion_tokens=Avg("completion_tokens"),
                min_completion_tokens=Min("completion_tokens"),
                max_completion_tokens=Max("completion_tokens"),
                sum_completion_tokens=Sum("completion_tokens"),
            )
            agg["error_count"] = agg["count"] - (agg["success_count"] or 0)
            return {
                key: round(value, 1) if isinstance(value, float) else value
                for key, value in agg.items()
            }

        summary = _stats(queryset)

        # .values("caller") alone yields one row per record, so select the
        # distinct caller values explicitly before aggregating per caller.
        by_caller = [
            {"caller": caller, **_stats(queryset.filter(caller=caller))}
            for caller in queryset.order_by("caller")
            .values_list(
                "caller",
                flat=True,
            )
            .distinct()
        ]

        trunc = TruncWeek if interval == "week" else TruncDay
        series_rows = (
            queryset.annotate(date=trunc("timestamp"))
            .values("date")
            .annotate(
                count=Count("id"),
                success_count=Count("id", filter=success_q),
                avg_duration_ms=Avg("duration_ms"),
                prompt_tokens=Sum("prompt_tokens"),
                completion_tokens=Sum("completion_tokens"),
            )
            .order_by("date")
        )
        series = [
            {
                # Trunc* may yield a date or a datetime depending on backend
                "date": (
                    row["date"].date().isoformat()
                    if hasattr(row["date"], "date")
                    else str(row["date"])
                ),
                "count": row["count"],
                "success_count": row["success_count"],
                "avg_duration_ms": (
                    round(row["avg_duration_ms"], 1)
                    if row["avg_duration_ms"] is not None
                    else None
                ),
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
            }
            for row in series_rows
        ]

        return Response(
            {
                "summary": summary,
                "by_caller": by_caller,
                "series": series,
                "retention_days": settings.AI_TELEMETRY_RETENTION_DAYS,
            },
        )


@extend_schema(
    responses={
        (200, "application/json"): inline_serializer(
            "UploadStatsResponse",
            {
                "summary": serializers.DictField(),
                "series": serializers.ListField(child=serializers.DictField()),
            },
        ),
    },
)
class UploadStatsView(APIView):
    """
    Upload statistics for administrators: how many documents were added per
    day/week/month plus total original file sizes. Sizes come from a single
    directory walk over the originals, so the total is always up to date
    without a per-document filesystem stat.
    """

    permission_classes = (IsAuthenticated,)

    def _is_admin(self, user) -> bool:
        return (
            user is not None
            and user.is_active
            and (
                getattr(user, "is_superuser", False) or getattr(user, "is_staff", False)
            )
        )

    def _originals_sizes(self) -> dict[str, int]:
        originals_dir = Path(settings.ORIGINALS_DIR)
        if not originals_dir.is_dir():
            return {}
        sizes: dict[str, int] = {}
        for entry in originals_dir.iterdir():
            try:
                if entry.is_file():
                    sizes[entry.name] = entry.stat().st_size
            except OSError:
                # Skip files that vanished or cannot be stat'ed (e.g. races
                # with the consumer); they simply count as missing size info.
                continue
        # Documents renamed via their file_type suffix (e.g. 0001040.pdf) do
        # not match the stored filename; match by numeric prefix as fallback.
        by_stem: dict[str, int] = {}
        for name, size in sizes.items():
            stem = name.split(".")[0]
            by_stem.setdefault(stem, size)
        return {**sizes, **{f"__stem__{k}": v for k, v in by_stem.items()}}

    def get(self, request, *args, **kwargs):
        if not self._is_admin(request.user):
            return Response(status=403)

        from django.db.models import Count
        from django.db.models.functions import TruncDay
        from django.db.models.functions import TruncMonth
        from django.db.models.functions import TruncWeek
        from django.utils import timezone

        from documents.models import Document

        period = request.query_params.get("period", "all")
        interval = request.query_params.get("interval", "day")

        documents = Document.objects.filter(root_document__isnull=True)
        now = timezone.now()
        if period == "day":
            documents = documents.filter(added__gte=now - datetime.timedelta(days=1))
        elif period == "week":
            documents = documents.filter(added__gte=now - datetime.timedelta(weeks=1))
        elif period == "month":
            documents = documents.filter(added__gte=now - datetime.timedelta(days=30))

        trunc = {
            "day": TruncDay,
            "week": TruncWeek,
            "month": TruncMonth,
        }.get(interval, TruncDay)
        series_rows = (
            documents.annotate(date=trunc("added"))
            .values("date")
            .annotate(count=Count("id"))
            .order_by("date")
        )
        series = [
            {
                # Trunc* may yield a date or a datetime depending on backend
                "date": (
                    row["date"].date().isoformat()
                    if hasattr(row["date"], "date")
                    else str(row["date"])
                ),
                "count": row["count"],
            }
            for row in series_rows
        ]

        totals = documents.aggregate(count=Count("id"))
        total_count = totals["count"]

        # Total original size: one directory walk, matched to visible
        # documents via the stored (or fallback) media filename.
        sizes = self._originals_sizes()
        total_size = 0
        sized_count = 0
        # Plain distinct(): .distinct("filename") would emit DISTINCT ON,
        # which SQLite (tests) does not support.
        for filename in documents.values_list("filename", flat=True).distinct():
            if filename is None:
                continue
            size = sizes.get(filename)
            if size is None:
                size = sizes.get(f"__stem__{Path(filename).name.split('.')[0]}")
            if size is not None:
                total_size += size
                sized_count += 1

        return Response(
            {
                "summary": {
                    "count": total_count,
                    "total_size": total_size,
                    "sized_count": sized_count,
                },
                "series": series,
            },
        )


@extend_schema(
    responses={
        (200, "application/json"): inline_serializer(
            "AITelemetryErrorsResponse",
            {"errors": serializers.ListField(child=serializers.DictField())},
        ),
    },
)
class AITelemetryErrorsView(APIView):
    """
    Recent AI call errors for administrators. The list lives in memory
    only (per process) and is cleared on restart, so it is a debugging
    aid, not an audit log.
    """

    permission_classes = (IsAuthenticated,)

    def get(self, request, *args, **kwargs):
        if not (
            request.user is not None
            and request.user.is_active
            and (
                getattr(request.user, "is_superuser", False)
                or getattr(request.user, "is_staff", False)
            )
        ):
            return Response(status=403)

        from paperless_ai.telemetry import get_recent_ai_errors

        return Response({"errors": get_recent_ai_errors()})


@extend_schema(exclude=True)
class ApiNotFoundView(APIView):
    """
    A JSON 404 for any /api/ URL that no other route matches. Without this, those
    URLs fall through to the frontend catch-all, which answers a redirect to the
    login page or the single page app, never an error an API client can read.
    """

    authentication_classes = ()
    permission_classes = ()

    def initial(self, request, *args, **kwargs):
        raise NotFound
