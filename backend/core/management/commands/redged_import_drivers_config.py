from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.drivers_config import (
    DEFAULT_MARIADB_HOST,
    DriversConfigError,
    build_drivers_env_updates,
    detect_instant_client_dir,
    import_drivers_to_env,
    load_drivers_config,
    masked_summary,
    resolve_drivers_root,
)
from core.integration_secrets import SecretsConfigurationError
from core.integration_service import bootstrap_from_env


class Command(BaseCommand):
    help = "Importa Oracle/MariaDB de drivers/conf2 (erp.dat cifrado) para backend/.env."

    def add_arguments(self, parser):
        parser.add_argument(
            "--write",
            action="store_true",
            help="Grava variaveis no .env (nao remove chaves existentes).",
        )
        parser.add_argument(
            "--apply-integration",
            action="store_true",
            help="Apos --write, executa redged_set_integration --from-env.",
        )
        parser.add_argument(
            "--drivers-root",
            type=str,
            default="",
        )
        parser.add_argument(
            "--key-path",
            type=str,
            default="",
        )
        parser.add_argument(
            "--erp-path",
            type=str,
            default="",
        )
        parser.add_argument(
            "--mariadb-host",
            type=str,
            default=DEFAULT_MARIADB_HOST,
            help="Host MariaDB GED (padrao 10.1.1.29).",
        )

    def handle(self, *args, **options):
        drivers_root = resolve_drivers_root(options["drivers_root"], Path(settings.BASE_DIR))
        key_path = Path(options["key_path"]) if options["key_path"] else drivers_root / "conf2" / "chave.key"
        erp_path = Path(options["erp_path"]) if options["erp_path"] else drivers_root / "conf2" / "erp.dat"

        try:
            config = load_drivers_config(key_path, erp_path)
        except DriversConfigError as error:
            raise CommandError(str(error)) from error

        ic = detect_instant_client_dir(drivers_root)
        self.stdout.write(masked_summary(config))
        self.stdout.write("")

        env_path = Path(settings.BASE_DIR) / ".env"
        updates_preview = build_drivers_env_updates(
            config,
            drivers_root,
            ic,
            mariadb_host_override=options["mariadb_host"],
        )
        if not options["write"]:
            self.stdout.write("Dry-run. Chaves que seriam gravadas/atualizadas:")
            for key in sorted(updates_preview):
                if "PASSWORD" in key or key == "DATABASE_URL":
                    self.stdout.write("  %s=***" % key)
                else:
                    self.stdout.write("  %s=%s" % (key, updates_preview[key]))
            self.stdout.write("\nUse --write para gravar .env.")
            return

        import_drivers_to_env(
            env_path,
            config,
            drivers_root,
            ic,
            mariadb_host_override=options["mariadb_host"],
        )
        self.stdout.write(self.style.SUCCESS(".env atualizado: %s" % env_path))

        if options["apply_integration"]:
            try:
                bootstrap_from_env()
            except SecretsConfigurationError as error:
                raise CommandError(str(error)) from error
            self.stdout.write(self.style.SUCCESS("Integracao Oracle gravada (cifrada)."))
