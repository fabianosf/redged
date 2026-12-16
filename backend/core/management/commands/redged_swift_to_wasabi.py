"""Relatorio (e copia opcional) dos PDFs legados do Swift para {prefixo}legado/ no Wasabi.

Somente leitura no Swift e no banco. No Wasabi so grava objetos que ainda nao existem.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from django.conf import settings as django_settings
from django.core.management.base import BaseCommand, CommandError

from core.integrations import legacy_swift, wasabi_storage
from core.models import Guia


def legacy_folder_key(wasabi_settings) -> str:
    probe = "probe.pdf"
    return wasabi_storage.legacy_object_key(probe, wasabi_settings)[: -len(probe)]


def referenced_legacy_names() -> set[str]:
    names = set()
    for arquivo in Guia.objects.exclude(arquivo="").values_list("arquivo", flat=True).iterator():
        name = (arquivo or "").strip()
        if legacy_swift.is_legacy_object_name(name):
            names.add(name)
    return names


def build_report(swift_objects: dict[str, int | None], wasabi_names: set[str], referenced: set[str]) -> dict:
    swift_names = set(swift_objects)
    missing = swift_names - wasabi_names
    return {
        "swift_total": len(swift_names),
        "already_in_wasabi": len(swift_names & wasabi_names),
        "missing_in_wasabi": sorted(missing),
        "missing_referenced": sorted(missing & referenced),
        "referenced_nowhere": sorted(referenced - swift_names - wasabi_names),
        "referenced_total": len(referenced),
    }


class Command(BaseCommand):
    help = (
        "Compara os PDFs legados do Swift com {prefixo}legado/ no Wasabi e grava um CSV. "
        "Com --copy, copia os que faltam (nunca sobrescreve nem apaga)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--copy", action="store_true", help="Copia os PDFs que faltam no Wasabi.")
        parser.add_argument("--limit", type=int, default=None, help="Copia no maximo N arquivos.")
        parser.add_argument(
            "--only-referenced",
            action="store_true",
            help="Com --copy, copia so os arquivos usados por alguma guia do DB_REDGED.",
        )

    def handle(self, *args, **options):
        try:
            swift_settings = legacy_swift.get_swift_settings()
        except legacy_swift.SwiftUnavailable as error:
            raise CommandError(str(error)) from error
        if swift_settings is None:
            raise CommandError("Swift desativado (REDGED_SWIFT_ENABLED=0).")
        try:
            wasabi_settings = wasabi_storage.get_wasabi_settings()
        except wasabi_storage.WasabiConfigurationError as error:
            raise CommandError(str(error)) from error
        if wasabi_settings is None:
            raise CommandError("Wasabi desativado (REDGED_WASABI_ENABLED=0).")

        folder = legacy_folder_key(wasabi_settings)
        self.stdout.write("Swift container: %s" % swift_settings.container)
        self.stdout.write("Wasabi destino: %s/%s" % (wasabi_settings.bucket, folder))

        try:
            swift_objects = {
                row["name"]: row["bytes"]
                for row in legacy_swift.list_objects(swift_settings)
                if legacy_swift.is_legacy_object_name(row["name"])
            }
        except legacy_swift.SwiftUnavailable as error:
            raise CommandError(str(error)) from error
        try:
            wasabi_names = {
                key[len(folder):] for key, _size in wasabi_storage.list_keys(folder, wasabi_settings)
            }
        except wasabi_storage.WasabiUploadError as error:
            raise CommandError(str(error)) from error
        referenced = referenced_legacy_names()
        report = build_report(swift_objects, wasabi_names, referenced)

        self.stdout.write("PDFs legados no Swift: %s" % report["swift_total"])
        self.stdout.write("Ja no Wasabi: %s" % report["already_in_wasabi"])
        self.stdout.write("Faltando no Wasabi: %s" % len(report["missing_in_wasabi"]))
        self.stdout.write(
            "Faltando e usados por guias do DB_REDGED: %s" % len(report["missing_referenced"])
        )
        self.stdout.write(
            "Guias com arquivo legado (%s nomes): sem PDF no Swift nem no Wasabi: %s"
            % (report["referenced_total"], len(report["referenced_nowhere"]))
        )

        copied: dict[str, str] = {}
        if options["copy"]:
            targets = report["missing_referenced"] if options["only_referenced"] else report["missing_in_wasabi"]
            if options["limit"] is not None:
                targets = targets[: max(0, options["limit"])]
            copied = self._copy(targets, swift_objects, swift_settings, wasabi_settings)

        csv_path = self._write_csv(report, swift_objects, referenced, copied)
        self.stdout.write(self.style.SUCCESS("CSV: %s" % csv_path))
        if not options["copy"]:
            self.stdout.write(self.style.WARNING("Somente relatorio: nada foi copiado."))

    def _copy(self, names, swift_objects, swift_settings, wasabi_settings) -> dict[str, str]:
        results = {}
        total = len(names)
        for index, name in enumerate(names, start=1):
            key = wasabi_storage.legacy_object_key(name, wasabi_settings)
            try:
                data = legacy_swift.fetch_object(name, swift_settings)
                wasabi_storage.upload_bytes(data, key, settings=wasabi_settings)
                info = wasabi_storage.head_object_info(key, wasabi_settings)
                if not info["exists"] or info["content_length"] != len(data):
                    results[name] = "erro: tamanho nao confere no Wasabi"
                else:
                    results[name] = "copiado"
            except wasabi_storage.WasabiObjectExists:
                results[name] = "ja existia"
            except (
                legacy_swift.SwiftUnavailable,
                legacy_swift.SwiftObjectNotFound,
                wasabi_storage.WasabiUploadError,
                wasabi_storage.WasabiKeyError,
            ) as error:
                results[name] = "erro: %s" % error
            if index % 100 == 0 or index == total:
                self.stdout.write("Copia: %s/%s" % (index, total))
        ok = sum(1 for status in results.values() if status == "copiado")
        self.stdout.write("Copiados: %s de %s" % (ok, total))
        return results

    def _write_csv(self, report, swift_objects, referenced, copied) -> Path:
        reports_dir = Path(django_settings.BASE_DIR) / "reports"
        reports_dir.mkdir(exist_ok=True)
        path = reports_dir / ("swift_wasabi_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M"))
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(["arquivo", "situacao", "usado_por_guia", "bytes_swift", "copia"])
            for name in report["missing_in_wasabi"]:
                writer.writerow([
                    name,
                    "falta no Wasabi",
                    "sim" if name in referenced else "nao",
                    swift_objects.get(name),
                    copied.get(name, ""),
                ])
            for name in report["referenced_nowhere"]:
                writer.writerow([name, "sem PDF no Swift nem no Wasabi", "sim", "", ""])
        return path
