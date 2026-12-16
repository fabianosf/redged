"""Imprime politica IAM recomendada e testa permissoes List/Delete (Wasabi)."""

import json

from django.core.management.base import BaseCommand

from core.integrations.wasabi_storage import (
    WasabiConfigurationError,
    build_recommended_iam_policy,
    check_wasabi_permissions_detail,
    get_wasabi_settings,
)


class Command(BaseCommand):
    help = "Mostra politica IAM para DeleteObject/ListBucket e testa permissoes da chave .env."

    def handle(self, *args, **options):
        try:
            settings = get_wasabi_settings()
        except WasabiConfigurationError as error:
            self.stderr.write(str(error))
            return
        if settings is None:
            self.stderr.write("Wasabi desligado (REDGED_WASABI_ENABLED=0).")
            return

        perms = check_wasabi_permissions_detail(settings)
        self.stdout.write("Bucket: %s" % settings.bucket)
        self.stdout.write("Prefixo: %s" % (settings.key_prefix or "(raiz)"))
        self.stdout.write(
            "Permissoes: ListBucket=%s DeleteObject=%s"
            % (perms.get("list_bucket"), perms.get("delete_object"))
        )
        if perms.get("detail_list"):
            self.stdout.write("  %s" % perms["detail_list"])
        if perms.get("detail_delete"):
            self.stdout.write("  %s" % perms["detail_delete"])
        self.stdout.write("")
        self.stdout.write("Cole esta politica no sub-usuario Wasabi da access key do .env:")
        self.stdout.write(
            json.dumps(build_recommended_iam_policy(settings), indent=2, ensure_ascii=False)
        )
