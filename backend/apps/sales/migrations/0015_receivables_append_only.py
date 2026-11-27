from django.db import migrations

TABLES = ["sales_salesinvoice", "sales_salesinvoiceline", "sales_salesinvoicereversal", "sales_customerreceipt", "sales_customerreceiptreversal"]
FORWARD = "".join(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION sales_reject_change();\n" for t in TABLES)
REVERSE = "".join(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t};\n" for t in TABLES)


class Migration(migrations.Migration):
    dependencies = [("sales", "0014_receivables")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
