"""Teste Wasabi: apenas 3 guias no lote 13924 (uso local)."""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand

from core.guide_registration import STATUS_REGISTRADA, send_lot_to_database
from core.integrations.wasabi_storage import head_object_info, is_wasabi_configured
from core.models import Guia, Lote, LoteDeGuia, ScanDocument, Status

TEST_GUIAS = ("4726712544", "1326312268", "3026129874")
DEFAULT_LOTE_ID = 13924
MIN_PDF = b"%PDF-1.4\n% RedGED teste Wasabi\n"


class Command(BaseCommand):
    help = "Remove duplicata Guia das 3 guias de teste, recria lote 13924 e envia ao Wasabi."

    def add_arguments(self, parser):
        parser.add_argument("--lote-id", type=int, default=DEFAULT_LOTE_ID)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        lote_id = options["lote_id"]
        dry = options["dry_run"]
        lote = Lote.objects.filter(pk=lote_id).first()
        if not lote:
            self.stderr.write("Lote %s nao encontrado." % lote_id)
            return

        user = get_user_model().objects.filter(is_superuser=True).first()
        if user is None:
            user = get_user_model().objects.first()
        if user is None:
            self.stderr.write("Nenhum usuario no banco.")
            return

        snapshots = []
        for code in TEST_GUIAS:
            record = Guia.objects.filter(guia=code).first()
            if not record:
                self.stderr.write("Guia definitiva %s nao encontrada." % code)
                return
            snapshots.append(record)

        if dry:
            self.stdout.write("Dry-run: apagaria 3 Guia e recriaria lote %s." % lote_id)
            return

        registrada = Status.objects.get_or_create(
            name=STATUS_REGISTRADA, defaults={"highlight_color": "#10b981"}
        )[0]

        deleted, _ = Guia.objects.filter(guia__in=TEST_GUIAS).delete()
        self.stdout.write("Guia removidas (somente 3 numeros): %s" % deleted)

        old_guides = LoteDeGuia.objects.filter(lote_id=lote_id, guia__in=TEST_GUIAS)
        for lg in old_guides:
            ScanDocument.objects.filter(guia_vinculada=lg).delete()
        old_guides.delete()

        for snap in snapshots:
            guide = LoteDeGuia.objects.create(
                guia=snap.guia,
                data_guia=snap.data_guia,
                empresa=snap.empresa or "",
                linha=snap.linha or "",
                carro=snap.carro or "",
                placa=snap.placa or "",
                matricula_motorista=snap.matricula_motorista or "",
                nome_motorista=snap.nome_motorista or "",
                lote=lote,
                status=registrada,
                oracle_status="found",
                created_by=user,
            )
            filename = "%s.pdf" % snap.guia
            doc = ScanDocument(
                lote=lote,
                nome_original=filename,
                codigo_detectado=snap.guia,
                status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
                guia_vinculada=guide,
                created_by=user,
            )
            doc.arquivo.save(
                filename,
                SimpleUploadedFile(filename, MIN_PDF, content_type="application/pdf"),
                save=False,
            )
            doc.save()
            self.stdout.write("OK lote %s guia %s doc %s" % (lote_id, snap.guia, doc.id))

        result = send_lot_to_database(lote, user)
        self.stdout.write("Enviar lote: %s" % result)

        if not is_wasabi_configured():
            self.stdout.write("Wasabi nao configurado no .env.")
            return

        for code in TEST_GUIAS:
            record = Guia.objects.filter(guia=code).first()
            if not record:
                self.stdout.write("%s: NAO gravada em Guia" % code)
                continue
            info = head_object_info(record.arquivo)
            self.stdout.write(
                "%s arquivo=%s wasabi=%s %s"
                % (code, record.arquivo, info.get("exists"), info.get("detail", ""))
            )
