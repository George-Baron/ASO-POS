from django.db import migrations

TABLES = ["purchasing_goodsreceipt", "purchasing_goodsreceiptline", "purchasing_goodsreceiptreversal"]

FORWARD = """
CREATE OR REPLACE FUNCTION purchasing_reject_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
""" + "".join(
    f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t } "
    f"FOR EACH ROW EXECUTE FUNCTION purchasing_reject_change();\n" for t in TABLES)

REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES) + \
    "DROP FUNCTION IF EXISTS purchasing_reject_change();"


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
