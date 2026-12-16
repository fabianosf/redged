from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from core.auth_backends import LEGACY_GROUP_NAMES


class Command(BaseCommand):
    help = "Cria os grupos Django com os mesmos nomes do GED legado (web2py auth_group.role)."

    def handle(self, *args, **options):
        for name in LEGACY_GROUP_NAMES:
            group, created = Group.objects.get_or_create(name=name)
            if created:
                self.stdout.write(self.style.SUCCESS("Grupo criado: %s" % name))
            else:
                self.stdout.write("Grupo ja existe: %s" % name)
