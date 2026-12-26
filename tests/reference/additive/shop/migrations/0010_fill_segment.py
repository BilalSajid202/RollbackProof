from django.db import migrations


def fill(apps, schema_editor):
    apps.get_model("shop", "Customer").objects.filter(segment=None).update(segment="standard")


class Migration(migrations.Migration):
    dependencies = [("shop", "0009_segment")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
