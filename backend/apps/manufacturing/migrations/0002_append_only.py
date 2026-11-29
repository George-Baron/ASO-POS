from django.db import migrations

TABLES = ["manufacturing_productionissue", "manufacturing_productionissuereversal", "manufacturing_productionreceipt",
          "manufacturing_productionreceiptreversal", "manufacturing_qualitycheck"]
FUNCTION = """
CREATE OR REPLACE FUNCTION manufacturing_reject_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are append-only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""
FORWARD = FUNCTION + "".join(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION manufacturing_reject_change();\n" for t in TABLES)
REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES) + "DROP FUNCTION IF EXISTS manufacturing_reject_change();"


class Migration(migrations.Migration):
    dependencies = [("manufacturing", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
