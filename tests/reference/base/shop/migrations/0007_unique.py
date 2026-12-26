from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0006_active")]
    operations = [
        migrations.AlterField("customer", "email", models.EmailField(max_length=254, unique=True)),
        migrations.AlterField("invoice", "number", models.CharField(max_length=20, unique=True)),
    ]
