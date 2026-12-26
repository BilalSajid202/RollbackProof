from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0003_status")]
    operations = [
        migrations.AddField("invoice", "number", models.CharField(default="", max_length=20), preserve_default=False),
    ]
