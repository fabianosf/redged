"""Cria/atualiza usuario de teste no banco atual (ex.: DB_REDGED_TESTE)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import connection

from django.core.management import call_command

from core.module_permissions import (
    seed_default_group_permissions,
    seed_departamento_pessoal_digitalizadores_matrix,
)


class Command(BaseCommand):
    help = (
        "Garante grupos/matriz, LDAP (copia de DB_REDGED) e usuario teste.redged "
        "(senha padrao 123) para homolog em banco vazio."
    )

    def add_arguments(self, parser):
        parser.add_argument("--username", default="teste.redged")
        parser.add_argument("--password", default="123")
        parser.add_argument(
            "--staff",
            action="store_true",
            default=True,
            help="Marca is_staff (padrao: sim).",
        )

    def handle(self, *args, **options):
        db_name = connection.settings_dict.get("NAME")
        self.stdout.write("Banco: %s" % db_name)

        seed_default_group_permissions()
        seed_departamento_pessoal_digitalizadores_matrix(force=True)
        try:
            call_command("redged_copy_ldap_config", from_database="DB_REDGED")
        except Exception as error:  # noqa: BLE001
            self.stdout.write(self.style.WARNING("LDAP nao copiado: %s" % error))

        User = get_user_model()
        username = options["username"]
        password = options["password"]
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                "email": "%s@local" % username,
                "is_staff": bool(options["staff"]),
                "is_active": True,
            },
        )
        user.set_password(password)
        user.is_active = True
        if options["staff"]:
            user.is_staff = True
        user.save()
        for name in ("Digitalizadores", "Somente Consulta"):
            group = Group.objects.filter(name=name).first()
            if group:
                user.groups.add(group)

        self.stdout.write(
            self.style.SUCCESS(
                "%s usuario %s | grupos=%s"
                % (
                    "Criado" if created else "Atualizado",
                    user.username,
                    ",".join(user.groups.values_list("name", flat=True)),
                )
            )
        )
