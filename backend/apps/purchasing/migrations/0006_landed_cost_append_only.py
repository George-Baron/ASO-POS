from django.db import migrations

TABLES = ["purchasing_landedcost", "purchasing_landedcostline", "purchasing_landedcostlayerchange", "purchasing_landedcostreversal"]
FORWARD = "".join(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION purchasing_reject_change();\n" for t in TABLES)
REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES)


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0005_landed_cost")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
