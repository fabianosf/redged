"""Copia configuracao LDAP (e secrets) de um banco MariaDB para o banco atual."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = (
        "Copia campos LDAP de IntegrationConfig de outro banco "
        "(padrao: DB_REDGED) para o banco conectado agora."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-database",
            default="DB_REDGED",
            help="Banco origem com LDAP ja configurado (padrao: DB_REDGED).",
        )

    def handle(self, *args, **options):
        from core.models import IntegrationConfig

        source_db = (options["from_database"] or "DB_REDGED").strip()
        target_db = connection.settings_dict.get("NAME")
        if not source_db:
            raise CommandError("Informe --from-database.")
        if source_db == target_db:
            raise CommandError(
                "Origem e destino sao o mesmo banco (%s)." % target_db
            )

        cols = (
            "ldap_enabled",
            "ldap_name",
            "ldap_host",
            "ldap_port",
            "ldap_base_dn",
            "ldap_bind_dn",
            "ldap_use_bind",
            "ldap_user_filter",
            "ldap_login_attr",
            "secrets_ciphertext",
        )
        sql = (
            "SELECT %s FROM `%s`.core_integrationconfig WHERE id=1 LIMIT 1"
            % (", ".join(cols), source_db.replace("`", ""))
        )
        with connection.cursor() as cursor:
            cursor.execute(sql)
            row = cursor.fetchone()
        if not row:
            raise CommandError(
                "IntegrationConfig id=1 nao encontrada em %s." % source_db
            )

        payload = dict(zip(cols, row))
        cfg, _ = IntegrationConfig.objects.get_or_create(pk=1)
        for key, value in payload.items():
            setattr(cfg, key, value)
        cfg.save()

        from core.integrations.ldap_auth import is_ldap_configured

        self.stdout.write(
            self.style.SUCCESS(
                "LDAP copiado de %s -> %s | enabled=%s host=%s configured=%s"
                % (
                    source_db,
                    target_db,
                    cfg.ldap_enabled,
                    cfg.ldap_host,
                    is_ldap_configured(),
                )
            )
        )
