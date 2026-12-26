"""Settings of the reference shop. The database below must never be reached by a check."""
import os

SECRET_KEY = os.environ["SHOP_SECRET"]
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "shop"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends." + os.environ.get("SHOP_ENGINE", "postgresql"),
        "NAME": "production",
        "HOST": "db.production.example",
        "USER": "shop",
        "PASSWORD": "production-password-marker",
    }
}
