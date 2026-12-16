from django.core.management.base import BaseCommand

from core.barcode_pyzbar import get_barcode_status, load_barcode_decode


class Command(BaseCommand):
    help = "Verifica se o leitor de codigo de barras (pyzbar/ZBar) esta disponivel."

    def handle(self, *args, **options):
        status = get_barcode_status()
        dll_dir = status.get("barcode_dll_dir") or "(nao encontrado)"
        self.stdout.write("zbar dll_dir: %s" % dll_dir)

        decode, error = load_barcode_decode()
        if not decode:
            self.stderr.write(
                self.style.ERROR(
                    "FALHA: %s" % (error or status.get("barcode_hint"))
                )
            )
            raise SystemExit(1)

        try:
            from PIL import Image

            probe = Image.new("L", (8, 8), 255)
            decode(probe)
        except Exception as exc:
            self.stderr.write(
                self.style.ERROR("FALHA ao executar decode de teste: %s" % exc)
            )
            raise SystemExit(1)

        self.stdout.write(self.style.SUCCESS("OK: leitura de codigo de barras pronta."))
