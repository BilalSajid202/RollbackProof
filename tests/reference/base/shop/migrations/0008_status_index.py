from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0007_unique")]
    operations = [
        migrations.AlterField("invoice", "status", models.CharField(db_index=True, default="draft", max_length=20)),
    ]
