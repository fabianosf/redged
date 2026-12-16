from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.drivers_config import (
    DriversConfigError,
    detect_instant_client_dir,
    load_drivers_config,
    masked_summary,
    resolve_drivers_root,
)


class Command(BaseCommand):
    help = "Descriptografa erp.dat (Fernet) e exibe resumo mascarado (sem senhas)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--drivers-root",
            type=str,
            default="",
            help="Pasta ged-openrio/drivers (padrao: ../../drivers a partir do backend).",
        )
        parser.add_argument(
            "--key-path",
            type=str,
            default="",
            help="Caminho para chave.key (padrao: drivers/conf2/chave.key).",
        )
        parser.add_argument(
            "--erp-path",
            type=str,
            default="",
            help="Caminho para erp.dat (padrao: drivers/conf2/erp.dat).",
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
        self.stdout.write("Drivers root: %s" % drivers_root)
        self.stdout.write("Chave: %s" % key_path)
        self.stdout.write("ERP: %s" % erp_path)
        if ic:
            self.stdout.write("Instant Client: %s" % ic)
        else:
            self.stdout.write(self.style.WARNING("Instant Client: nao encontrado em drivers/"))
        self.stdout.write("")
        self.stdout.write(masked_summary(config))
