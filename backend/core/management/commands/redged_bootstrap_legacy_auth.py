"""Aplica migrate + grupos legado quando MariaDB esta acessivel (VPN)."""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = (
        "Executa migrate e redged_sync_legacy_groups no GED_DB. "
        "Requer VPN/rede ate o MariaDB configurado no .env."
    )

    def handle(self, *args, **options):
        try:
            connection.ensure_connection()
        except Exception as error:
            raise CommandError(
                "Nao foi possivel conectar ao MariaDB (%s). Conecte a VPN e tente novamente."
                % error
            ) from error
        if connection.vendor != "mysql":
            raise CommandError(
                "DATABASES default nao e MySQL/MariaDB. "
                "Execute redged_import_legacy_config --write --mariadb-only."
            )
        self.stdout.write("Conectado a %s (%s)." % (connection.settings_dict["NAME"], connection.vendor))
        call_command("migrate", verbosity=options.get("verbosity", 1))
        call_command("redged_sync_legacy_groups", verbosity=options.get("verbosity", 1))
        self.stdout.write(self.style.SUCCESS("Bootstrap legado concluido."))
