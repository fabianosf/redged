from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from core.ged_db_import import GedDbImportError, import_ged_data


class Command(BaseCommand):
    help = (
        "Importa status, caixas, lotes e guias do GED_DB legado para o banco default do app "
        "(SQLite ou MariaDB). Insere apenas ids novos, sem apagar nem alterar existentes. "
        "Origem: GED_SOURCE_HOST/PORT/USER/PASSWORD/DATABASE no .env."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Mostra contagens por tabela sem gravar no SQLite.",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Apaga cadastros operacionais no SQLite antes de importar (nao remove usuarios Django).",
        )
        parser.add_argument(
            "--groups",
            action="store_true",
            help="Importa auth_group.role do legado para django.contrib.auth.models.Group.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limita linhas lidas por tabela (testes ou amostra).",
        )

    def handle(self, *args, **options):
        self.stdout.write("Destino: %s %s/%s" % (
            connection.vendor,
            connection.settings_dict.get("HOST") or "",
            connection.settings_dict.get("NAME"),
        ))
        dry_run = options["dry_run"]
        if options["clear"] and dry_run:
            raise CommandError("--clear nao pode ser usado com --dry-run.")

        try:
            report = import_ged_data(
                dry_run=dry_run,
                clear=options["clear"],
                import_groups=options["groups"],
                limit=options["limit"],
            )
        except GedDbImportError as error:
            raise CommandError(str(error)) from error

        for item in report.tables:
            if dry_run:
                self.stdout.write("%s: %s linha(s) na origem" % (item.table, item.source_count))
            else:
                self.stdout.write(
                    "%s: %s importada(s) de %s na origem"
                    % (item.table, item.imported, item.source_count)
                )

        if options["groups"]:
            if dry_run:
                self.stdout.write(
                    "auth_group: %s grupo(s) na origem (use sem --dry-run para gravar)"
                    % report.groups_created
                )
            else:
                self.stdout.write(
                    "Grupos Django: %s criado(s), %s ja existente(s)."
                    % (report.groups_created, report.groups_existing)
                )

        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run: nenhum dado gravado."))
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "Importacao concluida (%s registro(s) operacionais)."
                    % report.total_imported()
                )
            )
