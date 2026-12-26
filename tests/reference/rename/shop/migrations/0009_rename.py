from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("shop", "0008_status_index")]
    operations = [
        migrations.RenameField("customer", "full_name", "name"),
    ]
