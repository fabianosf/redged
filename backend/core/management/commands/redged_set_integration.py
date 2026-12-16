from django.core.management.base import BaseCommand, CommandError

from core.integration_secrets import SecretsConfigurationError, generate_config_key
from core.integration_service import bootstrap_from_env


class Command(BaseCommand):
    help = "Importa configuracao Oracle/scanner de variaveis de ambiente para o banco cifrado."

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-env",
            action="store_true",
            help="Le ORACLE_* e REDGED_* do ambiente e grava credenciais cifradas.",
        )
        parser.add_argument(
            "--generate-key",
            action="store_true",
            help="Gera uma REDGED_CONFIG_KEY Fernet para uso no servidor.",
        )

    def handle(self, *args, **options):
        if options["generate_key"]:
            self.stdout.write(generate_config_key())
            return

        if not options["from_env"]:
            raise CommandError("Use --from-env ou --generate-key.")

        try:
            config = bootstrap_from_env()
        except SecretsConfigurationError as error:
            raise CommandError(str(error)) from error

        self.stdout.write(
            self.style.SUCCESS(
                "Integracao salva (Oracle %s, scanner padrao: %s)."
                % (
                    "ativo" if config.oracle_enabled else "inativo",
                    config.default_scanner_device or "nao definido",
                )
            )
        )
