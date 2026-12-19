from django.db import connection, migrations, models
from django.db.models import F, OuterRef, Subquery


def backfill(apps, schema_editor):
    """Existing lines were all sold by the base unit: factor 1, base quantity = quantity, pack name = the unit's name."""
    Line = apps.get_model("sales", "SaleLine")
    Variant = apps.get_model("catalog", "Variant")
    unit_name = Variant.objects.filter(pk=OuterRef("variant_id")).values("product__unit__name")[:1]
    # sales_saleline is append-only (a database trigger refuses UPDATE). This is a one-off schema backfill, so the trigger
    # is switched off for the statement and always switched back on.
    with connection.cursor() as cur:
        cur.execute("ALTER TABLE sales_saleline DISABLE TRIGGER sales_saleline_append_only")
        try:
            Line.objects.update(base_quantity=F("quantity"), packaging_name=Subquery(unit_name))
        finally:
            cur.execute("ALTER TABLE sales_saleline ENABLE TRIGGER sales_saleline_append_only")


class Migration(migrations.Migration):
    dependencies = [("catalog", "0005_packaging"), ("sales", "0017_pick_lists")]

    operations = [
        migrations.AddField("saleline", "packaging_id", models.BigIntegerField(blank=True, null=True)),
        migrations.AddField("saleline", "packaging_name", models.CharField(blank=True, default="", max_length=80), preserve_default=False),
        migrations.AddField("saleline", "factor", models.DecimalField(decimal_places=4, default=1, max_digits=20)),
        migrations.AddField("saleline", "base_quantity", models.DecimalField(decimal_places=4, max_digits=20, null=True)),
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.AlterField("saleline", "base_quantity", models.DecimalField(decimal_places=4, max_digits=20)),
    ]
