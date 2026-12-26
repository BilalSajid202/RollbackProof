from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0004_number")]
    operations = [
        migrations.AddField("invoice", "note", models.TextField(blank=True, default="")),
    ]
