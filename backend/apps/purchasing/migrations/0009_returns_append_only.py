from django.db import migrations

TABLES = ["purchasing_supplierreturn", "purchasing_supplierreturnline"]
FORWARD = "".join(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION purchasing_reject_change();\n" for t in TABLES)
REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES)


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0008_requisition_requisitionline_supplierreturn_and_more")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
