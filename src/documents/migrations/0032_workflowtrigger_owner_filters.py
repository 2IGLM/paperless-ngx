# Generated with assistance from AI tooling, reviewed by human contributor.
from django.conf import settings
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0031_ocrtemplate_ocrtemplatezone"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="workflowtrigger",
            name="filter_has_owners",
            field=models.ManyToManyField(
                blank=True,
                related_name="workflowtriggers_has_owner",
                to=settings.AUTH_USER_MODEL,
                verbose_name="has one of these owner(s)",
            ),
        ),
        migrations.AddField(
            model_name="workflowtrigger",
            name="filter_has_not_owners",
            field=models.ManyToManyField(
                blank=True,
                related_name="workflowtriggers_has_not_owner",
                to=settings.AUTH_USER_MODEL,
                verbose_name="does not have these owner(s)",
            ),
        ),
    ]
