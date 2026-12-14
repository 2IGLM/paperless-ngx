import logging
import re
from datetime import date
from datetime import datetime
from typing import Any
from typing import TypeVar

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from documents.models import Correspondent
from documents.models import CustomField
from documents.models import CustomFieldInstance
from documents.models import Document
from documents.models import DocumentType
from documents.models import MatchingModel
from documents.models import StoragePath
from documents.models import Tag
from documents.models import WorkflowAction
from documents.validators import monetary_validator
from paperless.config import AIConfig
from paperless.models import AICallLog
from paperless_ai.ai_classifier import get_ai_document_classification
from paperless_ai.ai_classifier import get_llm_output_language
from paperless_ai.matching import extract_unmatched_names
from paperless_ai.matching import match_correspondents_by_name
from paperless_ai.matching import match_document_types_by_name
from paperless_ai.matching import match_storage_paths_by_name
from paperless_ai.matching import match_tags_by_name
from paperless_ai.matching import resolve_correspondent_ids
from paperless_ai.matching import resolve_document_type_ids
from paperless_ai.matching import resolve_storage_path_ids
from paperless_ai.matching import resolve_tag_ids

logger = logging.getLogger("paperless.workflows.ai")

AISuggestionField = WorkflowAction.AISuggestionField
ObjT = TypeVar("ObjT", bound=MatchingModel)

TRUE_VALUES = {"true", "yes", "1", "ja", "wahr"}
FALSE_VALUES = {"false", "no", "0", "nein", "falsch"}

# Tags use m2m relation instead
DIRECT_FIELDS: dict[str, str] = {
    AISuggestionField.TITLE: "title",
    AISuggestionField.CORRESPONDENT: "correspondent",
    AISuggestionField.DOCUMENT_TYPE: "document_type",
    AISuggestionField.STORAGE_PATH: "storage_path",
    AISuggestionField.CREATED: "created",
}


def resolve_date(dates: list[str]) -> date | None:
    """
    First usable date out of the suggestions, which are expected as
    YYYY-MM-DD. Document.created is a DateField, so only one can be applied.
    """
    for value in dates:
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            logger.debug("Ignoring unparsable suggested date %s", value)
    return None


def resolve_object(
    model: type[ObjT],
    names: list[str],
    matched: list[ObjT],
    *,
    create_missing: bool,
    owner: User | None,
) -> ObjT | None:
    """
    Single object from a suggestion list. The best match if there was one, else
    optionally a newly-created object. StoragePaths are excluded.
    """
    if matched:
        return matched[0]

    if not create_missing or model is StoragePath:
        return None

    unmatched = extract_unmatched_names(names, matched)
    if not unmatched:
        return None

    # (name, owner) is what MatchingModel is unique on
    obj, created = model.objects.get_or_create(
        name=unmatched[0][:128],
        owner=owner,
    )
    if created:
        logger.info("Created %s '%s' from AI suggestion", model.__name__, obj.name)
    return obj


def resolve_tags(
    names: list[str],
    matched: list[Tag],
    *,
    create_missing: bool,
    owner: User | None,
) -> list[Tag]:
    """
    Matched tags, plus newly created ones if create_missing is set.
    """
    tags = list(matched)
    if not create_missing:
        return tags

    for name in extract_unmatched_names(names, matched):
        tag, created = Tag.objects.get_or_create(
            name=name[:128],
            owner=owner,
        )
        if created:
            logger.info("Created tag '%s' from AI suggestion", tag.name)
        tags.append(tag)
    return tags


def cast_custom_field_value(field: CustomField, raw_value: Any) -> Any:
    """
    Convert a raw AI suggestion into the typed value a CustomFieldInstance
    stores for the field's data type, or None when it does not fit.
    """
    if raw_value is None:
        return None
    if isinstance(raw_value, bool):
        raw_value = "true" if raw_value else "false"
    if not isinstance(raw_value, (int, float)):
        value = str(raw_value).strip()
        if not value:
            return None
    else:
        value = raw_value
    data_type = field.data_type
    try:
        if data_type == CustomField.FieldDataType.SELECT:
            options = (field.extra_data or {}).get("select_options", [])
            for option in options:
                if str(option.get("label", "")).lower() == str(value).lower():
                    return str(option["id"])
            return None
        if data_type == CustomField.FieldDataType.BOOL:
            lowered = str(value).strip().lower()
            if lowered in TRUE_VALUES:
                return True
            if lowered in FALSE_VALUES:
                return False
            return None
        if data_type == CustomField.FieldDataType.DATE:
            match = re.search(r"\d{4}-\d{2}-\d{2}", str(value))
            if not match:
                return None
            return datetime.strptime(match.group(), "%Y-%m-%d").date()
        if data_type == CustomField.FieldDataType.INT:
            return int(str(value).strip())
        if data_type == CustomField.FieldDataType.FLOAT:
            return float(str(value).strip())
        if data_type == CustomField.FieldDataType.MONETARY:
            text = str(value).strip()
            try:
                monetary_validator(text)
                return text
            except ValidationError:
                try:
                    return f"{float(text):.2f}"
                except ValueError:
                    return None
        text = str(value).strip()
        if data_type == CustomField.FieldDataType.URL:
            URLValidator()(text)
            return text
        # value_text is a CharField(max_length=128)
        return text[:128]
    except (TypeError, ValueError, ValidationError):
        return None


def apply_custom_field_suggestions(
    document: Document,
    suggestions_map: dict,
    *,
    overwrite: bool,
    logging_group=None,
) -> list[str]:
    """
    Write custom field values from AI suggestions onto the document.

    Fields the AI did not suggest, values that do not fit the field type and
    document-link fields are skipped. Existing values are only replaced when
    overwrite is set. Returns the names of the fields that were written.
    """
    updated: list[str] = []
    fields = {
        field.name: field
        for field in CustomField.objects.exclude(
            data_type=CustomField.FieldDataType.DOCUMENTLINK,
        )
    }
    for name, raw_value in suggestions_map.items():
        field = fields.get(name)
        if field is None:
            logger.debug(
                "Ignoring AI custom field suggestion for unknown field '%s'",
                name,
                extra={"group": logging_group},
            )
            continue
        value = cast_custom_field_value(field, raw_value)
        if value is None:
            logger.debug(
                "Ignoring AI suggestion %r for custom field '%s': does not "
                "match the field type",
                raw_value,
                name,
                extra={"group": logging_group},
            )
            continue
        instance = CustomFieldInstance.objects.filter(
            document=document,
            field=field,
        ).first()
        if instance is not None and instance.value is not None and not overwrite:
            continue
        CustomFieldInstance.objects.update_or_create(
            document=document,
            field=field,
            defaults={
                CustomFieldInstance.get_value_field_name(field.data_type): value,
            },
        )
        logger.info(
            "Set custom field '%s' from AI suggestion on document %s",
            name,
            document.pk,
            extra={"group": logging_group},
        )
        updated.append(name)
    return updated


def apply_ai_suggestions_to_document(
    action: WorkflowAction,
    document: Document,
    logging_group=None,
) -> list[str]:
    """
    Get suggestions about `document` and write the chosen fields.

    Returns the names of the fields that were actually changed.
    """
    selected = set(action.ai_suggestion_fields or [])
    if not selected:
        logger.warning(
            "Workflow action %s has no AI suggestion fields selected, skipping",
            action.pk,
            extra={"group": logging_group},
        )
        return []

    ai_config = AIConfig()
    if not ai_config.ai_enabled:
        logger.error(
            "AI is not enabled, cannot apply AI suggestions for document %s",
            document.pk,
            extra={"group": logging_group},
        )
        return []

    if not (document.get_effective_content() or "").strip():
        logger.warning(
            "Document %s has no content, skipping AI suggestions for workflow "
            "action %s",
            document.pk,
            action.pk,
            extra={"group": logging_group},
        )
        return []

    # Workflows run without a user, so we use the document owner
    owner = document.owner

    try:
        suggestions = get_ai_document_classification(
            document,
            owner,
            get_llm_output_language(ai_config, owner),
            include_custom_fields=AISuggestionField.CUSTOM_FIELDS in selected,
            telemetry_caller=AICallLog.CallerChoices.CLASSIFICATION_WORKFLOW,
        )
    except ValueError:
        # A bad AI config will not fix itself, so swallow it rather than
        # letting the caller retry. Timeouts, rate limits, network errors etc
        # propagate so the queued task can back off and try again.
        logger.exception(
            "Invalid AI configuration, cannot get suggestions for document %s",
            document.pk,
            extra={"group": logging_group},
        )
        return []

    overwrite = action.ai_overwrite_existing
    create_missing = action.ai_create_missing
    updated_fields: list[str] = []

    def should_set(field: str) -> bool:
        # The field is selected and (overwrite or it's empty)
        return field in selected and (
            overwrite or getattr(document, DIRECT_FIELDS[field]) in (None, "")
        )

    if should_set(AISuggestionField.TITLE):
        title = suggestions["title"].strip()
        if title:
            # title is capped at 128 characters
            document.title = title[:128]
            updated_fields.append("title")

    if should_set(AISuggestionField.CORRESPONDENT):
        choice = suggestions["correspondents"]
        names = choice["new_names"]
        correspondent = resolve_object(
            Correspondent,
            names,
            resolve_correspondent_ids(choice["existing_ids"], owner)
            + match_correspondents_by_name(names, owner),
            create_missing=create_missing,
            owner=owner,
        )
        if correspondent:
            document.correspondent = correspondent
            updated_fields.append("correspondent")

    if should_set(AISuggestionField.DOCUMENT_TYPE):
        choice = suggestions["document_types"]
        names = choice["new_names"]
        document_type = resolve_object(
            DocumentType,
            names,
            resolve_document_type_ids(choice["existing_ids"], owner)
            + match_document_types_by_name(names, owner),
            create_missing=create_missing,
            owner=owner,
        )
        if document_type:
            document.document_type = document_type
            updated_fields.append("document_type")

    if should_set(AISuggestionField.STORAGE_PATH):
        choice = suggestions["storage_paths"]
        names = choice["new_names"]
        storage_path = resolve_object(
            StoragePath,
            names,
            resolve_storage_path_ids(choice["existing_ids"], owner)
            + match_storage_paths_by_name(names, owner),
            create_missing=create_missing,
            owner=owner,
        )
        if storage_path:
            document.storage_path = storage_path
            updated_fields.append("storage_path")

    if should_set(AISuggestionField.CREATED):
        created = resolve_date(suggestions["dates"])
        if created:
            document.created = created
            updated_fields.append("created")

    tags_to_add: list[Tag] = []
    if AISuggestionField.TAGS in selected:
        choice = suggestions["tags"]
        names = choice["new_names"]
        tags_to_add = resolve_tags(
            names,
            resolve_tag_ids(choice["existing_ids"], owner)
            + match_tags_by_name(names, owner),
            create_missing=create_missing,
            owner=owner,
        )
        if tags_to_add:
            # Suggested tags are always added, so overwrite_existing
            # does not really apply here
            updated_fields.append("tags")

    if AISuggestionField.CUSTOM_FIELDS in selected:
        updated_fields.extend(
            apply_custom_field_suggestions(
                document,
                suggestions.get("custom_fields") or {},
                overwrite=overwrite,
                logging_group=logging_group,
            ),
        )

    if updated_fields:
        # save fields and update modified (excluding m2m tags from update_fields)
        direct_updated_fields = [
            field for field in updated_fields if field in DIRECT_FIELDS.values()
        ]
        document.save(update_fields=[*direct_updated_fields, "modified"])

    # Tags at the end so m2m_changed doesn't trigger db and overwrite other changes
    if tags_to_add:
        document.add_nested_tags(tags_to_add)

    logger.info(
        "Applied AI suggestions %s to document %s",
        updated_fields or "(none)",
        document.pk,
        extra={"group": logging_group},
    )

    return updated_fields
