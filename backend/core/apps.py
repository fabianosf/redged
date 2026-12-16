import logging
import os

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        if os.environ.get("REDGED_LEGACY_AUTH", "0") != "1":
            return
        if not os.environ.get("WEB2PY_AUTH_KEY", "").strip():
            logger.warning(
                "REDGED_LEGACY_AUTH=1 mas WEB2PY_AUTH_KEY esta vazia: login com "
                "senha do GED legado nao funcionara. Copie applications/ged/private/auth.key "
                "do servidor web2py ou use: manage.py redged_import_legacy_config --auth-key-path ..."
            )
