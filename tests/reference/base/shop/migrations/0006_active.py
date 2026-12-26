from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0005_note")]
    operations = [
        migrations.AddField("customer", "active", models.BooleanField(default=True)),
    ]
