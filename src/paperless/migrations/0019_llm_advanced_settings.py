# Generated for advanced LLM settings (temperature, tool_choice, extra params, custom instructions)

import django.core.validators
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("paperless", "0018_applicationconfiguration_barcode_store_values"),
    ]

    operations = [
        migrations.AddField(
            model_name="applicationconfiguration",
            name="llm_temperature",
            field=models.FloatField(
                blank=True,
                null=True,
                validators=[
                    django.core.validators.MinValueValidator(0.0),
                    django.core.validators.MaxValueValidator(2.0),
                ],
                verbose_name="Temperature parameter for the LLM (0.0-2.0)",
            ),
        ),
        migrations.AddField(
            model_name="applicationconfiguration",
            name="llm_tool_required",
            field=models.BooleanField(
                blank=True,
                null=True,
                verbose_name="Whether the LLM must call a tool",
            ),
        ),
        migrations.AddField(
            model_name="applicationconfiguration",
            name="llm_extra_params",
            field=models.JSONField(
                blank=True,
                null=True,
                verbose_name="Extra parameters passed to the LLM as JSON object",
            ),
        ),
        migrations.AddField(
            model_name="applicationconfiguration",
            name="llm_extra_instructions",
            field=models.TextField(
                blank=True,
                null=True,
                validators=[django.core.validators.MaxLengthValidator(2000)],
                verbose_name="Custom instructions appended to the LLM system prompt",
            ),
        ),
    ]
