from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0002_invoice")]
    operations = [
        migrations.AddField("invoice", "status", models.CharField(default="draft", max_length=20)),
    ]
