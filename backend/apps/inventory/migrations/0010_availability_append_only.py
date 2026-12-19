from django.db import migrations

TABLES = ["inventory_stockreservationevent", "inventory_stockholdevent", "inventory_stockallocation"]
FORWARD = "".join(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION inventory_ledger_reject_change();\n" for t in TABLES)
REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES)


class Migration(migrations.Migration):
    dependencies = [("inventory", "0009_availability_holds_recalls")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
