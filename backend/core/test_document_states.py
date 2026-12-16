import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.guide_registration import (
    describe_document_state,
    send_lot_to_database,
    suggest_guide_number,
)
from core.models import Guia, Lote, LoteDeGuia, ScanDocument, Status

ORACLE_OK = (
    {
        "guia": "4700369670",
        "data_guia": "2026-10-21",
        "empresa": "3",
        "linha": "803",
        "carro": "001",
        "placa": "ABC1D23",
        "matricula_motorista": "1",
        "nome_motorista": "MOTORISTA TESTE",
    },
    True,
    "found",
)


class SuggestGuideNumberTests(TestCase):
    def test_suffix_is_removed(self):
        self.assertEqual(suggest_guide_number("3026129874-guia3"), "3026129874")

    def test_valid_number_has_no_suggestion(self):
        self.assertEqual(suggest_guide_number("3026129874"), "")

    def test_no_digits_has_no_suggestion(self):
        self.assertEqual(suggest_guide_number("abc"), "")


class DocumentStateTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="estado", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        self.client.force_authenticate(self.user)
        self.lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1)
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        media = override_settings(MEDIA_ROOT=Path(self.tempdir.name))
        media.enable()
        self.addCleanup(media.disable)

    def make_document(self, code="", status="processed", error="", guide=None):
        document = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="Guia 1.pdf",
            codigo_detectado=code,
            status_processamento=status,
            erro_processamento=error,
            guia_vinculada=guide,
        )
        document.arquivo.save(
            "guia.pdf",
            SimpleUploadedFile("guia.pdf", b"%PDF-1.4\nx", content_type="application/pdf"),
            save=True,
        )
        return document

    def make_guide(self, status, oracle_status="", **fields):
        record, _ = Status.objects.get_or_create(name=status)
        defaults = {"guia": "4700369670", "lote": self.lote, "status": record}
        defaults.update(fields)
        return LoteDeGuia.objects.create(oracle_status=oracle_status, **defaults)

    def test_pending_is_reading(self):
        state = describe_document_state(self.make_document(status="pending"))
        self.assertEqual(state["situacao"], "aguardando_leitura")

    def test_failed_reading(self):
        state = describe_document_state(
            self.make_document(status="failed", error="OCR indisponivel")
        )
        self.assertEqual(state["situacao"], "falha_leitura")
        self.assertEqual(state["tom"], "danger")
        self.assertEqual(state["proxima_acao"], "ocr")

    def test_missing_number(self):
        state = describe_document_state(self.make_document(code="", status="review"))
        self.assertEqual(state["situacao"], "sem_numero")
        self.assertEqual(state["proxima_acao"], "digitar")

    def test_number_with_suffix_suggests_digits(self):
        state = describe_document_state(self.make_document(code="3026129874-guia3"))
        self.assertEqual(state["situacao"], "numero_invalido")
        self.assertEqual(state["sugestao_numero"], "3026129874")
        self.assertEqual(state["proxima_acao"], "usar_sugestao")

    def test_valid_number_without_guide_is_not_registered(self):
        state = describe_document_state(self.make_document(code="4700369670"))
        self.assertEqual(state["situacao"], "nao_registrada")
        self.assertEqual(state["proxima_acao"], "registrar")

    def test_oracle_not_found(self):
        guide = self.make_guide("Aguardando conferencia", oracle_status="not_found")
        state = describe_document_state(self.make_document("4700369670", guide=guide))
        self.assertEqual(state["situacao"], "nao_encontrada")

    def test_oracle_unavailable(self):
        guide = self.make_guide("Aguardando conferencia", oracle_status="unavailable")
        state = describe_document_state(self.make_document("4700369670", guide=guide))
        self.assertEqual(state["situacao"], "oracle_indisponivel")
        self.assertEqual(state["proxima_acao"], "tentar_novamente")

    def test_incomplete_data_lists_missing_fields(self):
        guide = self.make_guide(
            "Aguardando conferencia",
            oracle_status="found",
            data_guia="2026-10-21",
            nome_motorista="TESTE",
        )
        state = describe_document_state(self.make_document("4700369670", guide=guide))
        self.assertEqual(state["situacao"], "dados_incompletos")
        self.assertIn("placa", state["campos_faltando"])
        self.assertIn("linha", state["campos_faltando"])

    def test_ready_shows_summary(self):
        guide = self.make_guide(
            "Registrada",
            oracle_status="found",
            data_guia="2026-10-21",
            nome_motorista="MOTORISTA TESTE",
            placa="ABC1D23",
            linha="803",
        )
        state = describe_document_state(self.make_document("4700369670", guide=guide))
        self.assertEqual(state["situacao"], "pronta")
        self.assertEqual(state["tom"], "success")
        self.assertEqual(state["resumo"]["placa"], "ABC1D23")

    def test_sent_and_duplicate(self):
        sent = self.make_guide("Concluida")
        self.assertEqual(
            describe_document_state(self.make_document("4700369670", guide=sent))["situacao"],
            "enviada",
        )
        duplicate = self.make_guide("Duplicada", guia="4700369671")
        self.assertEqual(
            describe_document_state(self.make_document("4700369671", guide=duplicate))["situacao"],
            "duplicada",
        )

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_register_persists_oracle_status_and_serializer_exposes_state(self, fetch):
        fetch.return_value = ({}, False, "not_found")
        document = self.make_document("4700369670")
        response = self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "4700369670", "manual": False},
            format="json",
        )
        self.assertEqual(response.status_code, 202)
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.oracle_status, "not_found")
        body = response.json()["documento"]
        self.assertEqual(body["situacao"], "nao_encontrada")
        self.assertEqual(body["situacao_tom"], "warning")
        self.assertIn("situacao_titulo", body)

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_reprocessar_retries_pending_guides(self, fetch):
        fetch.return_value = ({}, False, "unavailable")
        document = self.make_document("4700369670")
        self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "4700369670", "manual": False},
            format="json",
        )
        self.assertEqual(LoteDeGuia.objects.get().oracle_status, "unavailable")

        fetch.return_value = ORACLE_OK
        response = self.client.post(
            "/api/lotes/%s/processar-lote/?reprocessar=1" % self.lote.id
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["reprocessados"], 1)
        self.assertEqual(body["registrados"], 1)
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.status.name, "Registrada")
        self.assertEqual(guide.oracle_status, "found")

    @patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "0"}, clear=False)
    def test_send_lote_error_includes_document_id(self):
        guide = self.make_guide(
            "Registrada",
            data_guia="2026-10-21",
            nome_motorista="TESTE",
            placa="ABC1D23",
            linha="803",
        )
        document = self.make_document("4700369670", guide=guide)
        with patch("core.guide_registration.Guia.objects.create", side_effect=RuntimeError("falha")):
            result = send_lot_to_database(self.lote, self.user)
        self.assertEqual(result["enviadas"], 0)
        self.assertEqual(result["erros"][0]["documento_id"], document.id)
        self.assertEqual(result["erros"][0]["guia"], "4700369670")
        self.assertFalse(Guia.objects.exists())
