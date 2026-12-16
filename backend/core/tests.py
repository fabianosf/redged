import io
import json
import os
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import Caixa, Guia, Lote, LoteDeGuia, ScanDocument, Status


class GEDApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="digitador", password="test-password"
        )
        self.client.force_authenticate(self.user)

    def test_models_preserve_legacy_guide_fields(self):
        caixa = Caixa.objects.create(caixa="CX-1")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        status = Status.objects.create(name="Pendente")
        guia = Guia.objects.create(guia="123", caixa=caixa, lote_id=lote.id, status_id=1)
        guia_de_lote = LoteDeGuia.objects.create(
            guia="456", caixa=caixa, lote=lote, status=status
        )

        self.assertEqual(guia.lote_id, lote.id)
        self.assertEqual(guia.status_id, 1)
        self.assertEqual(guia_de_lote.status, status)

    def test_editor_group_can_list_and_create_boxes(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)

        response = self.client.post("/api/caixas/", {"caixa": "CX-2"}, format="json")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Caixa.objects.get().created_by, self.user)

    def test_read_only_group_cannot_create_boxes(self):
        Group.objects.create(name="Somente Consulta").user_set.add(self.user)

        response = self.client.post("/api/caixas/", {"caixa": "CX-3"}, format="json")

        self.assertEqual(response.status_code, 403)

    def test_editor_can_update_and_delete_box(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        caixa = Caixa.objects.create(caixa="CX-4")

        update_response = self.client.patch(
            "/api/caixas/%s/" % caixa.id, {"localidade": "Centro"}, format="json"
        )
        delete_response = self.client.delete("/api/caixas/%s/" % caixa.id)

        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.json()["localidade"], "Centro")
        self.assertEqual(delete_response.status_code, 204)
        self.assertFalse(Caixa.objects.filter(id=caixa.id).exists())

    def test_guide_search_supports_legacy_advanced_filters(self):
        Group.objects.create(name="Somente Consulta").user_set.add(self.user)
        Guia.objects.create(
            guia="1234567890",
            data_guia="2025-03-14",
            matricula_motorista="M-10",
            nome_motorista="Maria Silva",
            carro="A-200",
        )
        Guia.objects.create(guia="9999999999", data_guia="2025-04-14")

        response = self.client.get(
            "/api/guias/",
            {
                "data_inicial": "2025-03-01",
                "data_final": "2025-03-31",
                "matricula": "M-10",
                "motorista": "silva",
                "carro": "A-2",
                "guia": "123",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["guia"] for item in response.json()["results"]], ["1234567890"]
        )

    def test_guide_list_is_paginated(self):
        Group.objects.create(name="Somente Consulta").user_set.add(self.user)
        Guia.objects.bulk_create(Guia(guia=str(1000 + n)) for n in range(120))

        first = self.client.get("/api/guias/").json()
        second = self.client.get("/api/guias/?page=3").json()
        capped = self.client.get("/api/guias/?page_size=5000").json()

        self.assertEqual(first["count"], 120)
        self.assertEqual(len(first["results"]), 50)
        self.assertEqual(len(second["results"]), 20)
        self.assertEqual(len(capped["results"]), 120)

    def test_guide_search_rejects_invalid_date(self):
        Group.objects.create(name="Somente Consulta").user_set.add(self.user)

        response = self.client.get("/api/guias/?data_inicial=not-a-date")

        self.assertEqual(response.status_code, 400)

    def test_batch_guide_list_filters_by_lot_and_status(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        lote_um = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Lote 1")
        lote_dois = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_2, nome_do_lote="Lote 2")
        status = Status.objects.create(name="Pendente")
        LoteDeGuia.objects.create(guia="100", lote=lote_um, status=status)
        LoteDeGuia.objects.create(guia="200", lote=lote_dois, status=status)

        response = self.client.get(
            "/api/guias-do-lote/",
            {"lote_id": lote_um.id, "status_id": status.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["guia"] for item in response.json()], ["100"])

    def test_batch_guide_filter_rejects_invalid_lot(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)

        response = self.client.get("/api/guias-do-lote/?lote_id=invalid")

        self.assertEqual(response.status_code, 400)

    def test_admin_can_manage_users_without_exposing_password(self):
        Group.objects.create(name="Administradores").user_set.add(self.user)
        editor_group = Group.objects.create(name="Digitalizadores")

        response = self.client.post(
            "/api/usuarios/",
            {
                "username": "nova-conta",
                "password": "password-de-teste",
                "groups": [editor_group.id],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("password", response.json())
        created_user = get_user_model().objects.get(username="nova-conta")
        self.assertTrue(created_user.check_password("password-de-teste"))
        self.assertEqual(list(created_user.groups.values_list("name", flat=True)), ["Digitalizadores"])

    def test_admin_can_create_status_but_editor_cannot(self):
        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(self.user)
        admin_response = self.client.post(
            "/api/status/", {"name": "Pendente", "highlight_color": "#ff0000"}, format="json"
        )
        self.assertEqual(admin_response.status_code, 201)

        editor = get_user_model().objects.create_user(username="editor", password="test-password")
        digit_group, _ = Group.objects.get_or_create(name="Digitalizadores")
        digit_group.user_set.add(editor)
        self.client.force_authenticate(editor)
        editor_response = self.client.post(
            "/api/status/", {"name": "Conferida"}, format="json"
        )

        self.assertEqual(editor_response.status_code, 403)

    def test_status_list_exposes_usage_and_system_flag(self):
        from core.guide_registration import STATUS_CONCLUIDA

        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(self.user)
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="L-test")
        concluida = Status.objects.create(
            name=STATUS_CONCLUIDA, highlight_color="#2563eb"
        )
        LoteDeGuia.objects.create(guia="ST-1", lote=lote, status=concluida)

        response = self.client.get("/api/status/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        rows = payload if isinstance(payload, list) else payload.get("results", [])
        by_name = {row["name"]: row for row in rows}
        self.assertTrue(by_name[STATUS_CONCLUIDA]["sistema"])
        self.assertGreaterEqual(by_name[STATUS_CONCLUIDA]["guias_em_uso"], 1)
        self.assertTrue(by_name[STATUS_CONCLUIDA]["papel"])

    def test_system_status_cannot_be_deleted_or_renamed(self):
        from core.guide_registration import STATUS_REGISTRADA

        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(self.user)
        registrada = Status.objects.create(
            name=STATUS_REGISTRADA, highlight_color="#10b981"
        )
        delete_response = self.client.delete("/api/status/%s/" % registrada.id)
        self.assertEqual(delete_response.status_code, 400)
        patch_response = self.client.patch(
            "/api/status/%s/" % registrada.id,
            {"name": "Outro nome"},
            format="json",
        )
        self.assertEqual(patch_response.status_code, 400)
        color_response = self.client.patch(
            "/api/status/%s/" % registrada.id,
            {"highlight_color": "#111827"},
            format="json",
        )
        self.assertEqual(color_response.status_code, 200)
        registrada.refresh_from_db()
        self.assertEqual(registrada.highlight_color, "#111827")

    def test_non_admin_cannot_manage_users_or_groups(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)

        users_response = self.client.get("/api/usuarios/")
        groups_response = self.client.get("/api/grupos/")

        self.assertEqual(users_response.status_code, 403)
        self.assertEqual(groups_response.status_code, 403)

    def test_group_cannot_be_deleted_while_it_has_members(self):
        Group.objects.create(name="Administradores").user_set.add(self.user)
        group = Group.objects.create(name="Digitalizadores")
        get_user_model().objects.create_user(username="member", password="test-password").groups.add(group)

        response = self.client.delete("/api/grupos/%s/" % group.id)

        self.assertEqual(response.status_code, 400)
        self.assertTrue(Group.objects.filter(id=group.id).exists())

    def test_admin_can_create_user_and_password_is_never_returned(self):
        Group.objects.create(name="Digitalizadores")
        Group.objects.create(name="Administradores").user_set.add(self.user)

        response = self.client.post(
            "/api/usuarios/",
            {
                "username": "nova-conta",
                "password": "a-strong-test-password",
                "groups": [Group.objects.get(name="Digitalizadores").id],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertNotIn("password", response.json())
        account = get_user_model().objects.get(username="nova-conta")
        self.assertTrue(account.check_password("a-strong-test-password"))
        self.assertEqual(list(account.groups.values_list("name", flat=True)), ["Digitalizadores"])

    def test_non_admin_cannot_manage_users_or_groups(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)

        users_response = self.client.get("/api/usuarios/")
        groups_response = self.client.get("/api/grupos/")

        self.assertEqual(users_response.status_code, 403)
        self.assertEqual(groups_response.status_code, 403)

    def test_admin_cannot_delete_group_with_members(self):
        Group.objects.create(name="Administradores").user_set.add(self.user)
        group = Group.objects.create(name="Digitalizadores")
        get_user_model().objects.create_user(username="membro", password="test-password").groups.add(group)

        response = self.client.delete("/api/grupos/%s/" % group.id)

        self.assertEqual(response.status_code, 400)
        self.assertTrue(Group.objects.filter(id=group.id).exists())

    def test_status_management_is_admin_only(self):
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)

        response = self.client.post("/api/status/", {"name": "Pendente"}, format="json")

        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_requests_are_rejected(self):
        self.client.force_authenticate(user=None)

        response = self.client.get("/api/caixas/")

        self.assertEqual(response.status_code, 403)

    def test_anonymous_session_check_returns_signed_out_state(self):
        self.client.force_authenticate(user=None)

        response = self.client.get("/api/auth/me/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"authenticated": False})

    def test_csrf_protected_session_login(self):
        login_client = APIClient(enforce_csrf_checks=True)
        csrf_response = login_client.get("/api/auth/csrf/")
        csrf_token = csrf_response.json()["csrfToken"]

        response = login_client.post(
            "/api/auth/login/",
            {"username": "digitador", "password": "test-password"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(login_client.get("/api/auth/me/").status_code, 200)


class DigitalizationApiTests(TestCase):
    def setUp(self):
        # Testes nao devem enviar PDFs ao Wasabi real configurado no backend/.env.
        wasabi_env = patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "0"})
        wasabi_env.start()
        self.addCleanup(wasabi_env.stop)
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="digitalizador", password="test-password"
        )
        digit_group, _ = Group.objects.get_or_create(name="Digitalizadores")
        digit_group.user_set.add(self.user)
        self.client.force_authenticate(self.user)
        self.lote = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Lote de teste"
        )
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=Path(self.tempdir.name))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        from core import views as core_views

        core_views._REPORT_RESPONSE_CACHE.clear()

    def upload_pdf(self, name="guia.pdf", contents=b"%PDF-1.4\narquivo de teste"):
        return SimpleUploadedFile(name, contents, content_type="application/pdf")

    def test_editor_can_upload_and_open_a_local_document(self):
        with patch(
            "core.views.extract_document_data",
            return_value=("Texto", "4700123456", ""),
        ):
            response = self.client.post(
                "/api/documentos/",
                {"lote": self.lote.id, "arquivo": self.upload_pdf()},
                format="multipart",
            )

        self.assertEqual(response.status_code, 201)
        document = ScanDocument.objects.get()
        self.assertTrue(Path(document.arquivo.path).is_file())
        self.assertEqual(
            response.json()["arquivo_url"],
            "/api/documentos/%s/arquivo/" % document.id,
        )

        file_response = self.client.get(
            "/api/documentos/%s/arquivo/" % document.id
        )

        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(
            b"".join(file_response.streaming_content),
            b"%PDF-1.4\narquivo de teste",
        )

    def test_upload_rejects_mismatched_extension_and_content(self):
        response = self.client.post(
            "/api/documentos/",
            {
                "lote": self.lote.id,
                "arquivo": SimpleUploadedFile(
                    "nao-e-pdf.pdf",
                    b"conteudo executavel",
                    content_type="application/pdf",
                ),
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ScanDocument.objects.count(), 0)

    def test_deleting_a_lot_removes_its_local_files(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        stored_path = Path(document.arquivo.path)
        self.assertTrue(stored_path.is_file())

        self.lote.delete()

        self.assertFalse(stored_path.exists())

    def test_read_only_user_can_read_but_cannot_upload_documents(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        viewer = get_user_model().objects.create_user(
            username="consulta", password="test-password"
        )
        Group.objects.create(name="Somente Consulta").user_set.add(viewer)
        self.client.force_authenticate(viewer)

        listing = self.client.get("/api/documentos/")
        file_response = self.client.get(
            "/api/documentos/%s/arquivo/" % document.id
        )
        upload = self.client.post(
            "/api/documentos/",
            {"lote": self.lote.id, "arquivo": self.upload_pdf("novo.pdf")},
            format="multipart",
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(len(listing.json()), 1)
        self.assertEqual(upload.status_code, 403)

    def test_ocr_failure_is_reported_and_saved_on_the_document(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        with patch(
            "core.views.extract_document_data",
            side_effect=RuntimeError("Tesseract indisponivel"),
        ):
            response = self.client.post(
                "/api/documentos/%s/processar-ocr/" % document.id
            )

        document.refresh_from_db()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            document.status_processamento, ScanDocument.ProcessingStatus.FAILED
        )
        self.assertEqual(document.erro_processamento, "Tesseract indisponivel")

    @patch("core.views.extract_document_data", return_value=("Guia 4700555666", "4700555666", ""))
    def test_upload_runs_reading_on_create(self, _extract):
        response = self.client.post(
            "/api/documentos/",
            {"lote": self.lote.id, "arquivo": self.upload_pdf()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["codigo_detectado"], "4700555666")
        document = ScanDocument.objects.get()
        self.assertEqual(
            document.status_processamento, ScanDocument.ProcessingStatus.PROCESSED
        )

    @patch(
        "core.views.extract_document_data",
        return_value=("Documento sem codigo visivel", "", ""),
    )
    def test_upload_ocr_without_number_sets_review(self, _extract):
        response = self.client.post(
            "/api/documentos/",
            {"lote": self.lote.id, "arquivo": self.upload_pdf()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        document = ScanDocument.objects.get()
        self.assertEqual(document.codigo_detectado, "")
        self.assertEqual(
            document.status_processamento, ScanDocument.ProcessingStatus.REVIEW
        )

    def test_ocr_results_are_saved_without_assuming_oracle_validation(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        with patch(
            "core.views.extract_document_data",
            return_value=("Texto reconhecido", "123456", ""),
        ):
            response = self.client.post(
                "/api/documentos/%s/processar-ocr/" % document.id
            )

        document.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(document.codigo_detectado, "123456")
        self.assertEqual(document.texto_extraido, "Texto reconhecido")
        self.assertEqual(document.alerta_processamento, "")
        self.assertEqual(
            document.status_processamento, ScanDocument.ProcessingStatus.PROCESSED
        )

    def test_document_can_be_linked_to_a_manual_review_guide(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.post(
            "/api/documentos/%s/vincular-guia/" % document.id,
            {"guia": "GUIA-007"},
            format="json",
        )
        repeated_response = self.client.post(
            "/api/documentos/%s/vincular-guia/" % document.id,
            {"guia": "GUIA-007"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(LoteDeGuia.objects.count(), 1)
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.guia, "GUIA-007")
        self.assertEqual(guide.status.name, "Aguardando conferencia")
        self.assertEqual(guide.arquivo, document.arquivo.name)

    def test_editor_can_delete_scan_document_without_linked_guide(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        stored_path = Path(document.arquivo.path)
        self.assertTrue(stored_path.is_file())

        response = self.client.delete("/api/documentos/%s/" % document.id)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(stored_path.exists())
        self.assertEqual(ScanDocument.objects.count(), 0)

    def test_deleting_linked_document_removes_orphan_lote_guia(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        link_response = self.client.post(
            "/api/documentos/%s/vincular-guia/" % document.id,
            {"guia": "GUIA-009"},
            format="json",
        )
        self.assertEqual(link_response.status_code, 201)
        guide_id = LoteDeGuia.objects.get().id
        stored_path = Path(document.arquivo.path)

        delete_response = self.client.delete("/api/documentos/%s/" % document.id)

        self.assertEqual(delete_response.status_code, 204)
        self.assertFalse(stored_path.exists())
        self.assertEqual(ScanDocument.objects.count(), 0)
        self.assertEqual(LoteDeGuia.objects.filter(pk=guide_id).count(), 0)

    def test_cannot_delete_document_when_linked_guide_is_conferida(self):
        status_record = Status.objects.create(name="Conferida")
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        guide = LoteDeGuia.objects.create(
            guia="GUIA-010",
            lote=self.lote,
            status=status_record,
            arquivo=document.arquivo.name,
        )
        document.guia_vinculada = guide
        document.save(update_fields=["guia_vinculada"])

        response = self.client.delete("/api/documentos/%s/" % document.id)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ScanDocument.objects.count(), 1)
        self.assertEqual(LoteDeGuia.objects.count(), 1)

    def test_deleting_lote_guia_removes_linked_scan_documents(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)
        guide = LoteDeGuia.objects.create(
            guia="GUIA-011",
            lote=self.lote,
            arquivo=document.arquivo.name,
        )
        document.guia_vinculada = guide
        document.save(update_fields=["guia_vinculada"])
        stored_path = Path(document.arquivo.path)

        response = self.client.delete("/api/guias-do-lote/%s/" % guide.id)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(stored_path.exists())
        self.assertEqual(ScanDocument.objects.count(), 0)
        self.assertEqual(LoteDeGuia.objects.count(), 0)

    def test_guide_link_requires_a_manual_code(self):
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )

        response = self.client.post(
            "/api/documentos/%s/vincular-guia/" % document.id,
            {"guia": ""},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(LoteDeGuia.objects.count(), 0)

    def test_local_reports_include_registered_data_and_disclose_oracle_limit(self):
        status_record = Status.objects.create(name="Conferida")
        LoteDeGuia.objects.create(
            guia="GUIA-008", lote=self.lote, status=status_record
        )
        LoteDeGuia.objects.create(guia="=2+2", lote=self.lote, status=status_record)
        ScanDocument.objects.create(lote=self.lote, nome_original="guia.pdf")

        response = self.client.get("/api/relatorios/")
        report = response.json()
        csv_response = self.client.get("/api/relatorios/guias.csv")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(report["oracle_integrado"])
        self.assertEqual(report["totais"]["guias_registradas"], 2)
        self.assertEqual(report["totais"]["guias_em_lotes"], 2)
        self.assertEqual(report["totais"]["arquivos_digitalizados"], 1)
        self.assertEqual(report["totais"]["documentos"], 1)
        self.assertIsNone(report.get("resumo_admin"))
        self.assertIn("serie_diaria", report)
        self.assertEqual(len(report["serie_diaria"]), report["filtro"]["dias"])
        self.assertIn("pendencias", report)
        self.assertEqual(report["pendencias"]["ocr_pendente"], 1)
        self.assertEqual(report["lotes"][0]["documentos_count"], 1)
        self.assertIn("locais", report["observacao"])
        self.assertEqual(csv_response.status_code, 200)
        csv_content = csv_response.content.decode("utf-8-sig")
        self.assertIn("GUIA-008", csv_content)
        self.assertIn("'=2+2", csv_content)

    def test_operational_report_resumo_admin_only_for_admin(self):
        from django.utils import timezone

        admin = get_user_model().objects.create_user(
            username="admin-relatorio", password="test-password"
        )
        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(admin)
        hoje = timezone.localdate()
        caixa = Caixa.objects.create(caixa="CX-REL", created_by=self.user)
        Guia.objects.create(
            guia="G-ADMIN-1",
            arquivo="guia-admin.pdf",
            data_guia=hoje,
            created_by=self.user,
            caixa=caixa,
        )
        Guia.objects.create(guia="G-ADMIN-2", created_by=admin)

        self.client.force_authenticate(self.user)
        editor_payload = self.client.get("/api/relatorios/").json()
        self.assertIsNone(editor_payload.get("resumo_admin"))

        self.client.force_authenticate(admin)
        admin_payload = self.client.get("/api/relatorios/").json()
        resumo = admin_payload.get("resumo_admin")
        self.assertIsNotNone(resumo)
        self.assertGreaterEqual(resumo["guias_definitivas"], 2)
        self.assertEqual(resumo["guias_com_arquivo"], 1)
        self.assertGreaterEqual(resumo["caixas"], 1)
        self.assertEqual(len(resumo["serie_ultimos_14_dias"]), 14)
        self.assertIsNone(resumo.get("top_operadores"))
        op_response = self.client.get("/api/relatorios/operadores/")
        self.assertEqual(op_response.status_code, 200)
        usernames = {
            row["username"] for row in op_response.json()["usuarios_resumo"]
        }
        self.assertIn("digitalizador", usernames)

    def test_operational_report_scopes_by_department_id(self):
        from core.models import Department

        operacional = Department.objects.get(slug="operacional")
        juridico = Department.objects.get(slug="juridico")
        self.lote.department = operacional
        self.lote.save()
        lote_juridico = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1,
            nome_do_lote="Lote juridico",
            department=juridico,
        )
        LoteDeGuia.objects.create(guia="GUIA-OP-DEPT", lote=self.lote)
        LoteDeGuia.objects.create(guia="GUIA-JUR-DEPT", lote=lote_juridico)

        admin = get_user_model().objects.create_user(
            username="admin-dept-report", password="test-password"
        )
        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(admin)
        self.client.force_authenticate(admin)

        todos = self.client.get("/api/relatorios/?periodo_dias=7").json()
        juridico_only = self.client.get(
            f"/api/relatorios/?periodo_dias=7&department_id={juridico.id}"
        ).json()
        operacional_only = self.client.get(
            f"/api/relatorios/?periodo_dias=7&department_id={operacional.id}"
        ).json()

        self.assertEqual(todos["filtro"]["department_nome"], "Todos os setores")
        self.assertEqual(todos["totais"]["guias_em_lotes"], 2)
        self.assertEqual(juridico_only["filtro"]["department_id"], juridico.id)
        self.assertEqual(juridico_only["totais"]["guias_em_lotes"], 1)
        self.assertIsNone(juridico_only.get("resumo_admin"))
        self.assertEqual(operacional_only["totais"]["guias_em_lotes"], 1)
        self.assertIsNotNone(operacional_only.get("resumo_admin"))

        csv_jur = self.client.get(
            f"/api/relatorios/guias.csv?department_id={juridico.id}"
        )
        csv_body = csv_jur.content.decode("utf-8-sig")
        self.assertEqual(csv_jur.status_code, 200)
        self.assertIn("GUIA-JUR-DEPT", csv_body)
        self.assertNotIn("GUIA-OP-DEPT", csv_body)

    def test_operational_report_period_and_serie_for_all_users(self):
        from django.utils import timezone

        LoteDeGuia.objects.create(guia="SERIE-1", lote=self.lote)
        seven = self.client.get("/api/relatorios/?periodo_dias=7").json()
        self.assertEqual(seven["filtro"]["dias"], 7)
        self.assertEqual(len(seven["serie_diaria"]), 7)
        soma_guias = sum(day["guias_em_lotes"] for day in seven["serie_diaria"])
        self.assertGreaterEqual(soma_guias, 1)
        self.assertIn("comparativo", seven)
        self.assertIsNone(seven["pendencias"]["guias_definitivas_sem_arquivo"])

        admin = get_user_model().objects.create_user(
            username="admin-serie", password="test-password"
        )
        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(admin)
        Guia.objects.create(guia="SERIE-G", created_by=admin)
        self.client.force_authenticate(admin)
        admin_report = self.client.get("/api/relatorios/?periodo_dias=7").json()
        self.assertIsNotNone(admin_report["resumo_admin"])
        self.assertIsNotNone(admin_report["pendencias"]["guias_definitivas_sem_arquivo"])
        self.assertIn("guias_cadastradas", admin_report["serie_diaria"][0])

    def test_operational_report_escopo_periodo_is_lightweight(self):
        LoteDeGuia.objects.create(guia="PER-1", lote=self.lote)
        full = self.client.get("/api/relatorios/?periodo_dias=7").json()
        light = self.client.get("/api/relatorios/?periodo_dias=7&escopo=periodo").json()
        self.assertEqual(light["escopo"], "periodo")
        self.assertEqual(len(light["serie_diaria"]), 7)
        self.assertIn("comparativo", light)
        self.assertIn("guias_por_status", light)
        self.assertIn("periodo", light["totais"])
        self.assertNotIn("lotes", light)
        self.assertIn("totais", full)

    def test_operational_report_period_skips_cadastro_when_flag_off(self):
        admin = get_user_model().objects.create_user(
            username="admin-cad-light", password="test-password"
        )
        admin_group, _ = Group.objects.get_or_create(name="Administradores")
        admin_group.user_set.add(admin)
        self.client.force_authenticate(admin)
        light = self.client.get(
            "/api/relatorios/?periodo_dias=7&escopo=periodo&enriquecer_cadastro=0"
        ).json()
        self.assertEqual(light["escopo"], "periodo")
        for row in light["serie_diaria"]:
            self.assertNotIn("guias_cadastradas", row)
        self.assertIsNone(light["totais"]["periodo"].get("guias_cadastradas"))

    def test_operational_report_custom_date_window(self):
        response = self.client.get(
            "/api/relatorios/?data_inicial=2025-01-01&data_final=2025-01-07"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["filtro"]["dias"], 7)
        self.assertEqual(len(payload["serie_diaria"]), 7)
        self.assertEqual(payload["filtro"]["de"], "2025-01-01")
        self.assertEqual(payload["filtro"]["ate"], "2025-01-07")
        self.assertEqual(payload["filtro"]["criterio"], "data_guia")
        self.assertIn("periodo", payload["totais"])

    def test_operational_report_counts_scan_by_linked_data_guia(self):
        from datetime import datetime

        from django.utils import timezone

        status_record = Status.objects.create(name="Conferida-Scan")
        lote_guia = LoteDeGuia.objects.create(
            guia="SCAN-1",
            lote=self.lote,
            status=status_record,
            data_guia=date(2025, 9, 10),
        )
        scan = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="scan.pdf",
            guia_vinculada=lote_guia,
        )
        ScanDocument.objects.filter(pk=scan.pk).update(
            created_at=timezone.make_aware(datetime(2025, 9, 12, 10, 0, 0)),
        )
        report = self.client.get(
            "/api/relatorios/?data_inicial=2025-09-01&data_final=2025-09-30"
        ).json()
        self.assertGreaterEqual(
            report["comparativo"]["arquivos_digitalizados"]["atual"], 1
        )
        self.assertGreaterEqual(
            report["comparativo"]["arquivos_digitalizados_scan"]["atual"], 1
        )
        self.assertIn(
            "arquivos_digitalizados_scan",
            report["serie_diaria"][0],
        )

    def test_operational_report_epoca_guia_and_scan_day_can_differ(self):
        from datetime import datetime

        from django.utils import timezone

        status_record = Status.objects.create(name="Conferida-Epoca")
        lote_guia = LoteDeGuia.objects.create(
            guia="SCAN-EP",
            lote=self.lote,
            status=status_record,
            data_guia=date(2025, 9, 10),
        )
        scan = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="scan-late.pdf",
            guia_vinculada=lote_guia,
        )
        ScanDocument.objects.filter(pk=scan.pk).update(
            created_at=timezone.make_aware(datetime(2025, 10, 5, 10, 0, 0)),
        )
        sept = self.client.get(
            "/api/relatorios/?data_inicial=2025-09-01&data_final=2025-09-30"
        ).json()
        self.assertGreaterEqual(
            sept["comparativo"]["arquivos_digitalizados"]["atual"], 1
        )
        self.assertEqual(
            sept["comparativo"]["arquivos_digitalizados_scan"]["atual"], 0
        )
        ocr_total = sum(
            row["total"] for row in sept["documentos_por_status"]
        )
        self.assertEqual(ocr_total, 0)

    def test_operational_report_counts_guia_by_data_guia_in_window(self):
        status_record = Status.objects.create(name="Conferida-Data")
        LoteDeGuia.objects.create(
            guia="DG-1",
            lote=self.lote,
            status=status_record,
            data_guia=date(2025, 8, 15),
        )
        report = self.client.get(
            "/api/relatorios/?data_inicial=2025-08-01&data_final=2025-08-31"
        ).json()
        self.assertGreaterEqual(
            report["comparativo"]["guias_em_lotes"]["atual"], 1
        )

    def test_operational_report_status_matches_period_totals(self):
        status_record = Status.objects.create(name="Conferida-Periodo")
        LoteDeGuia.objects.create(
            guia="PER-STATUS", lote=self.lote, status=status_record
        )
        report = self.client.get("/api/relatorios/?periodo_dias=7").json()
        atual = report["comparativo"]["guias_em_lotes"]["atual"]
        self.assertEqual(report["totais"]["periodo"]["guias_em_lotes"], atual)
        soma_status = sum(row["total"] for row in report["guias_por_status"])
        self.assertEqual(soma_status, atual)

    def test_operational_report_rejects_interval_over_max_days(self):
        response = self.client.get(
            "/api/relatorios/?data_inicial=2020-01-01&data_final=2024-12-31"
        )
        self.assertEqual(response.status_code, 400)

    def test_digitalizar_lote_skips_scanner_list_for_well_formed_device(self):
        def fake_batch(device, output_dir, **kwargs):
            path = Path(output_dir) / "guia-1.pdf"
            path.write_bytes(b"%PDF-1.4\narquivo de teste")
            return [str(path)]

        with patch(
            "core.views.list_scanners",
            side_effect=AssertionError("list_scanners nao deve rodar no fast path"),
        ) as list_mock, patch("core.views.scan_batch_split_pdf", side_effect=fake_batch):
            response = self.client.post(
                "/api/lotes/%s/digitalizar-lote/" % self.lote.id,
                {"device": "twain|Scanner de teste", "source": "feeder", "dpi": 200},
                format="json",
            )
        list_mock.assert_not_called()
        self.assertEqual(response.status_code, 201)

    def test_digitalizar_lote_uses_local_only_scanner_list_for_legacy_id(self):
        def fake_batch(device, output_dir, **kwargs):
            path = Path(output_dir) / "guia-1.pdf"
            path.write_bytes(b"%PDF-1.4\narquivo de teste")
            return [str(path)]

        from core.scanner_backends.registry import ScannerDiscoveryResult

        devices = [
            {
                "device": "sane:epson2:libusb:001:012:345",
                "description": "Epson (SANE)",
                "backend": "sane",
                "driver": "sane",
            }
        ]
        with patch(
            "core.views.list_scanners",
            return_value=ScannerDiscoveryResult(
                devices=devices,
                discovery=[],
                warnings=[],
                discovery_summary="1 dispositivo(s) local(is) (USB/TWAIN/WIA).",
            ),
        ) as list_mock, patch("core.views.scan_batch_split_pdf", side_effect=fake_batch):
            response = self.client.post(
                "/api/lotes/%s/digitalizar-lote/" % self.lote.id,
                {
                    "device": "epson2:libusb:001:012:345",
                    "source": "feeder",
                    "dpi": 200,
                },
                format="json",
            )
        list_mock.assert_called_once_with(local_only=True)
        self.assertEqual(response.status_code, 201)

    def test_scan_batch_into_lot_creates_multiple_documents(self):
        def fake_batch(device, output_dir, **kwargs):
            paths = []
            for index in (1, 2):
                path = Path(output_dir) / ("guia-%s.pdf" % index)
                path.write_bytes(b"%PDF-1.4\narquivo de teste")
                paths.append(str(path))
            return paths

        with patch(
            "core.views._resolve_scanner_device",
            return_value="twain|Scanner",
        ), patch("core.views.scan_batch_split_pdf", side_effect=fake_batch):
            response = self.client.post(
                "/api/lotes/%s/digitalizar-lote/" % self.lote.id,
                {"device": "twain|Scanner", "source": "feeder", "dpi": 200},
                format="json",
            )

        if response.status_code != 201:
            self.fail(response.content.decode("utf-8"))
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["pages_scanned"], 2)
        self.assertEqual(len(body["documentos"]), 2)
        self.assertEqual(ScanDocument.objects.filter(lote=self.lote).count(), 2)
        for document in ScanDocument.objects.filter(lote=self.lote):
            self.assertEqual(
                document.status_processamento, ScanDocument.ProcessingStatus.PENDING
            )

    def test_process_lote_links_guides_by_barcode(self):
        LoteDeGuia.objects.create(lote=self.lote, guia="1234567890")
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        with patch(
            "core.views.extract_document_data",
            return_value=("texto", "1234567890", ""),
        ):
            response = self.client.post(
                "/api/lotes/%s/processar-lote/" % self.lote.id
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["vinculados"], 1)
        document.refresh_from_db()
        self.assertEqual(document.guia_vinculada.guia, "1234567890")

    def test_arquivo_endpoint_serves_pdf_inline_and_embeddable(self):
        document = ScanDocument.objects.create(lote=self.lote, nome_original="Guia 3")
        document.arquivo.save("scan_sem_extensao", self.upload_pdf(), save=True)

        response = self.client.get("/api/documentos/%s/arquivo/" % document.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertIn(".pdf", response["Content-Disposition"])
        response.close()

    def test_arquivo_endpoint_uses_stored_extension(self):
        document = ScanDocument.objects.create(lote=self.lote, nome_original="Guia 4")
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.get("/api/documentos/%s/arquivo/" % document.id)

        self.assertEqual(response["Content-Type"], "application/pdf")
        response.close()

    def test_arquivo_endpoint_returns_404_without_file(self):
        document = ScanDocument.objects.create(lote=self.lote, nome_original="Guia 5")

        response = self.client.get("/api/documentos/%s/arquivo/" % document.id)

        self.assertEqual(response.status_code, 404)

    def test_process_lote_survives_document_without_file(self):
        broken = ScanDocument.objects.create(
            lote=self.lote, nome_original="sem-arquivo.pdf"
        )
        good = ScanDocument.objects.create(lote=self.lote, nome_original="guia.pdf")
        good.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        with patch(
            "core.views.extract_document_data",
            return_value=("texto", "1234567890", ""),
        ):
            response = self.client.post(
                "/api/lotes/%s/processar-lote/" % self.lote.id
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["processados"], 2)
        self.assertEqual(
            [row["documento_id"] for row in payload["erros"]], [broken.id]
        )
        broken.refresh_from_db()
        self.assertEqual(
            broken.status_processamento, ScanDocument.ProcessingStatus.FAILED
        )
        good.refresh_from_db()
        self.assertEqual(good.guia_vinculada.guia, "1234567890")

    def _guide(self, code, status_name, **overrides):
        status_record, _ = Status.objects.get_or_create(name=status_name)
        fields = {
            "guia": code,
            "data_guia": "2026-10-21",
            "empresa": "3",
            "linha": "803",
            "carro": "0013203",
            "placa": "TUI 4C17",
            "matricula_motorista": "100",
            "nome_motorista": "MOTORISTA TESTE",
            "lote": self.lote,
            "status": status_record,
        }
        fields.update(overrides)
        return LoteDeGuia.objects.create(**fields)

    def test_send_lote_moves_registered_guides_to_database(self):
        registered = self._guide("1111111111", "Registrada")
        duplicated = self._guide("2222222222", "Registrada")
        Guia.objects.create(guia="2222222222")
        waiting = self._guide(
            "3333333333", "Aguardando conferencia", nome_motorista="", placa=""
        )

        response = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["enviadas"], 1)
        self.assertEqual(payload["duplicadas"], 1)
        self.assertEqual(payload["pendentes"], 1)
        self.assertTrue(Guia.objects.filter(guia="1111111111", lote_id=self.lote.id).exists())
        self.assertEqual(Guia.objects.filter(guia="2222222222").count(), 1)
        self.assertFalse(Guia.objects.filter(guia="3333333333").exists())
        registered.refresh_from_db()
        duplicated.refresh_from_db()
        waiting.refresh_from_db()
        self.assertEqual(registered.status.name, "Concluida")
        self.assertEqual(duplicated.status.name, "Duplicada")
        self.assertEqual(waiting.status.name, "Aguardando conferencia")

    def test_send_lote_stream_returns_progress_events(self):
        self._guide("1111111111", "Registrada")
        response = self.client.post(
            "/api/lotes/%s/enviar-lote/?stream=1" % self.lote.id
        )
        self.assertEqual(response.status_code, 200)
        raw = b"".join(response.streaming_content).decode("utf-8")
        lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
        self.assertTrue(lines)
        self.assertEqual(lines[0]["type"], "start")
        self.assertEqual(lines[-1]["type"], "complete")
        self.assertEqual(lines[-1]["summary"]["enviadas"], 1)

    def test_send_lote_resend_after_manual_correction(self):
        waiting = self._guide(
            "4444444444", "Aguardando conferencia", nome_motorista="", placa=""
        )
        first = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id).json()
        self.assertEqual(first["enviadas"], 0)
        self.assertEqual(first["pendentes"], 1)

        registered, _ = Status.objects.get_or_create(name="Registrada")
        waiting.nome_motorista = "MOTORISTA CORRIGIDO"
        waiting.placa = "ABC 1D23"
        waiting.status = registered
        waiting.save()

        second = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id).json()
        self.assertEqual(second["enviadas"], 1)
        self.assertEqual(second["pendentes"], 0)
        self.assertTrue(Guia.objects.filter(guia="4444444444").exists())

        third = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id).json()
        self.assertEqual(third["enviadas"], 0)
        self.assertEqual(third["ignoradas"], 1)
        self.assertEqual(Guia.objects.filter(guia="4444444444").count(), 1)

    def test_scanner_api_reports_detected_devices(self):
        devices = [
            {
                "device": "twain|Scanner B",
                "description": "Scanner B (TWAIN)",
                "backend": "naps2",
                "driver": "twain",
                "interface": "twain",
            },
            {
                "device": "twain|Scanner A",
                "description": "Scanner A (TWAIN)",
                "backend": "naps2",
                "driver": "twain",
                "interface": "twain",
            },
        ]
        from core.scanner_backends.registry import ScannerDiscoveryResult

        with patch(
            "core.views.list_scanners",
            return_value=ScannerDiscoveryResult(
                devices=devices,
                discovery=[{"step": "twain", "count": 2, "status": "ok"}],
                warnings=[],
                discovery_summary="2 dispositivo(s) local(is) (USB/TWAIN/WIA).",
            ),
        ), patch(
            "core.views.scanner_capabilities",
            return_value={
                "backend": "naps2",
                "local_agent": "django",
                "protocols": [{"id": "escl", "label": "eSCL", "note": ""}],
            },
        ):
            response = self.client.get("/api/digitalizacao/scanners/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["device_count"], 2)
        self.assertIn("refreshed_at", payload)
        self.assertEqual(len(payload["devices"]), 2)
        self.assertEqual(payload["backend"], "naps2")
        self.assertEqual(payload["capabilities"]["local_agent"], "django")
        self.assertTrue(payload["capabilities"]["protocols"])

    def test_scanner_api_ignores_network_and_keeps_local_printer(self):
        from core.scanner_backends.registry import ScannerDiscoveryResult

        devices = [
            {
                "device": "escl|http://192.168.1.50/eSCL/",
                "description": "eSCL 192.168.1.50 (REDE)",
                "backend": "naps2",
                "driver": "escl",
                "source": "network",
                "location": "network",
            },
            {
                "device": "wia|HP LaserJet",
                "description": "HP LaserJet (WIA)",
                "backend": "naps2",
                "driver": "wia",
                "source": "local",
                "location": "server_usb",
            },
        ]
        with patch(
            "core.views.list_scanners",
            return_value=ScannerDiscoveryResult(
                devices=devices,
                discovery=[{"step": "wia", "count": 1, "status": "ok", "duration_ms": 100}],
                warnings=[],
                discovery_summary="1 dispositivo(s) local(is) (USB/TWAIN/WIA).",
            ),
        ) as list_mock, patch(
            "core.views.scanner_capabilities",
            return_value={
                "platform": "win32",
                "requires_local_backend": True,
                "backend": "naps2",
            },
        ):
            response = self.client.get("/api/digitalizacao/scanners/?deep=1")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        list_mock.assert_called_once_with(local_only=True)
        self.assertEqual(payload["device_count"], 1)
        self.assertEqual(payload["devices"][0]["device"], "wia|HP LaserJet")
        self.assertEqual(payload["network_device_count"], 0)
        self.assertFalse(payload["deep_scan"])
        self.assertTrue(payload["local_only"])


class IntegrationApiTests(TestCase):
    def setUp(self):
        from core.module_permissions import seed_default_group_permissions

        self.client = APIClient()
        seed_default_group_permissions()
        self.admin = get_user_model().objects.create_user(
            username="admin", password="test-password"
        )
        Group.objects.get_or_create(name="Administradores")[0].user_set.add(self.admin)
        self.editor = get_user_model().objects.create_user(
            username="digitador", password="test-password"
        )
        Group.objects.get_or_create(name="Digitalizadores")[0].user_set.add(self.editor)

    def test_admin_can_read_integration_status_without_password(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/integracao/status/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("oracle", payload)
        self.assertNotIn("oracle_password", payload)

    def test_non_admin_cannot_save_oracle_config(self):
        self.client.force_authenticate(self.editor)
        response = self.client.put(
            "/api/integracao/oracle/",
            {"oracle_host": "10.0.0.1"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
        },
        clear=False,
    )
    @patch("core.integration_views.ping_wasabi_detail")
    def test_admin_wasabi_test_ok(self, mock_ping):
        mock_ping.return_value = {"ok": True, "detail": "OK", "bucket": "redentor"}
        self.client.force_authenticate(self.admin)
        response = self.client.post("/api/integracao/wasabi/test/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
        },
        clear=False,
    )
    def test_non_admin_cannot_wasabi_test(self):
        self.client.force_authenticate(self.editor)
        response = self.client.post("/api/integracao/wasabi/test/")
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
        },
        clear=False,
    )
    @patch("core.integration_views.head_object_info")
    def test_admin_wasabi_verify_found(self, mock_head):
        from core.models import Guia

        Guia.objects.create(guia="1112223334", arquivo="9/guia.pdf")
        mock_head.return_value = {
            "exists": True,
            "verified": True,
            "wasabi_key": "9/guia.pdf",
            "bucket": "redentor",
            "content_length": 100,
            "last_modified": "2026-10-21T12:00:00+00:00",
            "detail": "Objeto encontrado no Wasabi.",
        }
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/integracao/wasabi/verificar/?guia=1112223334")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["verified"])
        self.assertEqual(payload["wasabi_key"], "9/guia.pdf")

    def test_non_admin_cannot_wasabi_verify(self):
        self.client.force_authenticate(self.editor)
        response = self.client.get("/api/integracao/wasabi/verificar/?guia=1")
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
            "REDGED_WASABI_KEY_PREFIX": "redged/",
        },
        clear=False,
    )
    @patch("core.integration_views.list_objects_page")
    def test_admin_wasabi_list_objects(self, mock_list):
        mock_list.return_value = {
            "ok": True,
            "bucket": "redentor",
            "prefix": "redged/13924/",
            "objects": [
                {
                    "key": "redged/13924/3026129874.pdf",
                    "size": 1200,
                    "last_modified": "2026-10-27T12:00:00+00:00",
                }
            ],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": "1 objeto(s) nesta pagina.",
        }
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/integracao/wasabi/objetos/?prefix=13924/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["objects"]), 1)
        mock_list.assert_called_once()
        self.assertEqual(mock_list.call_args.kwargs["prefix_suffix"], "13924/")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
            "REDGED_WASABI_KEY_PREFIX": "redged/",
        },
        clear=False,
    )
    def test_non_admin_cannot_list_wasabi_objects(self):
        self.client.force_authenticate(self.editor)
        response = self.client.get("/api/integracao/wasabi/objetos/")
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
            "REDGED_WASABI_KEY_PREFIX": "redged/",
        },
        clear=False,
    )
    @patch("core.integration_views.delete_object")
    def test_admin_wasabi_delete_object(self, mock_delete):
        mock_delete.return_value = {"removed": True, "detail": "Objeto removido do Wasabi."}
        Guia.objects.create(guia="3026129874", arquivo="redged/13924/3026129874.pdf")
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/wasabi/objetos/apagar/",
            {"key": "redged/13924/3026129874.pdf"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(Guia.objects.get(guia="3026129874").arquivo, "")
        mock_delete.assert_called_once_with("redged/13924/3026129874.pdf")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
            "REDGED_WASABI_KEY_PREFIX": "redged/",
        },
        clear=False,
    )
    def test_wasabi_delete_rejects_key_outside_prefix(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/wasabi/objetos/apagar/",
            {"key": "outro/outside.pdf"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544,1326312268,3026129874"},
        clear=False,
    )
    def test_admin_liberar_guia_reenvio(self):
        caixa = Caixa.objects.create(caixa="CX-LIB")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        duplicada = Status.objects.create(name="Duplicada", highlight_color="#dc2626")
        registrada = Status.objects.create(name="Registrada", highlight_color="#10b981")
        Guia.objects.create(guia="4726712544", caixa=caixa, lote_id=lote.id)
        LoteDeGuia.objects.create(
            guia="4726712544", caixa=caixa, lote=lote, status=duplicada
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {
                "guia": "4726712544",
                "lote_id": lote.id,
                "remover_do_lote": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertFalse(Guia.objects.filter(guia="4726712544").exists())
        guide = LoteDeGuia.objects.get(guia="4726712544", lote=lote)
        self.assertEqual(guide.status_id, registrada.id)

    @patch.dict(os.environ, {"REDGED_TEST_GUIA_NUMEROS": ""}, clear=False)
    def test_liberar_reenvio_requires_allowlist_configured(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {"guia": "4726712544", "lote_id": 1},
            format="json",
        )
        self.assertEqual(response.status_code, 503)

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544"},
        clear=False,
    )
    def test_liberar_reenvio_rejects_guia_outside_allowlist(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {"guia": "9999999999", "lote_id": 1},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544"},
        clear=False,
    )
    @patch("core.integration_views.delete_object")
    def test_admin_liberar_reenvio_concluida_and_wasabi(self, mock_delete):
        mock_delete.return_value = {"removed": True, "detail": "ok", "wasabi_key": "redged/1/x.pdf"}
        caixa = Caixa.objects.create(caixa="CX-CONC")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        concluida = Status.objects.create(name="Concluida", highlight_color="#2563eb")
        registrada = Status.objects.create(name="Registrada", highlight_color="#10b981")
        Guia.objects.create(
            guia="4726712544",
            caixa=caixa,
            lote_id=lote.id,
            arquivo="redged/13924/4726712544.pdf",
        )
        LoteDeGuia.objects.create(
            guia="4726712544", caixa=caixa, lote=lote, status=concluida
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {
                "guia": "4726712544",
                "lote_id": lote.id,
                "remover_do_lote": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["wasabi_removido"])
        mock_delete.assert_called()
        self.assertIn(
            "redged/13924/4726712544.pdf",
            [call.args[0] for call in mock_delete.call_args_list],
        )
        self.assertFalse(Guia.objects.filter(guia="4726712544").exists())
        guide = LoteDeGuia.objects.get(guia="4726712544", lote=lote)
        self.assertEqual(guide.status_id, registrada.id)

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544"},
        clear=False,
    )
    @patch("core.integration_views.delete_object")
    def test_remover_do_lote_apaga_documento_e_guia_lote(self, mock_delete):
        mock_delete.return_value = {"removed": True, "detail": "ok"}
        caixa = Caixa.objects.create(caixa="CX-RM")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        concluida = Status.objects.create(name="Concluida", highlight_color="#2563eb")
        Guia.objects.create(
            guia="4726712544",
            caixa=caixa,
            lote_id=lote.id,
            arquivo="redged/13924/4726712544.pdf",
        )
        guide = LoteDeGuia.objects.create(
            guia="4726712544", caixa=caixa, lote=lote, status=concluida
        )
        ScanDocument.objects.create(
            lote=lote,
            guia_vinculada=guide,
            nome_original="4726712544.pdf",
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {"guia": "4726712544", "lote_id": lote.id, "remover_do_lote": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["documentos_removidos"], 1)
        self.assertEqual(payload["lote_guias_removidas"], 1)
        self.assertFalse(LoteDeGuia.objects.filter(pk=guide.pk).exists())
        self.assertFalse(ScanDocument.objects.filter(lote=lote).exists())

    def test_non_admin_cannot_liberar_guia_reenvio(self):
        self.client.force_authenticate(self.editor)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio/",
            {"guia": "4726712544", "lote_id": 1},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544,1326312268"},
        clear=False,
    )
    @patch("core.integration_views.delete_object")
    def test_liberar_reenvio_lote_remove_two_guias(self, mock_delete):
        mock_delete.return_value = {"removed": True, "detail": "ok"}
        caixa = Caixa.objects.create(caixa="CX-BULK")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        concluida = Status.objects.create(name="Concluida", highlight_color="#2563eb")
        codes = ["4726712544", "1326312268"]
        for code in codes:
            guide = LoteDeGuia.objects.create(
                guia=code, caixa=caixa, lote=lote, status=concluida
            )
            Guia.objects.create(guia=code, caixa=caixa, lote_id=lote.id, arquivo=f"redged/x/{code}.pdf")
            ScanDocument.objects.create(
                lote=lote,
                guia_vinculada=guide,
                nome_original=f"{code}.pdf",
            )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio-lote/",
            {"lote_id": lote.id, "guias": codes, "remover_do_lote": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["summary"]["ok"], 2)
        self.assertEqual(payload["summary"]["failed"], 0)
        self.assertFalse(ScanDocument.objects.filter(lote=lote).exists())
        self.assertFalse(Guia.objects.filter(guia__in=codes).exists())

    @patch.dict(
        os.environ,
        {"REDGED_TEST_GUIA_NUMEROS": "4726712544"},
        clear=False,
    )
    @patch("core.integration_views.delete_object")
    def test_liberar_reenvio_lote_partial_allowlist_failure(self, mock_delete):
        mock_delete.return_value = {"removed": True, "detail": "ok"}
        caixa = Caixa.objects.create(caixa="CX-BULK2")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, caixa=caixa)
        concluida = Status.objects.create(name="Concluida", highlight_color="#2563eb")
        guide = LoteDeGuia.objects.create(
            guia="4726712544", caixa=caixa, lote=lote, status=concluida
        )
        Guia.objects.create(
            guia="4726712544",
            caixa=caixa,
            lote_id=lote.id,
            arquivo="redged/x/4726712544.pdf",
        )
        ScanDocument.objects.create(
            lote=lote,
            guia_vinculada=guide,
            nome_original="4726712544.pdf",
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            "/api/integracao/guia/liberar-reenvio-lote/",
            {
                "lote_id": lote.id,
                "guias": ["4726712544", "9999999999"],
                "remover_do_lote": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["summary"]["ok"], 1)
        self.assertEqual(payload["summary"]["failed"], 1)
        forbidden = next(r for r in payload["results"] if r["guia"] == "9999999999")
        self.assertEqual(forbidden["status"], "forbidden")
        self.assertFalse(Guia.objects.filter(guia="4726712544").exists())

    def test_oracle_pool_survives_consecutive_get_pool_calls(self):
        from core.integration_service import OracleSettings
        from core.integrations import oracle_globus as oracle_module

        oracle_module.invalidate_pool()
        settings = OracleSettings(
            enabled=True,
            host="172.20.1.1",
            port=1521,
            service="ORCL",
            user="globus",
            password="secret",
            use_tcps=False,
            wallet_dir="",
            config_dir="",
        )
        mock_pool = MagicMock()
        with patch.object(
            oracle_module, "get_oracle_settings", return_value=settings
        ), patch.object(
            oracle_module, "ensure_oracle_client_initialized"
        ), patch(
            "oracledb.create_pool", return_value=mock_pool
        ):
            pool_first, _ = oracle_module._get_pool()
            pool_second, _ = oracle_module._get_pool()
        self.assertIs(pool_first, mock_pool)
        self.assertIs(pool_second, mock_pool)
        oracle_module.invalidate_pool()

    def test_oracle_guia_lookup_returns_service_unavailable_when_offline(self):
        from core.integrations.oracle_globus import OracleUnavailable

        self.client.force_authenticate(self.editor)
        with patch(
            "core.integration_views.fetch_guia_by_codigo",
            side_effect=OracleUnavailable("Oracle indisponivel."),
        ):
            response = self.client.get("/api/oracle/guias/?guia=123")
        self.assertEqual(response.status_code, 503)

    def test_oracle_funcionario_lookup_returns_driver_name(self):
        import core.integrations.oracle_globus as oracle_module

        self.client.force_authenticate(self.editor)
        rows = [{"codigoempresa": 1, "codfunc": "1234", "nomefunc": "JOSE DA SILVA  "}]
        with patch.object(oracle_module, "_execute", return_value=rows) as execute_mock:
            response = self.client.get("/api/oracle/funcionarios/?matricula=1234&empresa=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["results"],
            [{"matricula": "1234", "nome": "JOSE DA SILVA", "empresa": "1"}],
        )
        sql, params = execute_mock.call_args.args
        self.assertIn(":empresa", sql)
        self.assertEqual(params["matricula"], "1234")
        self.assertEqual(params["empresa"], "1")

    def test_oracle_funcionario_lookup_retries_without_empresa(self):
        import core.integrations.oracle_globus as oracle_module

        self.client.force_authenticate(self.editor)
        rows = [{"codigoempresa": 2, "codfunc": "77", "nomefunc": "MARIA"}]
        with patch.object(oracle_module, "_execute", side_effect=[[], rows]) as execute_mock:
            response = self.client.get("/api/oracle/funcionarios/?matricula=77&empresa=TRANSPORTES")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"][0]["nome"], "MARIA")
        self.assertEqual(execute_mock.call_count, 2)
        self.assertNotIn(":empresa", execute_mock.call_args.args[0])

    def test_oracle_funcionario_lookup_not_found_returns_empty(self):
        import core.integrations.oracle_globus as oracle_module

        self.client.force_authenticate(self.editor)
        with patch.object(oracle_module, "_execute", return_value=[]):
            response = self.client.get("/api/oracle/funcionarios/?matricula=999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"], [])

    def test_oracle_funcionario_lookup_rejects_invalid_input(self):
        self.client.force_authenticate(self.editor)
        self.assertEqual(self.client.get("/api/oracle/funcionarios/").status_code, 400)
        self.assertEqual(
            self.client.get("/api/oracle/funcionarios/?matricula=12%3B%20DROP").status_code, 400
        )

    def test_oracle_funcionario_lookup_returns_503_when_offline(self):
        import core.integrations.oracle_globus as oracle_module

        self.client.force_authenticate(self.editor)
        with patch.object(
            oracle_module, "_execute", side_effect=oracle_module.OracleUnavailable("Oracle indisponivel.")
        ):
            response = self.client.get("/api/oracle/funcionarios/?matricula=1234")
        self.assertEqual(response.status_code, 503)

    def test_missing_guides_report_uses_oracle_rows(self):
        self.client.force_authenticate(self.editor)
        # Paridade GED antigo: so Guia (DB_REDGED) exclui; LoteDeGuia nao conta.
        Guia.objects.create(guia="100", arquivo="")
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1)
        LoteDeGuia.objects.create(guia="300", lote=lote)
        oracle_rows = [
            {
                "cod_guia": "100",
                "nomefunc": "A",
                "codfunc": "1",
                "prefixoveic": "10",
                "placaatualveic": "ABC",
                "codigolinha": "600",
            },
            {
                "cod_guia": "200",
                "nomefunc": "B",
                "codfunc": "2",
                "prefixoveic": "20",
                "placaatualveic": "DEF",
                "codigolinha": "700",
            },
            {
                "cod_guia": "300",
                "nomefunc": "C",
                "codfunc": "3",
                "prefixoveic": "30",
                "placaatualveic": "GHI",
                "codigolinha": "800",
            },
        ]
        with patch(
            "core.integration_views.fetch_guias_por_viagem",
            return_value=oracle_rows,
        ):
            response = self.client.get(
                "/api/relatorios/guias-nao-digitalizadas/?data_inicial=2024-01-01&empresa=1"
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total_oracle"], 3)
        self.assertEqual(payload["total_ausentes"], 2)
        self.assertEqual(payload["page"], 1)
        self.assertEqual(payload["page_size"], 50)
        missing_codes = [item["guia"] for item in payload["nao_digitalizadas"]]
        self.assertEqual(missing_codes, ["200", "300"])
        self.assertEqual(payload["nao_digitalizadas"][0]["linha"], "700")

        with patch(
            "core.integration_views.fetch_guias_por_viagem",
            return_value=oracle_rows,
        ):
            page2 = self.client.get(
                "/api/relatorios/guias-nao-digitalizadas/"
                "?data_inicial=2024-01-01&empresa=1&page=2&page_size=1"
            )
        self.assertEqual(page2.status_code, 200)
        page2_payload = page2.json()
        self.assertEqual(page2_payload["total_ausentes"], 2)
        self.assertEqual(page2_payload["page"], 2)
        self.assertEqual(page2_payload["page_size"], 1)
        self.assertEqual(page2_payload["pages"], 2)
        self.assertEqual([item["guia"] for item in page2_payload["nao_digitalizadas"]], ["300"])

    def test_operational_report_marks_oracle_when_ping_succeeds(self):
        self.client.force_authenticate(self.editor)
        with patch("core.views.is_oracle_configured", return_value=True):
            with patch("core.views.ping_oracle", return_value=True):
                response = self.client.get("/api/relatorios/")
        self.assertTrue(response.json()["oracle_integrado"])

    def test_oracle_guia_search_marks_redged_situation(self):
        from datetime import datetime

        self.client.force_authenticate(self.editor)
        caixa = Caixa.objects.create(caixa="15621")
        Guia.objects.create(guia="100", arquivo="guia-100.pdf", caixa=caixa)
        lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Lote X")
        LoteDeGuia.objects.create(guia="200", lote=lote)
        base = {
            "cod_empresa": 1,
            "dat_viagem_guia": datetime(2026, 11, 4),
            "prefixoveic": "0013278",
            "placaatualveic": "LSA-5585",
            "codfunc": "075594",
            "nomefunc": "JULIO",
            "codigolinha": "600",
        }
        rows = [dict(base, cod_guia=code) for code in ("100", "200", "300")]
        with patch("core.integration_views.search_guias", return_value=rows) as search:
            response = self.client.get(
                "/api/oracle/guias/buscar/?data_inicial=2026-11-04&data_final=2026-11-06"
                "&linha=600&motorista=julio"
            )
        self.assertEqual(response.status_code, 200)
        kwargs = search.call_args.kwargs
        self.assertEqual(str(kwargs["data_inicial"]), "2026-11-04")
        self.assertEqual(str(kwargs["data_final"]), "2026-11-06")
        self.assertEqual(kwargs["text_filters"], {"linha": "600", "motorista": "julio"})
        payload = response.json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["digitalizadas"], 1)
        self.assertFalse(payload["truncated"])
        by_code = {item["guia"]: item for item in payload["results"]}
        self.assertEqual(by_code["100"]["situacao"], "digitalizada")
        self.assertEqual(by_code["100"]["caixa_nome"], "15621")
        self.assertEqual(by_code["100"]["data_guia"], "2026-11-04")
        self.assertEqual(by_code["200"]["situacao"], "em_conferencia")
        self.assertEqual(by_code["200"]["lote_nome"], "Lote X")
        self.assertEqual(by_code["300"]["situacao"], "nao_digitalizada")

    def test_oracle_guia_search_uses_local_guide_when_oracle_misses_number(self):
        from datetime import date

        self.client.force_authenticate(self.editor)
        guide = Guia.objects.create(
            guia="4726724083",
            arquivo="guia-19-K1TDH.pdf",
            data_guia=date(2026, 10, 30),
            empresa="1",
            linha="600",
        )
        with patch("core.integration_views.search_guias", return_value=[]):
            response = self.client.get("/api/oracle/guias/buscar/?guia=4726724083")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["digitalizadas"], 1)
        item = payload["results"][0]
        self.assertEqual(item["situacao"], "digitalizada")
        self.assertEqual(item["guia_id"], guide.id)
        self.assertEqual(item["arquivo"], "guia-19-K1TDH.pdf")
        self.assertEqual(item["data_guia"], "2026-10-30")

    def test_oracle_guia_search_does_not_duplicate_local_guide(self):
        from datetime import datetime

        self.client.force_authenticate(self.editor)
        Guia.objects.create(guia="100", arquivo="guia-100.pdf")
        row = {
            "cod_guia": "100",
            "cod_empresa": 1,
            "dat_viagem_guia": datetime(2026, 11, 4),
            "prefixoveic": "1",
            "placaatualveic": "ABC",
            "codfunc": "1",
            "nomefunc": "A",
            "codigolinha": "600",
        }
        with patch("core.integration_views.search_guias", return_value=[row]):
            response = self.client.get("/api/oracle/guias/buscar/?guia=100")
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["digitalizadas"], 1)
        self.assertEqual(payload["results"][0]["situacao"], "digitalizada")

    def test_oracle_period_search_does_not_add_local_guides(self):
        self.client.force_authenticate(self.editor)
        Guia.objects.create(guia="4726724083", arquivo="guia-19-K1TDH.pdf")
        with patch("core.integration_views.search_guias", return_value=[]):
            response = self.client.get(
                "/api/oracle/guias/buscar/?data_inicial=2026-11-04&data_final=2026-11-06"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)

    def test_oracle_guia_search_requires_guia_or_period(self):
        self.client.force_authenticate(self.editor)
        with patch("core.integration_views.search_guias") as search:
            response = self.client.get("/api/oracle/guias/buscar/?linha=600")
        self.assertEqual(response.status_code, 400)
        search.assert_not_called()

    def test_oracle_guia_search_single_date_and_period_limit(self):
        self.client.force_authenticate(self.editor)
        with patch("core.integration_views.search_guias", return_value=[]) as search:
            response = self.client.get("/api/oracle/guias/buscar/?data_final=2026-11-06")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(str(search.call_args.kwargs["data_inicial"]), "2026-11-06")
            too_long = self.client.get(
                "/api/oracle/guias/buscar/?data_inicial=2026-01-01&data_final=2026-03-01"
            )
            inverted = self.client.get(
                "/api/oracle/guias/buscar/?data_inicial=2026-11-06&data_final=2026-11-01"
            )
        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(inverted.status_code, 400)

    def test_oracle_guia_search_returns_503_when_offline(self):
        from core.integrations.oracle_globus import OracleUnavailable

        self.client.force_authenticate(self.editor)
        with patch(
            "core.integration_views.search_guias",
            side_effect=OracleUnavailable("Oracle indisponivel."),
        ):
            response = self.client.get("/api/oracle/guias/buscar/?guia=4726731502")
        self.assertEqual(response.status_code, 503)

    def test_oracle_guia_search_sql_uses_binds(self):
        from datetime import date

        from core.integrations.oracle_globus import build_guia_search_sql

        sql, params = build_guia_search_sql(guia="4726731502")
        self.assertIn("a.cod_guia = :cod_guia", sql)
        self.assertEqual(params["cod_guia"], "4726731502")

        sql, params = build_guia_search_sql(
            guia="47267",
            data_inicial=date(2026, 11, 4),
            data_final=date(2026, 11, 6),
            text_filters={"motorista": "o'neil_50%"},
        )
        self.assertIn("UPPER(a.cod_guia) LIKE :cod_guia", sql)
        self.assertIn("UPPER(d.nomefunc) LIKE :motorista", sql)
        self.assertNotIn("o'neil", sql.lower())
        self.assertEqual(params["motorista"], "%O'NEIL\\_50\\%%")
        self.assertEqual(params["data_inicial"], "2026-11-04")
        self.assertIn("ROWNUM <= :max_rows", sql)

    def test_secrets_round_trip(self):
        from cryptography.fernet import Fernet

        from core.integration_secrets import decrypt_secrets, encrypt_secrets

        key = Fernet.generate_key().decode("ascii")
        with patch.dict("os.environ", {"REDGED_CONFIG_KEY": key}, clear=False):
            ciphertext = encrypt_secrets({"oracle_password": "segredo"})
            payload = decrypt_secrets(ciphertext)
        self.assertEqual(payload["oracle_password"], "segredo")

    def test_admin_can_save_ldap_config_without_exposing_password(self):
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode("ascii")
        self.client.force_authenticate(self.admin)
        with patch.dict("os.environ", {"REDGED_CONFIG_KEY": key}, clear=False):
            response = self.client.put(
                "/api/integracao/ldap/",
                {
                    "ldap_enabled": True,
                    "ldap_name": "SRV-RD-UCS01",
                    "ldap_host": "10.1.1.40",
                    "ldap_port": 7389,
                    "ldap_base_dn": "dc=grbf,dc=dom",
                    "ldap_bind_dn": "uid=administrator,cn=users,dc=grbf,dc=dom",
                    "ldap_use_bind": True,
                    "ldap_user_filter": "(&(objectClass=inetOrgPerson)(uid=%s))",
                    "ldap_login_attr": "uid",
                    "ldap_password": "segredo-ldap",
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()["ldap"]
        self.assertTrue(payload["enabled"])
        self.assertTrue(payload["configured"])
        self.assertTrue(payload["password_stored"])
        self.assertNotIn("host", payload)
        self.assertNotIn("base_dn", payload)
        self.assertNotIn("bind_dn", payload)
        self.assertNotIn("ldap_password", payload)
        self.assertNotIn("password", payload)
        from core.models import IntegrationConfig

        saved = IntegrationConfig.objects.get(pk=1)
        self.assertEqual(saved.ldap_host, "10.1.1.40")

    @patch("core.integration_views.test_ldap_connection", return_value="Conexao LDAP OK.")
    def test_admin_ldap_test_ok(self, _test):
        from core.models import IntegrationConfig

        config = IntegrationConfig.objects.get_or_create(pk=1)[0]
        config.ldap_enabled = True
        config.ldap_host = "10.1.1.40"
        config.ldap_base_dn = "dc=grbf,dc=dom"
        config.ldap_use_bind = False
        config.save()
        self.client.force_authenticate(self.admin)
        response = self.client.post("/api/integracao/ldap/test/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("OK", response.json()["detail"])

    def test_admin_ldap_test_invalid_dn_returns_400(self):
        from core.integrations.ldap_auth import LdapConfigError
        from core.models import IntegrationConfig

        config = IntegrationConfig.objects.get_or_create(pk=1)[0]
        config.ldap_enabled = True
        config.ldap_host = "10.1.1.40"
        config.ldap_base_dn = "dc=grbf,dc=dom"
        config.ldap_use_bind = False
        config.save()
        self.client.force_authenticate(self.admin)
        with patch(
            "core.integration_views.test_ldap_connection",
            side_effect=LdapConfigError("BaseDN ou RootDN invalido."),
        ):
            response = self.client.post("/api/integracao/ldap/test/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("BaseDN", response.json()["detail"])

    def test_save_ldap_applies_samba4_defaults(self):
        from cryptography.fernet import Fernet
        from core.models import IntegrationConfig

        key = Fernet.generate_key().decode("ascii")
        self.client.force_authenticate(self.admin)
        with patch.dict("os.environ", {"REDGED_CONFIG_KEY": key}, clear=False):
            response = self.client.put(
                "/api/integracao/ldap/",
                {
                    "ldap_enabled": True,
                    "ldap_host": "10.1.1.40",
                    "ldap_base_dn": "dc=grbf,dc=dom",
                    "ldap_use_bind": False,
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        ldap = response.json()["ldap"]
        self.assertNotIn("login_attr", ldap)
        self.assertNotIn("user_filter", ldap)
        saved = IntegrationConfig.objects.get(pk=1)
        self.assertEqual(saved.ldap_login_attr, "sAMAccountName")
        self.assertIn("sAMAccountName=%s", saved.ldap_user_filter)

    def test_ldap_status_omits_connection_details(self):
        from core.models import IntegrationConfig

        config = IntegrationConfig.objects.get_or_create(pk=1)[0]
        config.ldap_enabled = True
        config.ldap_host = "10.1.1.40"
        config.ldap_base_dn = "dc=grbf,dc=dom"
        config.ldap_bind_dn = "uid=redged.auth,cn=users,dc=grbf,dc=dom"
        config.ldap_use_bind = False
        config.save()
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/integracao/status/")
        self.assertEqual(response.status_code, 200)
        ldap = response.json()["ldap"]
        self.assertTrue(ldap["enabled"])
        for key in ("host", "port", "base_dn", "bind_dn", "name", "user_filter", "login_attr"):
            self.assertNotIn(key, ldap)

    def test_ldap_partial_save_keeps_existing_host(self):
        from cryptography.fernet import Fernet
        from core.models import IntegrationConfig

        config = IntegrationConfig.objects.get_or_create(pk=1)[0]
        config.ldap_host = "10.1.1.40"
        config.ldap_base_dn = "dc=grbf,dc=dom"
        config.ldap_login_attr = "uid"
        config.save()
        key = Fernet.generate_key().decode("ascii")
        self.client.force_authenticate(self.admin)
        with patch.dict("os.environ", {"REDGED_CONFIG_KEY": key}, clear=False):
            response = self.client.put(
                "/api/integracao/ldap/",
                {"ldap_enabled": False, "ldap_host": "", "ldap_base_dn": ""},
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        saved = IntegrationConfig.objects.get(pk=1)
        self.assertFalse(saved.ldap_enabled)
        self.assertEqual(saved.ldap_host, "10.1.1.40")
        self.assertEqual(saved.ldap_base_dn, "dc=grbf,dc=dom")

    @patch(
        "core.integrations.ldap_auth.authenticate_ldap_user",
        return_value={
            "username": "jose.silva",
            "email": "jose.silva@example.com",
            "first_name": "Jose",
            "last_name": "Silva",
            "dn": "uid=jose.silva,cn=users,dc=grbf,dc=dom",
        },
    )
    @patch("core.integrations.ldap_auth.is_ldap_configured", return_value=True)
    def test_ldap_login_creates_local_user(self, _configured, _auth):
        response = self.client.post(
            "/api/auth/login/",
            {"username": "jose.silva", "password": "ldap-pass"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        user = get_user_model().objects.get(username="jose.silva")
        self.assertEqual(user.first_name, "Jose")
        self.assertFalse(user.has_usable_password())

    def test_local_login_still_works_as_fallback(self):
        response = self.client.post(
            "/api/auth/login/",
            {"username": "admin", "password": "test-password"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], "admin")


class LegacyConfigTests(TestCase):
    def test_parse_mysql_uri(self):
        from core.legacy_config import parse_mysql_uri

        config = parse_mysql_uri("mysql://ged-user:123456@10.1.5.29/GED_DB")
        self.assertIsNotNone(config)
        self.assertEqual(config.host, "10.1.5.29")
        self.assertEqual(config.database, "GED_DB")
        self.assertIn("ged-user", config.database_url)

    def test_parse_db1_oracle(self):
        from core.legacy_config import parse_db1_oracle

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            handle.write(
                'db1 = DAL("oracle://toufic/toufic@10.1.5.7:1521/oracle", migrate_enabled="false")'
            )
            path = Path(handle.name)
        try:
            config = parse_db1_oracle(path)
        finally:
            path.unlink(missing_ok=True)
        self.assertIsNotNone(config)
        self.assertEqual(config.host, "10.1.5.7")
        self.assertEqual(config.service, "oracle")


class Web2pyCryptTests(TestCase):
    def test_verify_pbkdf2_password(self):
        from core.web2py_crypt import simple_hash, verify_web2py_password

        digest_alg = "pbkdf2(1000,20,sha512)"
        hmac_key = "sha512:unit-test-hmac-key"
        salt = "a1b2c3d4e5f67890"
        password = "minha-senha"
        key = hmac_key.split(":", 1)[1]
        hashed = simple_hash(password, key, salt, digest_alg)
        stored = "%s$%s$%s" % (digest_alg, salt, hashed)
        self.assertTrue(verify_web2py_password(password, stored, hmac_key))
        self.assertFalse(verify_web2py_password("outra", stored, hmac_key))


class DriversConfigTests(TestCase):
    def test_parse_oracle_json_payload(self):
        from core.drivers_config import parse_decrypted_payload

        payload = """
        {
            "sgbd": "Oracle",
            "servidor": "172.20.1.197",
            "usuario": "ORACONSULTAGRD",
            "senha": "secret-oracle",
            "porta": "1521",
            "service name": "GLB3_PDB.paas.oracle.com"
        }
        """
        config = parse_decrypted_payload(payload)
        self.assertIsNotNone(config.oracle)
        self.assertEqual(config.oracle.host, "172.20.1.197")
        self.assertEqual(config.oracle.service, "GLB3_PDB.paas.oracle.com")
        self.assertIsNotNone(config.mariadb)
        self.assertEqual(config.mariadb.host, "10.1.1.29")

    def test_fernet_round_trip(self):
        from cryptography.fernet import Fernet

        from core.drivers_config import decrypt_erp_dat, parse_decrypted_payload

        key = Fernet.generate_key()
        plaintext = (
            '{"sgbd":"MariaDB","servidor":"10.1.1.29","usuario":"ged-user",'
            '"senha":"x","porta":"3306","database":"GED_DB"}'
        )
        token = Fernet(key).encrypt(plaintext.encode()).decode()
        parsed = parse_decrypted_payload(decrypt_erp_dat(token, key))
        self.assertEqual(parsed.mariadb.user, "ged-user")
        self.assertEqual(parsed.mariadb.host, "10.1.1.29")


class LegacyLoginApiTests(TestCase):
    @override_settings(REDGED_LEGACY_AUTH="1", WEB2PY_AUTH_KEY="")
    @patch("core.auth_backends.get_web2py_hmac_key", return_value="")
    @patch("core.auth_backends.mariadb_configured", return_value=True)
    @patch("core.auth_backends.legacy_auth_enabled", return_value=True)
    def test_login_returns_503_when_web2py_key_missing(
        self, _legacy, _mariadb, _key
    ):
        client = APIClient()
        response = client.post(
            "/api/auth/login/",
            {"username": "fabiano.freitas@gruporedentor.com.br", "password": "x"},
            format="json",
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn("WEB2PY_AUTH_KEY", response.json()["detail"])


class MockMariaDbConnection:
    """Minimal MariaDB stand-in for ged_db_import tests."""

    def __init__(self, tables):
        self.tables = tables
        self.closed = False

    def cursor(self):
        tables = self.tables

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=()):
                self.sql = sql
                self.params = params

            def _table_name(self):
                start = self.sql.index("`") + 1
                end = self.sql.index("`", start)
                return self.sql[start:end]

            def fetchone(self):
                table = self._table_name()
                total = len(tables.get(table, []))
                if "LIMIT" in self.sql.upper() and self.params:
                    total = min(total, int(self.params[0]))
                return {"c": total}

            def fetchall(self):
                table = self._table_name()
                rows = list(tables.get(table, []))
                if "LIMIT" in self.sql.upper() and self.params:
                    rows = rows[: int(self.params[0])]
                return rows

        return Cursor()

    def close(self):
        self.closed = True


class GedDbImportTests(TestCase):
    def _sample_source(self):
        return MockMariaDbConnection(
            {
                "status": [{"id": 1, "name": "Conferida", "highlight_color": "green"}],
                "caixa": [
                    {
                        "id": 10,
                        "caixa": "CX-A",
                        "localidade": "Deposito",
                        "prateleira": "P1",
                    }
                ],
                "lote": [
                    {
                        "id": 20,
                        "tipo_de_lote": "Guia_1",
                        "nome_do_lote": "Lote teste",
                        "caixa_id": 10,
                    }
                ],
                "guia": [
                    {
                        "id": 30,
                        "guia": "111",
                        "arquivo": "/legado/guia.pdf",
                        "data_guia": "2024-01-15",
                        "empresa": "Emp",
                        "linha": "L1",
                        "carro": "C1",
                        "placa": "ABC1D23",
                        "matricula_motorista": "M1",
                        "nome_motorista": "Joao",
                        "caixa_id": 10,
                        "lote_id": 20,
                        "status": 1,
                    }
                ],
                "lote_de_guia": [
                    {
                        "id": 40,
                        "guia": "222",
                        "arquivo": "",
                        "data_guia": "2024-02-01",
                        "empresa": "Emp",
                        "linha": "L2",
                        "carro": "C2",
                        "placa": "XYZ9Z99",
                        "matricula_motorista": "M2",
                        "nome_motorista": "Maria",
                        "caixa_id": 10,
                        "lote_id": 20,
                        "status": 1,
                    }
                ],
                "auth_group": [
                    {"id": 1, "role": "Administradores", "description": ""},
                    {"id": 2, "role": "Digitalizadores", "description": ""},
                ],
            }
        )

    def test_dry_run_does_not_persist_rows(self):
        from core.ged_db_import import import_ged_data

        source = self._sample_source()
        report = import_ged_data(dry_run=True, source_conn=source)

        self.assertEqual(report.tables[0].table, "lote_de_guia")
        self.assertEqual(report.total_imported(), 0)
        self.assertFalse(Caixa.objects.exists())
        self.assertFalse(source.closed)

    def test_import_preserves_ids_and_foreign_keys(self):
        from core.ged_db_import import import_ged_data

        source = self._sample_source()
        report = import_ged_data(
            dry_run=False, clear=True, import_groups=True, source_conn=source
        )

        self.assertEqual(report.total_imported(), 5)
        self.assertFalse(source.closed)
        self.assertEqual(Status.objects.get(id=1).name, "Conferida")
        lote = Lote.objects.get(id=20)
        self.assertEqual(lote.caixa_id, 10)
        guia = Guia.objects.get(id=30)
        self.assertEqual(guia.lote_id, 20)
        self.assertEqual(guia.status_id, 1)
        guia_lote = LoteDeGuia.objects.get(id=40)
        self.assertEqual(guia_lote.lote_id, 20)
        self.assertEqual(guia_lote.status_id, 1)
        self.assertEqual(
            set(Group.objects.values_list("name", flat=True)),
            {"Administradores", "Digitalizadores"},
        )

    def test_limit_restricts_rows_per_table(self):
        from core.ged_db_import import import_ged_data

        rows = [
            {"id": index, "name": "S%s" % index, "highlight_color": ""}
            for index in range(1, 6)
        ]
        source = MockMariaDbConnection({"status": rows, "caixa": [], "lote": [], "guia": [], "lote_de_guia": []})
        import_ged_data(dry_run=False, clear=True, limit=2, source_conn=source)

        self.assertEqual(Status.objects.count(), 2)


class OcrTesseractTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="ocr-user", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        self.client.force_authenticate(self.user)

    @patch("core.ocr_tesseract.resolve_tesseract_cmd", return_value=None)
    def test_ensure_tesseract_ready_when_executable_missing(self, _resolve):
        from core.ocr_tesseract import ensure_tesseract_ready

        with self.assertRaises(RuntimeError) as ctx:
            ensure_tesseract_ready()
        self.assertIn("REDGED_TESSERACT_CMD", str(ctx.exception))

    @patch("core.ocr_tesseract.list_tesseract_languages", return_value=["eng"])
    @patch("core.ocr_tesseract.configure_pytesseract")
    @patch("core.ocr_tesseract.resolve_tesseract_cmd")
    def test_ensure_tesseract_ready_when_language_missing(
        self, resolve, configure, list_langs
    ):
        from pathlib import Path

        from core.ocr_tesseract import ensure_tesseract_ready

        fake = Path("C:/fake/tesseract.exe")
        resolve.return_value = fake
        configure.return_value = fake
        with self.assertRaises(RuntimeError) as ctx:
            ensure_tesseract_ready()
        self.assertIn("por", str(ctx.exception))

    @patch("core.views.get_ocr_status")
    def test_ocr_status_endpoint(self, get_status):
        get_status.return_value = {
            "available": True,
            "tesseract_cmd": "C:\\Tesseract\\tesseract.exe",
            "languages": ["eng", "por"],
            "version": "tesseract 5.0",
            "hint": "",
        }
        response = self.client.get("/api/digitalizacao/ocr-status/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["available"])
        self.assertIn("refreshed_at", body)
        self.assertEqual(body["languages"], ["eng", "por"])

    @patch("core.ocr_tesseract.resolve_tesseract_cmd", return_value=None)
    def test_redged_check_ocr_exits_when_missing(self, _resolve):
        from io import StringIO

        from django.core.management import call_command

        stderr = StringIO()
        with self.assertRaises(SystemExit) as ctx:
            call_command("redged_check_ocr", stderr=stderr)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("FALHA", stderr.getvalue())

    @patch("core.management.commands.redged_check_ocr.get_ocr_status")
    @patch("core.management.commands.redged_check_ocr.resolve_tesseract_cmd")
    def test_redged_check_ocr_ok(self, resolve, get_status):
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        resolve.return_value = Path("C:/Tesseract/tesseract.exe")
        get_status.return_value = {
            "available": True,
            "tesseract_cmd": "C:/Tesseract/tesseract.exe",
            "languages": ["eng", "osd", "por"],
            "version": "tesseract 5.0",
            "hint": "",
        }
        out = StringIO()
        call_command("redged_check_ocr", stdout=out)
        self.assertIn("OK", out.getvalue())


class BarcodePyzbarTests(TestCase):
    def test_resolve_zbar_dll_dir_finds_vendor(self):
        from core.barcode_pyzbar import _VENDOR_ZBAR, resolve_zbar_dll_dir

        if not (_VENDOR_ZBAR / "libzbar-64.dll").is_file():
            self.skipTest("vendor zbar DLLs not present")
        self.assertEqual(resolve_zbar_dll_dir(), _VENDOR_ZBAR)

    @patch("core.barcode_pyzbar.load_barcode_decode")
    @patch("core.views.get_ocr_status")
    def test_ocr_status_includes_barcode_fields(self, get_ocr, load_decode):
        from django.contrib.auth.models import Group

        user = get_user_model().objects.create_user(
            username="barcode-api", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(user)
        client = APIClient()
        client.force_authenticate(user)
        get_ocr.return_value = {
            "available": True,
            "tesseract_cmd": "tesseract",
            "languages": ["eng", "por"],
            "version": "",
            "hint": "",
        }
        with patch("core.views.get_barcode_status") as get_barcode:
            get_barcode.return_value = {
                "barcode_available": True,
                "barcode_dll_dir": "C:/vendor/zbar",
                "barcode_hint": "",
            }
            response = client.get("/api/digitalizacao/ocr-status/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["barcode_available"])
        self.assertEqual(body["barcode_dll_dir"], "C:/vendor/zbar")

    @patch("core.barcode_pyzbar.configure_zbar_dll")
    def test_load_barcode_decode_import_error(self, configure):
        from pathlib import Path

        configure.return_value = Path("C:/zbar")
        with patch.dict("sys.modules", {"pyzbar.pyzbar": None}):
            from core.barcode_pyzbar import load_barcode_decode

            decode, error = load_barcode_decode()
        self.assertIsNone(decode)
        self.assertTrue(error)

    @patch("core.management.commands.redged_check_barcodes.load_barcode_decode")
    @patch("core.management.commands.redged_check_barcodes.get_barcode_status")
    def test_redged_check_barcodes_ok(self, get_status, load_decode):
        from io import StringIO

        from django.core.management import call_command

        get_status.return_value = {
            "barcode_available": True,
            "barcode_dll_dir": "C:/zbar",
            "barcode_hint": "",
        }

        def fake_decode(_image):
            return []

        load_decode.return_value = (fake_decode, "")
        out = StringIO()
        call_command("redged_check_barcodes", stdout=out)
        self.assertIn("OK", out.getvalue())


class GuideCodeDetectionTests(TestCase):
    def test_barcode_wins_over_ocr(self):
        from core.guide_code_detection import resolve_detected_guia

        self.assertEqual(
            resolve_detected_guia(["4700111111"], "Guia 4700222222"),
            "4700111111",
        )

    def test_ocr_fallback_globus_pattern(self):
        from core.guide_code_detection import (
            pick_guia_from_ocr_text,
            resolve_detected_guia,
        )

        text = "TRANSPORTE\nGUIA: 4700369670\nMotorista"
        self.assertEqual(pick_guia_from_ocr_text(text), "4700369670")
        self.assertEqual(resolve_detected_guia([], text), "4700369670")

    def test_pick_best_barcode_candidate(self):
        from core.guide_code_detection import pick_guia_from_barcodes

        self.assertEqual(
            pick_guia_from_barcodes(["123", "4700369670", "9999999999"]),
            "4700369670",
        )

    def test_barcodes_sufficient_for_guia(self):
        from core.guide_code_detection import barcodes_sufficient_for_guia

        self.assertFalse(barcodes_sufficient_for_guia([]))
        self.assertFalse(barcodes_sufficient_for_guia(["12"]))
        self.assertFalse(barcodes_sufficient_for_guia(["60000001GR"]))
        self.assertTrue(barcodes_sufficient_for_guia(["4700369670"]))


class DigitalizationFastPathTests(TestCase):
    def test_barcode_regions_prioritize_legacy_crops(self):
        from PIL import Image
        from core.digitalization import _barcode_scan_regions

        # Pagina cheia ~A4 @ 200 DPI
        page = Image.new("RGB", (1700, 2200), color="white")
        regions = _barcode_scan_regions(page)
        self.assertGreaterEqual(len(regions), 3)
        # Primeiro crop: faixa esquerda do legado (10,140,500,310)
        self.assertEqual(regions[0].size, (490, 170))
        # Segundo: faixa direita do legado multi (1070,140,1680,310)
        self.assertEqual(regions[1].size, (610, 170))

    @patch("core.digitalization.ensure_tesseract_ready")
    @patch("core.digitalization.load_barcode_decode")
    @patch("core.digitalization.open_pdf_document")
    def test_skips_ocr_when_barcode_yields_guia(
        self, open_pdf, load_decode, ensure_ready
    ):
        from PIL import Image
        from core.digitalization import extract_document_data
        from types import SimpleNamespace

        load_decode.return_value = (
            lambda img: [SimpleNamespace(data=b"4700555666")],
            None,
        )
        pil_page = Image.new("RGB", (200, 300), color="white")
        page = SimpleNamespace()
        page.get_size = lambda: (612.0, 792.0)
        page.render = lambda **_: SimpleNamespace(to_pil=lambda: pil_page.copy())

        class FakePdf:
            def __len__(self):
                return 1

            def __iter__(self):
                return iter([page])

            def close(self):
                return None

        open_pdf.return_value = (FakePdf(), False)

        with patch("core.digitalization.os.path.isfile", return_value=True):
            text, guia, _warning = extract_document_data("guia-teste.pdf")

        self.assertEqual(guia, "4700555666")
        self.assertEqual(text, "")
        ensure_ready.assert_not_called()


class GuideRegistrationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="reg-guia", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        self.client.force_authenticate(self.user)
        self.lote = Lote.objects.create(tipo_de_lote=Lote.Tipo.GUIA_1)

    def upload_pdf(self):
        return SimpleUploadedFile(
            "guia.pdf", b"%PDF-1.4\narquivo de teste", content_type="application/pdf"
        )

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_register_uses_one_status_when_name_is_duplicated(self, fetch_oracle):
        Status.objects.create(name="Registrada", highlight_color="#10b981")
        Status.objects.create(name="Registrada", highlight_color="#059669")
        fetch_oracle.return_value = (
            {
                "guia": "4700369670",
                "data_guia": "2025-01-15",
                "empresa": "1",
                "linha": "100",
                "carro": "200",
                "placa": "ABC1D23",
                "matricula_motorista": "999",
                "nome_motorista": "Motorista Teste",
            },
            True,
            "found",
        )
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf", codigo_detectado="4700369670"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "4700369670", "manual": False},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        document.refresh_from_db()
        self.assertEqual(document.guia_vinculada.status.name, "Registrada")

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_register_marks_registrada_when_oracle_complete(self, fetch_oracle):
        fetch_oracle.return_value = (
            {
                "guia": "4700369670",
                "data_guia": "2025-01-15",
                "empresa": "1",
                "linha": "100",
                "carro": "200",
                "placa": "ABC1D23",
                "matricula_motorista": "999",
                "nome_motorista": "Motorista Teste",
            },
            True,
            "found",
        )
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf", codigo_detectado="4700369670"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "4700369670", "manual": False},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.status.name, "Registrada")
        document.refresh_from_db()
        self.assertEqual(document.guia_vinculada_id, guide.id)

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_register_keeps_review_when_oracle_missing_fields(self, fetch_oracle):
        fetch_oracle.return_value = ({}, False, "not_found")
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf", codigo_detectado="111"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "111"},
            format="json",
        )

        self.assertEqual(response.status_code, 202)
        self.assertFalse(response.json()["ok"])
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.status.name, "Aguardando conferencia")
        self.assertIn("data_guia", response.json()["missing_fields"])

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_preview_registration_endpoint(self, fetch_oracle):
        fetch_oracle.return_value = ({}, False, "disabled")
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf", codigo_detectado="222"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.get(
            "/api/documentos/%s/pre-visualizar-registro/?guia=222" % document.id
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["guia"], "222")
        self.assertIn("missing_fields", body)
        self.assertEqual(
            body["arquivo_url"], "/api/documentos/%s/arquivo/" % document.id
        )

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_preview_serializes_data_guia_as_iso_string(self, fetch_oracle):
        fetch_oracle.return_value = (
            {
                "guia": "4700369670",
                "data_guia": "2025-03-14",
                "empresa": "1",
                "linha": "100",
                "carro": "200",
                "placa": "ABC1D23",
                "matricula_motorista": "999",
                "nome_motorista": "Motorista Teste",
            },
            True,
            "found",
        )
        document = ScanDocument.objects.create(
            lote=self.lote, nome_original="guia.pdf", codigo_detectado="4700369670"
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.get(
            "/api/documentos/%s/pre-visualizar-registro/?guia=4700369670" % document.id
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["payload"]["data_guia"], "2025-03-14")
        self.assertEqual(response.json()["payload"]["empresa"], "1")

    def test_corrigir_leitura_updates_codigo_and_clears_error(self):
        document = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="guia.pdf",
            codigo_detectado="errado",
            erro_processamento="OCR falhou",
            status_processamento=ScanDocument.ProcessingStatus.FAILED,
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        response = self.client.patch(
            "/api/documentos/%s/corrigir-leitura/" % document.id,
            {"guia": "4700999888"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        document.refresh_from_db()
        self.assertEqual(document.codigo_detectado, "4700999888")
        self.assertEqual(document.erro_processamento, "")
        self.assertEqual(
            document.status_processamento, ScanDocument.ProcessingStatus.REVIEW
        )

    @patch("core.guide_registration.fetch_oracle_guide")
    def test_register_after_reading_correction(self, fetch_oracle):
        fetch_oracle.return_value = (
            {
                "guia": "4700999888",
                "data_guia": "2025-02-01",
                "empresa": "1",
                "linha": "100",
                "carro": "200",
                "placa": "XYZ9Z99",
                "matricula_motorista": "888",
                "nome_motorista": "Corrigido",
            },
            True,
            "found",
        )
        document = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="guia.pdf",
            status_processamento=ScanDocument.ProcessingStatus.FAILED,
            erro_processamento="Sem codigo de barras",
        )
        document.arquivo.save("guia.pdf", self.upload_pdf(), save=True)

        self.client.patch(
            "/api/documentos/%s/corrigir-leitura/" % document.id,
            {"guia": "4700999888"},
            format="json",
        )
        response = self.client.post(
            "/api/documentos/%s/registrar-guia/" % document.id,
            {"guia": "4700999888", "manual": True},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        guide = LoteDeGuia.objects.get()
        self.assertEqual(guide.status.name, "Registrada")


class AgentInstallerTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="admin_inst", password="test-password"
        )
        Group.objects.create(name="Administradores").user_set.add(self.user)
        self.client.force_authenticate(self.user)

    def test_windows_installer_zip_contains_valid_cmd(self):
        # Sem o Setup.exe no servidor, cai no pacote legado (.cmd + Python).
        with patch("core.station_views._windows_setup_exe", return_value=None):
            response = self.client.get(
                "/api/estacao/agente/instalador/?platform=windows",
                HTTP_ORIGIN="http://localhost:5173",
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("zip", response["Content-Type"])
        zip_bytes = b"".join(response.streaming_content)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            cmd = zf.read("redged-agent/Instalar-RedGED-Agente.cmd").decode("utf-8")
        self.assertIn('cd /d "%~dp0"', cmd)
        self.assertIn("http://localhost:5173", cmd)

    def test_windows_installer_zip_ships_setup_exe_with_origins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agent"
            (root / "installer").mkdir(parents=True)
            fake_exe = b"MZ-fake-setup-" + os.urandom(64)
            (root / "installer" / "RedGED-Agent-Setup.exe").write_bytes(fake_exe)
            with patch("core.station_views._agent_root", return_value=root):
                response = self.client.get(
                    "/api/estacao/agente/instalador/?platform=windows",
                    HTTP_ORIGIN="http://srv.exemplo:8080",
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("zip", response["Content-Type"])
                zip_bytes = b"".join(response.streaming_content)
                response.close()
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = set(zf.namelist())
            self.assertIn("redged-agent/RedGED-Agent-Setup.exe", names)
            self.assertIn("redged-agent/origins.txt", names)
            self.assertNotIn("redged-agent/Instalar-RedGED-Agente.cmd", names)
            self.assertEqual(zf.read("redged-agent/RedGED-Agent-Setup.exe"), fake_exe)
            origins = zf.read("redged-agent/origins.txt").decode("utf-8").split()
        self.assertIn("http://srv.exemplo:8080", origins)

    def _setup_zip_origins(self, query="", **extra):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agent"
            (root / "installer").mkdir(parents=True)
            (root / "installer" / "RedGED-Agent-Setup.exe").write_bytes(b"MZ" + os.urandom(32))
            with patch("core.station_views._agent_root", return_value=root):
                response = self.client.get(
                    "/api/estacao/agente/instalador/?platform=windows" + query, **extra
                )
                if response.status_code != 200:
                    return response.status_code, []
                data = b"".join(response.streaming_content)
                response.close()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return 200, zf.read("redged-agent/origins.txt").decode("utf-8").split()

    def test_installer_origin_param_keeps_port(self):
        status_code, origins = self._setup_zip_origins("&origin=http://192.168.0.100:8080")
        self.assertEqual(status_code, 200)
        self.assertIn("http://192.168.0.100:8080", origins)

    def test_installer_origin_from_forwarded_host_keeps_port(self):
        status_code, origins = self._setup_zip_origins(
            "",
            HTTP_HOST="127.0.0.1:8000",
            HTTP_X_FORWARDED_HOST="192.168.0.100:8080",
            HTTP_X_FORWARDED_PROTO="http",
        )
        self.assertEqual(status_code, 200)
        self.assertIn("http://192.168.0.100:8080", origins)

    def test_installer_rejects_invalid_origin_param(self):
        for bad in ("javascript:alert(1)", "http://host/caminho", "ftp://host", "http://u:p@host"):
            status_code, _ = self._setup_zip_origins("&origin=" + bad)
            self.assertEqual(status_code, 400, bad)

    def _linux_script_download(self, query="", **extra):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agent"
            (root / "installer").mkdir(parents=True)
            payload = bytes(range(256)) * 40 + b"\n__PAYLOAD_BELOW__\n"
            script = (
                b'#!/usr/bin/env bash\nORIGINS="@@REDGED_ORIGINS@@"\nPLACEHOLDER="@@REDGED_""ORIGINS@@"\n'
                + payload
            )
            (root / "installer" / "Instalar-RedGED-Agente.sh").write_bytes(script)
            with patch("core.station_views._agent_root", return_value=root):
                response = self.client.get(
                    "/api/estacao/agente/instalador/?platform=linux" + query, **extra
                )
                if response.status_code != 200:
                    return response.status_code, b"", script, response
                body = b"".join(response.streaming_content)
                response.close()
        return 200, body, script, response

    def test_linux_single_script_gets_origin_and_keeps_payload(self):
        status_code, body, original, response = self._linux_script_download(
            "&origin=http://192.168.0.100:8080"
        )
        self.assertEqual(status_code, 200)
        self.assertIn("Instalar-RedGED-Agente.sh", response["Content-Disposition"])
        self.assertIn(b'ORIGINS="http://192.168.0.100:8080,', body)
        # so a primeira ocorrencia e trocada; o texto montado em partes fica intacto
        self.assertIn(b'PLACEHOLDER="@@REDGED_""ORIGINS@@"', body)
        self.assertEqual(int(response["Content-Length"]), len(body))
        self.assertTrue(body.endswith(original[original.index(b"\n" + bytes(range(256))):]))

    def test_linux_single_script_rejects_unsafe_origin(self):
        for bad in ('http://h";rm -rf ~;"', "http://h$(id)", "http://h`id`"):
            status_code, _body, _orig, _resp = self._linux_script_download(
                "", HTTP_ORIGIN=bad
            )
            self.assertEqual(status_code, 400, bad)

    def test_agent_info_reports_linux_script_availability(self):
        with patch("core.station_views._linux_setup_script", return_value=Path("x.sh")):
            on = self.client.get("/api/estacao/agente/").json()
        with patch("core.station_views._linux_setup_script", return_value=None):
            off = self.client.get("/api/estacao/agente/").json()
        self.assertTrue(on["install_linux_script"])
        self.assertFalse(off["install_linux_script"])

    def test_agent_info_reports_windows_setup_availability(self):
        with patch("core.station_views._windows_setup_exe", return_value=Path("x.exe")):
            on = self.client.get("/api/estacao/agente/").json()
        with patch("core.station_views._windows_setup_exe", return_value=None):
            off = self.client.get("/api/estacao/agente/").json()
        self.assertTrue(on["install_windows_setup"])
        self.assertFalse(off["install_windows_setup"])

    def test_agent_info_warns_when_setup_missing_and_agent_enabled(self):
        with patch.dict(os.environ, {"REDGED_AGENT_ENABLED": "1"}, clear=False):
            with patch("core.station_views._windows_setup_exe", return_value=None):
                payload = self.client.get("/api/estacao/agente/").json()
        self.assertTrue(payload["enabled"])
        self.assertFalse(payload["install_windows_setup"])
        self.assertTrue(any("RedGED-Agent-Setup" in w for w in payload.get("warnings", [])))

    def test_linux_installer_zip_contains_agent_and_wrapper(self):
        # Sem o script autoextraivel no servidor, cai no zip legado.
        with patch("core.station_views._linux_setup_script", return_value=None):
            response = self.client.get(
                "/api/estacao/agente/instalador/?platform=linux",
                HTTP_ORIGIN="http://localhost:5173",
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("zip", response["Content-Type"])
        zip_bytes = b"".join(response.streaming_content)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = set(zf.namelist())
            self.assertIn("redged-agent/redged_scan_agent.py", names)
            install_sh = zf.read("redged-agent/install-linux.sh").decode("utf-8")
            wrapper = zf.read("redged-agent/Instalar-RedGED-Agente.sh").decode("utf-8")
        self.assertIn('ORIGINS="http://localhost:5173', install_sh)
        self.assertIn("#!/usr/bin/env bash", wrapper)
        self.assertIn("./install-linux.sh --origins", wrapper)
        self.assertIn("http://localhost:5173", wrapper)
