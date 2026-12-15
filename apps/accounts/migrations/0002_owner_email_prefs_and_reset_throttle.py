import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="owneraccount",
            name="email_announcements",
            field=models.BooleanField(default=True, verbose_name="Писма за нови обяви"),
        ),
        migrations.AddField(
            model_name="owneraccount",
            name="email_issues",
            field=models.BooleanField(default=True, verbose_name="Писма за моите сигнали"),
        ),
        migrations.AddField(
            model_name="owneraccount",
            name="email_statements",
            field=models.BooleanField(default=True, verbose_name="Месечно извлечение"),
        ),
        migrations.CreateModel(
            name="PasswordResetRequest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key_hash", models.CharField(db_index=True, max_length=64)),
                (
                    "created_at",
                    models.DateTimeField(db_index=True, default=django.utils.timezone.now),
                ),
            ],
        ),
    ]
