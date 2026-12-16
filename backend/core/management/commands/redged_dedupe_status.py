"""Remove Status com o mesmo nome, mantendo o menor id e atualizando FKs."""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

from core.models import Guia, LoteDeGuia, Status


class Command(BaseCommand):
    help = "Elimina nomes duplicados em Status (mantem o menor id) e reponteia FKs."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Somente lista o que seria feito, sem gravar.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        dry = bool(options.get("dry_run"))
        groups = (
            Status.objects.values("name")
            .annotate(total=Count("id"))
            .filter(total__gt=1)
            .order_by("name")
        )
        if not groups:
            self.stdout.write(self.style.SUCCESS("Nenhum Status duplicado."))
            return

        removed = 0
        for group in groups:
            name = group["name"]
            ids = list(
                Status.objects.filter(name=name).order_by("id").values_list("id", flat=True)
            )
            keeper = ids[0]
            extras = ids[1:]
            self.stdout.write(
                "Nome %r: manter id=%s; remover %s" % (name, keeper, extras)
            )
            if dry:
                removed += len(extras)
                continue
            LoteDeGuia.objects.filter(status_id__in=extras).update(status_id=keeper)
            Guia.objects.filter(status_id__in=extras).update(status_id=keeper)
            deleted, _ = Status.objects.filter(id__in=extras).delete()
            removed += deleted

        if dry:
            self.stdout.write(self.style.WARNING("Dry-run: %s registro(s) seriam removidos." % removed))
            transaction.set_rollback(True)
        else:
            self.stdout.write(self.style.SUCCESS("Removidos %s Status duplicado(s)." % removed))
