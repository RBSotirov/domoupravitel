from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0002_paymentallocation_allocated_on"),
    ]

    operations = [
        migrations.AlterField(
            model_name="paymentallocation",
            name="allocated_on",
            field=models.DateField(verbose_name="дата на разпределяне"),
        ),
    ]
