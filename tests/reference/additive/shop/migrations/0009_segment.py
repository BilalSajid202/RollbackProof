from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0008_status_index")]
    operations = [
        migrations.AddField("customer", "segment", models.CharField(max_length=20, null=True)),
    ]
