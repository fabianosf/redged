from django.core.management.base import BaseCommand

from core.ocr_tesseract import get_ocr_status, resolve_tesseract_cmd


class Command(BaseCommand):
    help = "Verifica se o Tesseract OCR esta acessivel (caminho, versao, idiomas por/eng)."

    def handle(self, *args, **options):
        status = get_ocr_status()
        cmd = resolve_tesseract_cmd()
        if not cmd:
            self.stderr.write(self.style.ERROR("FALHA: executavel Tesseract nao encontrado."))
            self.stdout.write(status.get("hint") or "")
            raise SystemExit(1)

        self.stdout.write("tesseract: %s" % status.get("tesseract_cmd"))
        version = status.get("version") or ""
        if version:
            self.stdout.write("versao: %s" % version)
        languages = status.get("languages") or []
        self.stdout.write("idiomas: %s" % (", ".join(languages) if languages else "(nenhum)"))

        if status.get("available"):
            self.stdout.write(self.style.SUCCESS("OK: OCR pronto (por + eng)."))
            return

        hint = status.get("hint") or "Idiomas obrigatorios ausentes."
        self.stderr.write(self.style.ERROR("FALHA: %s" % hint))
        raise SystemExit(1)
