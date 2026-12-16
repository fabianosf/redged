import sys

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Define senha de um usuario Django (stdin ou --password)."

    def add_arguments(self, parser):
        parser.add_argument("username", help="Username ou e-mail cadastrado.")
        parser.add_argument(
            "--password",
            default="",
            help="Senha (omitir para ler do stdin).",
        )

    def handle(self, *args, **options):
        login_id = (options["username"] or "").strip()
        password = options["password"]
        if not password and not sys.stdin.isatty():
            password = sys.stdin.read().strip()
        if not login_id or not password:
            raise CommandError("Informe username/e-mail e senha.")

        User = get_user_model()
        user = User.objects.filter(username=login_id).first()
        if user is None:
            user = User.objects.filter(email__iexact=login_id).first()
        if user is None:
            raise CommandError("Usuario nao encontrado: %s" % login_id)

        user.set_password(password)
        user.is_active = True
        user.save(update_fields=["password", "is_active"])
        self.stdout.write(
            self.style.SUCCESS("Senha atualizada para %s" % user.username)
        )
