from datetime import date

from django.db import migrations, models


def backfill_allocated_on(apps, schema_editor):
    """allocated_on = the payment date, raised to the first day of a later charge period."""
    allocation_model = apps.get_model("payments", "PaymentAllocation")
    batch = []
    for row in allocation_model.objects.select_related("payment", "charge__period").iterator():
        period = row.charge.period
        row.allocated_on = max(row.payment.paid_on, date(period.year, period.month, 1))
        batch.append(row)
        if len(batch) >= 500:
            allocation_model.objects.bulk_update(batch, ["allocated_on"], batch_size=500)
            batch = []
    if batch:
        allocation_model.objects.bulk_update(batch, ["allocated_on"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentallocation",
            name="allocated_on",
            field=models.DateField(null=True, verbose_name="дата на разпределяне"),
        ),
        migrations.RunPython(backfill_allocated_on, migrations.RunPython.noop),
    ]
