from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0001_customer")]
    operations = [
        migrations.CreateModel("Invoice", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("customer", models.ForeignKey(on_delete=models.deletion.CASCADE, to="shop.customer")),
            ("amount_cents", models.IntegerField()),
        ]),
    ]
