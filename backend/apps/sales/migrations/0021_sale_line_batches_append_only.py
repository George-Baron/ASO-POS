from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("sales", "0020_sale_line_batches")]
    operations = [migrations.RunSQL(
        "CREATE TRIGGER sales_salelinebatch_append_only BEFORE UPDATE OR DELETE ON sales_salelinebatch FOR EACH ROW EXECUTE FUNCTION sales_reject_change();",
        "DROP TRIGGER IF EXISTS sales_salelinebatch_append_only ON sales_salelinebatch;")]
