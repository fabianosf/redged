"""Copia somente tabelas de configuracao/acesso de um banco para o banco atual.

Uso (no servidor de teste, banco atual = DB_REDGED_TESTE):
  python manage.py redged_copy_config_from_prod
  python manage.py redged_copy_config_from_prod --from-database DB_REDGED --skip-users

Nao copia prontuarios, guias, lotes, caixas, documentos, scans nem logs.
"""

import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

IDENT = re.compile(r"^[A-Za-z0-9_]+$")
PROD_DB = "DB_REDGED"

# Ordem de insercao: pais antes de filhos (FOREIGN_KEY_CHECKS fica desligado durante a copia).
CONFIG_TABLES = (
    "core_integrationconfig",
    "core_status",
    "core_department",
    "core_documenttype",
    "core_groupmodulepermission",
    "core_departmentgroupmodulepermission",
    "core_departmentmembership",
    "auth_group",
    "auth_user",
    "auth_user_groups",
)
USER_TABLES = frozenset({"auth_user", "auth_user_groups"})


class Command(BaseCommand):
    help = (
        "Copia configuracoes (integracoes, departamentos, tipos, status, matriz de "
        "permissoes, grupos e usuarios) de outro banco MariaDB para o banco atual."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-database",
            default="DB_REDGED",
            help="Banco origem (padrao: DB_REDGED).",
        )
        parser.add_argument(
            "--skip-users",
            action="store_true",
            help="Nao copia auth_user/auth_user_groups (mantem usuarios locais do teste).",
        )

    def handle(self, *args, **options):
        source = (options["from_database"] or "").strip()
        target = (connection.settings_dict.get("NAME") or "").strip()
        for name in (source, target):
            if not IDENT.match(name or ""):
                raise CommandError("Nome de banco invalido: %r" % name)
        if source == target:
            raise CommandError("Origem e destino sao o mesmo banco (%s)." % target)
        if target == PROD_DB:
            raise CommandError(
                "Destino %s e o banco de producao. Ajuste MARIADB_DATABASE para o banco de teste "
                "(ex.: DB_REDGED_TESTE) antes de rodar." % target
            )

        tables = [t for t in CONFIG_TABLES if not (options["skip_users"] and t in USER_TABLES)]

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s",
                [source],
            )
            if not cursor.fetchone()[0]:
                raise CommandError("Banco de origem nao encontrado: %s" % source)
            for table in tables:
                cursor.execute(
                    "SELECT COUNT(*) FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
                    [source, table],
                )
                if not cursor.fetchone()[0]:
                    raise CommandError("Tabela ausente na origem %s: %s" % (source, table))

        self.stdout.write("Origem: %s  ->  Destino: %s" % (source, target))
        cursor = connection.cursor()
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        try:
            with transaction.atomic():
                with connection.cursor() as cur:
                    for table in reversed(tables):
                        cur.execute("DELETE FROM `%s`.`%s`" % (target, table))
                    for table in tables:
                        columns = self._common_columns(cur, source, target, table)
                        if not columns:
                            raise CommandError("Sem colunas em comum: %s" % table)
                        col_sql = ", ".join("`%s`" % c for c in columns)
                        cur.execute(
                            "INSERT INTO `%s`.`%s` (%s) SELECT %s FROM `%s`.`%s`"
                            % (target, table, col_sql, col_sql, source, table)
                        )
                        cur.execute("SELECT COUNT(*) FROM `%s`.`%s`" % (target, table))
                        total = cur.fetchone()[0]
                        self.stdout.write("  %-40s %6d linha(s)" % (table, total))
        finally:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")

        self.stdout.write(self.style.SUCCESS("Configuracoes copiadas de %s." % source))

    def _common_columns(self, cursor, source, target, table):
        cursor.execute(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
            [target, table],
        )
        target_cols = [row[0] for row in cursor.fetchall()]
        cursor.execute(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
            [source, table],
        )
        source_cols = {row[0] for row in cursor.fetchall()}
        missing = [c for c in target_cols if c not in source_cols]
        if missing:
            self.stdout.write(
                self.style.WARNING("  %s: colunas so no destino (ignoradas): %s" % (table, ", ".join(missing)))
            )
        return [c for c in target_cols if c in source_cols]
