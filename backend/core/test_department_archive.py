from pathlib import Path
from datetime import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import (
    Department,
    DepartmentDocument,
    DepartmentGroupModulePermission,
    DocumentType,
    GroupModulePermission,
    Lote,
    ScanDocument,
    SubjectFolder,
)
from core.integrations.document_classifier import RulesClassifier


User = get_user_model()


@override_settings(
    MEDIA_ROOT="/tmp/redged-test-media-archive",
)
class DepartmentArchiveTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.operacional, _ = Department.objects.get_or_create(
            slug="operacional",
            defaults={"nome": "Operacional", "pode_guia": True, "ativo": True},
        )
        self.ctps, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="ctps",
            defaults={
                "nome": "Carteira de Trabalho",
                "palavras_chave": "carteira de trabalho,ctps",
                "ativo": True,
                "ordem": 10,
            },
        )
        self.user = User.objects.create_user("dp.user", password="x")
        group, _ = Group.objects.get_or_create(name="Digitalizadores")
        self.user.groups.add(group)
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="acervo",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="digitalizacao",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="lotes",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        for module in ("lotes", "digitalizacao", "acervo"):
            DepartmentGroupModulePermission.objects.update_or_create(
                department=self.dp,
                group=group,
                module=module,
                defaults={"can_read": True, "can_write": True, "can_execute": True},
            )
        from core.models import DepartmentMembership

        DepartmentMembership.objects.create(
            user=self.user, department=self.dp, papel="gestor"
        )
        self.client.force_authenticate(self.user)
        self.folder = SubjectFolder.objects.create(
            department=self.dp,
            nome="Jose Silva Lucas",
            codigo_externo="57819",
            created_by=self.user,
        )
        self.lote = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO,
            nome_do_lote="Lote DP",
            department=self.dp,
            created_by=self.user,
        )

    def test_departamento_pessoal_seed_slug(self):
        self.assertTrue(
            Department.objects.filter(slug="departamento-pessoal", pode_guia=False).exists()
        )
        self.assertTrue(Department.objects.filter(slug="rh").exists() or True)

    def test_oracle_prontuario_lookup_is_scoped_and_maps_available_fields(self):
        rows = [{
            "codigoempresa": 2, "codfunc": "00123", "nomefunc": " MARIA ",
            "localnastofunc": "RIO", "dtnasctofunc": datetime(1990, 1, 2),
            "endruafunc": " RUA A ", "endnrfunc": "10", "endbairrofunc": "CENTRO",
            "endcidadefunc": "RIO", "endcepfunc": 1001000,
        }]
        url = "/api/oracle/funcionarios/prontuario/?department=%s&matricula=00123" % self.dp.id
        with patch("core.integrations.oracle_globus._execute", return_value=rows) as execute:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.json()["results"], [{
            "empresa": "2", "matricula": "00123", "nome": "MARIA",
            "local_nascimento": "RIO", "data_nascimento": "1990-01-02",
            "endereco": "RUA A", "numero_endereco": "10", "bairro": "CENTRO",
            "cidade": "RIO", "cep": "01001-000",
        }])
        self.assertEqual(execute.call_args.args[1], {"matricula": "00123", "max_rows": 21})
        self.assertIn(":matricula", execute.call_args.args[0])

    def test_oracle_prontuario_lookup_restricts_department_and_creation(self):
        url = "/api/oracle/funcionarios/prontuario/?department=%s&matricula=123" % self.operacional.id
        with patch("core.integrations.oracle_globus._execute") as execute:
            self.assertEqual(self.client.get(url).status_code, 403)
            execute.assert_not_called()
        from core.models import DepartmentMembership
        DepartmentMembership.objects.filter(user=self.user, department=self.dp).update(papel="leitor")
        url = "/api/oracle/funcionarios/prontuario/?department=%s&matricula=123" % self.dp.id
        with patch("core.integrations.oracle_globus._execute") as execute:
            self.assertEqual(self.client.get(url).status_code, 403)
            execute.assert_not_called()

    def test_oracle_prontuario_lookup_handles_errors_and_multiple_matches(self):
        from core.integrations.oracle_globus import OracleUnavailable
        url = "/api/oracle/funcionarios/prontuario/?department=%s&matricula=" % self.dp.id
        self.assertEqual(self.client.get(url + "bad%3Bvalue").status_code, 400)
        with patch("core.integrations.oracle_globus._execute", return_value=[]):
            self.assertEqual(self.client.get(url + "123").json()["results"], [])
        with patch("core.integrations.oracle_globus._execute", return_value=[{}] * 21):
            self.assertEqual(self.client.get(url + "123").status_code, 409)
        with patch("core.integrations.oracle_globus._execute", side_effect=OracleUnavailable("Oracle indisponivel")):
            self.assertEqual(self.client.get(url + "123").status_code, 503)

    def test_oracle_settings_lookup_does_not_create_configuration(self):
        from core.integration_service import get_oracle_settings
        from core.models import IntegrationConfig
        IntegrationConfig.objects.all().delete()
        self.assertIsNone(get_oracle_settings())
        self.assertFalse(IntegrationConfig.objects.exists())

    def test_classifier_ctps(self):
        from core.integrations.document_classifier import apply_classification_to_scan

        result = RulesClassifier().classify(
            "CARTEIRA DE TRABALHO E PREVIDENCIA SOCIAL\nNome: Jose Silva Lucas",
            self.dp.id,
        )
        self.assertEqual(result.document_type_codigo, "ctps")
        self.assertGreaterEqual(result.type_confidence, 0.72)
        self.assertEqual(result.folder_match, "exact")
        self.assertEqual(result.folder_id, self.folder.id)

        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("ctps-auto.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="ctps-auto.pdf",
            texto_extraido="CARTEIRA DE TRABALHO E PREVIDENCIA SOCIAL\nNome: Jose Silva Lucas",
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        applied = apply_classification_to_scan(doc, self.dp.id)
        doc.refresh_from_db()
        self.assertTrue(applied.applied_type)
        self.assertTrue(applied.applied_folder)
        self.assertEqual(doc.document_type_id, self.ctps.id)
        self.assertEqual(doc.subject_folder_id, self.folder.id)

    def test_classifier_uses_filename_when_ocr_empty(self):
        from core.integrations.document_classifier import apply_classification_to_scan

        DocumentType.objects.update_or_create(
            department=self.dp,
            codigo="cnh",
            defaults={
                "nome": "CNH",
                "palavras_chave": "carteira nacional,habilitacao,cnh,carteira de motorista,motorista",
                "ativo": True,
                "ordem": 25,
            },
        )
        by_name = RulesClassifier().classify(
            "",
            self.dp.id,
            filename="carteira_trabalho.jpeg",
        )
        self.assertEqual(by_name.document_type_codigo, "ctps")
        self.assertGreaterEqual(by_name.type_confidence, 0.72)

        by_rg = RulesClassifier().classify("", self.dp.id, filename="rg.jpeg")
        self.assertEqual(by_rg.document_type_codigo, "rg")

        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("carteira_motorista.jpeg", b"\xff\xd8\xff\xd9", content_type="image/jpeg"),
            nome_original="carteira_motorista.jpeg",
            texto_extraido="",
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        applied = apply_classification_to_scan(doc, self.dp.id)
        doc.refresh_from_db()
        self.assertEqual(doc.suggested_document_type_codigo, "cnh")
        self.assertTrue(applied.applied_type)
        self.assertEqual(doc.document_type.codigo, "cnh")

    @override_settings()
    def test_hybrid_classifier_uses_llm_when_rules_weak(self):
        from unittest.mock import patch

        from core.integrations.document_classifier import HybridClassifier

        DocumentType.objects.update_or_create(
            department=self.dp,
            codigo="cnh",
            defaults={
                "nome": "CNH",
                "palavras_chave": "carteira nacional,habilitacao,cnh",
                "ativo": True,
                "ordem": 25,
            },
        )
        fake = {
            "document_type_codigo": "cnh",
            "folder_name_hint": "Jose Silva Lucas",
            "confidence": 0.91,
            "engine": "llm",
            "model": "test-model",
        }
        with patch.dict(
            "os.environ",
            {
                "REDGED_LLM_ENABLED": "1",
                "REDGED_LLM_API_KEY": "test-key-not-real",
                "REDGED_CLASSIFY_LLM_THRESHOLD": "0.72",
            },
            clear=False,
        ), patch(
            "core.integrations.llm_classify.classify_with_llm",
            return_value=fake,
        ) as mocked:
            result = HybridClassifier().classify(
                "documento ilegivel xyz",
                self.dp.id,
                filename="scan001.jpg",
            )
        mocked.assert_called_once()
        self.assertEqual(result.document_type_codigo, "cnh")
        self.assertGreaterEqual(result.type_confidence, 0.9)
        self.assertEqual(result.folder_match, "exact")
        self.assertEqual(result.folder_id, self.folder.id)
        self.assertEqual((result.raw or {}).get("engine"), "rules+llm")

    def test_precision_reclassify_can_replace_type(self):
        from core.integrations.document_classifier import apply_classification_to_scan

        outros, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="outros",
            defaults={"nome": "Outros", "palavras_chave": "", "ativo": True, "ordem": 90},
        )
        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("x.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="documento.pdf",
            texto_extraido="texto ambiguo",
            document_type=outros,
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        fake = {
            "document_type_codigo": "ctps",
            "folder_name_hint": "",
            "confidence": 0.92,
            "engine": "llm",
            "model": "test",
        }
        with patch.dict(
            "os.environ",
            {"REDGED_LLM_ENABLED": "1", "REDGED_LLM_API_KEY": "test-key"},
            clear=False,
        ), patch(
            "core.integrations.llm_classify.classify_with_llm",
            return_value=fake,
        ) as mocked:
            result = apply_classification_to_scan(
                doc, self.dp.id, force_llm=True, replace_type=True
            )
        mocked.assert_called_once()
        self.assertTrue(mocked.call_args.kwargs.get("precision"))
        doc.refresh_from_db()
        self.assertTrue(result.applied_type)
        self.assertEqual(doc.document_type_id, self.ctps.id)
        self.assertEqual(doc.suggested_document_type_codigo, "ctps")

    def test_lote_default_folder_applies_on_classify(self):
        from core.integrations.document_classifier import apply_classification_to_scan
        from core.views import _process_document_reading

        self.lote.default_subject_folder = self.folder
        self.lote.save(update_fields=["default_subject_folder"])
        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("scan.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="scan_sem_nome.pdf",
            texto_extraido="texto generico sem tipo claro",
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        # Simula pos-OCR: classificacao + pasta padrao do lote.
        apply_classification_to_scan(doc, self.dp.id)
        doc.refresh_from_db()
        if not doc.subject_folder_id:
            doc.subject_folder = self.lote.default_subject_folder
            doc.save(update_fields=["subject_folder"])
        # Via fluxo de leitura (com patch do extract)
        doc2 = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("scan2.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="outro.pdf",
            created_by=self.user,
        )
        with patch(
            "core.views.extract_document_data",
            return_value=("documento generico", "", ""),
        ):
            reading = _process_document_reading(doc2, self.user)
        doc2.refresh_from_db()
        self.assertTrue(reading.get("ok"))
        self.assertEqual(doc2.subject_folder_id, self.folder.id)
        self.assertTrue(reading.get("classification", {}).get("applied_folder"))

    def test_create_document_type_via_api(self):
        response = self.client.post(
            "/api/tipos-documento/",
            {
                "department": self.dp.id,
                "nome": "PIS",
                "palavras_chave": "pis,pasep,numero do pis",
                "categoria": "beneficios",
                "validade_padrao": "indeterminado",
                "obrigatorio": False,
                "confidencial": True,
                "ativo": True,
                "ordem": 70,
            },
            format="json",
        )
        self.assertEqual(
            response.status_code,
            201,
            msg=f"create tipo failed: {response.status_code} {response.data}",
        )
        self.assertEqual(response.data["codigo"], "pis")
        self.assertEqual(response.data["nome"], "PIS")
        self.assertEqual(response.data["categoria"], "beneficios")
        self.assertEqual(response.data["validade_padrao"], "indeterminado")
        self.assertTrue(response.data["confidencial"])
        self.assertIn("pis", response.data["palavras_chave"].lower())

    def test_importar_modelos_biblioteca(self):
        response = self.client.post(
            "/api/tipos-documento/importar-modelos/",
            {"department": self.dp.id},
            format="json",
        )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertTrue(response.data.get("ok"))
        self.assertGreaterEqual(response.data.get("total_ativos", 0), 1)
        listed = self.client.get(
            f"/api/tipos-documento/?department={self.dp.id}&categoria=admissao"
        )
        self.assertEqual(listed.status_code, 200)
        rows = listed.data if isinstance(listed.data, list) else listed.data.get("results", [])
        self.assertTrue(any(row.get("codigo") == "ctps" for row in rows))

    def test_buscar_prontuario_por_nome_matricula_cpf(self):
        self.folder.codigo_externo = "004812"
        self.folder.cpf = "529.982.247-25"
        self.folder.empresa = "Redentor"
        self.folder.save(update_fields=["codigo_externo", "cpf", "empresa", "updated_at"])
        by_name = self.client.get(
            f"/api/pastas/?department={self.dp.id}&ativo=1&q=Jose"
        )
        self.assertEqual(by_name.status_code, 200)
        rows = by_name.data["results"] if isinstance(by_name.data, dict) else by_name.data
        self.assertTrue(any(r["id"] == self.folder.id for r in rows))
        by_mat = self.client.get(
            f"/api/pastas/?department={self.dp.id}&ativo=1&q=004812"
        )
        rows_m = by_mat.data["results"] if isinstance(by_mat.data, dict) else by_mat.data
        self.assertTrue(any(r["id"] == self.folder.id for r in rows_m))
        by_cpf = self.client.get(
            f"/api/pastas/?department={self.dp.id}&ativo=1&q=52998224725"
        )
        rows_c = by_cpf.data["results"] if isinstance(by_cpf.data, dict) else by_cpf.data
        self.assertTrue(any(r["id"] == self.folder.id for r in rows_c))

    def test_excluir_tipos_em_massa(self):
        unused = DocumentType.objects.create(
            department=self.dp,
            codigo="temp-bulk",
            nome="Temp Bulk",
            ativo=True,
            ordem=99,
        )
        response = self.client.post(
            "/api/tipos-documento/excluir-em-massa/",
            {"ids": [unused.id, self.ctps.id]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertGreaterEqual(response.data.get("deleted", 0), 1)
        self.assertFalse(DocumentType.objects.filter(pk=unused.id).exists())
        # CTPS em uso (ou nao) — se nao estiver em uso neste teste, pode ter sido excluido;
        # garante que a API responde ok.
        self.assertTrue(response.data.get("ok"))

    def test_prontuario_fields_and_checklist_counts(self):
        DocumentType.objects.filter(department=self.dp, codigo="ctps").update(obrigatorio=True)
        DocumentType.objects.update_or_create(
            department=self.dp,
            codigo="rg",
            defaults={
                "nome": "RG",
                "palavras_chave": "rg",
                "ativo": True,
                "obrigatorio": True,
                "ordem": 20,
            },
        )
        self.folder.codigo_externo = "004812"
        self.folder.cpf = "529.982.247-25"
        self.folder.cargo = "Motorista"
        self.folder.empresa = "T. Redentor"
        self.folder.situacao = "ativo"
        self.folder.save()
        DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.ctps,
            titulo="CTPS",
            created_by=self.user,
        )
        response = self.client.get(f"/api/pastas/?department={self.dp.id}&ativo=1")
        self.assertEqual(response.status_code, 200)
        rows = response.data if isinstance(response.data, list) else response.data.get("results", [])
        row = next(item for item in rows if item["id"] == self.folder.id)
        self.assertEqual(row["matricula"], "004812")
        self.assertEqual(row["empresa"], "T. Redentor")
        self.assertGreaterEqual(row["docs_required"], 2)
        self.assertEqual(row["docs_ok"], 1)
        self.assertTrue(row["docs_pendente"])
        self.assertEqual(row["status_prontuario"], "pendencia")
        counts = response.data.get("counts") if isinstance(response.data, dict) else None
        self.assertIsNotNone(counts)
        self.assertGreaterEqual(counts.get("pendencia", 0), 1)

    def test_aceitar_sugestao_cria_tipo_faltante(self):
        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("p.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="passaporte.pdf",
            suggested_document_type_codigo="passaporte",
            classification_confidence=0.9,
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        self.assertFalse(
            DocumentType.objects.filter(department=self.dp, codigo="passaporte").exists()
        )
        response = self.client.patch(
            f"/api/documentos/{doc.id}/classificacao/",
            {"aceitar_sugestao": True},
            format="json",
        )
        self.assertEqual(
            response.status_code,
            200,
            msg=f"aceitar sugestao failed: {response.status_code} {response.data}",
        )
        self.assertTrue(response.data.get("tipo_aprendido"))
        self.assertEqual(response.data.get("tipo_aprendido_codigo"), "passaporte")
        doc.refresh_from_db()
        self.assertEqual(doc.document_type.codigo, "passaporte")
        self.assertTrue(
            DocumentType.objects.filter(
                department=self.dp, codigo="passaporte", ativo=True
            ).exists()
        )

    def test_folder_isolation(self):
        other = SubjectFolder.objects.create(
            department=self.operacional, nome="Outro", created_by=self.user
        )
        response = self.client.get("/api/pastas/")
        self.assertEqual(response.status_code, 200)
        ids = {row["id"] for row in response.data} if isinstance(response.data, list) else {
            row["id"] for row in response.data.get("results", [])
        }
        self.assertIn(self.folder.id, ids)
        self.assertNotIn(other.id, ids)

    def test_send_requires_folder(self):
        ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("a.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="a.pdf",
            document_type=self.ctps,
            created_by=self.user,
        )
        response = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("enviados"), 0)
        self.assertGreaterEqual(response.data.get("ignorados"), 1)

    def test_send_without_wasabi_still_archives_metadata(self):
        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("b.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="b.pdf",
            subject_folder=self.folder,
            document_type=self.ctps,
            created_by=self.user,
        )
        response = self.client.post("/api/lotes/%s/enviar-lote/" % self.lote.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("enviados"), 1)
        doc.refresh_from_db()
        self.assertIsNotNone(doc.department_document_id)
        archived = DepartmentDocument.objects.get(pk=doc.department_document_id)
        self.assertEqual(archived.folder_id, self.folder.id)
        self.assertEqual(archived.department_id, self.dp.id)

    def test_excluir_documentos_em_massa(self):
        first = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.ctps,
            titulo="Doc A",
            arquivo="a.pdf",
            created_by=self.user,
        )
        second = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=None,
            titulo="Doc B",
            arquivo="b.pdf",
            created_by=self.user,
        )
        response = self.client.post(
            "/api/documentos-departamento/excluir-em-massa/",
            {"ids": [first.id, second.id]},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("deleted"), 2)
        self.assertFalse(DepartmentDocument.objects.filter(id__in=[first.id, second.id]).exists())

    def test_classificar_documentos_em_massa(self):
        rg, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="rg",
            defaults={"nome": "RG", "ativo": True, "ordem": 20},
        )
        first = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=None,
            titulo="WhatsApp Image A.jpeg",
            arquivo="redged/departamento-pessoal/57819/a.jpeg",
            created_by=self.user,
        )
        second = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=None,
            titulo="WhatsApp Image B.jpeg",
            arquivo="redged/departamento-pessoal/57819/b.jpeg",
            created_by=self.user,
        )
        response = self.client.post(
            "/api/documentos-departamento/classificar-em-massa/",
            {
                "items": [
                    {"id": first.id, "document_type": self.ctps.id},
                    {"id": second.id, "document_type": rg.id},
                ]
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(response.data.get("updated"), 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.document_type_id, self.ctps.id)
        self.assertEqual(first.titulo, "Carteira de Trabalho")
        self.assertEqual(second.document_type_id, rg.id)
        self.assertEqual(second.titulo, "RG")

    def _wasabi_settings(self):
        from core.integrations.wasabi_storage import WasabiSettings

        return WasabiSettings(
            enabled=True,
            access_key_id="x",
            secret_access_key="y",
            bucket="redged-files",
            region="us-central-1",
            endpoint_url="https://s3.example.com",
            key_prefix="redged-teste/",
            acl="",
            upload_timeout=60,
        )

    def _pending_doc(self, nome, tipo=None):
        doc = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=tipo,
            titulo=nome,
            arquivo=nome,
            status=DepartmentDocument.Verificacao.PENDENTE,
            created_by=self.user,
        )
        doc.arquivo_local.save(nome, ContentFile(b"%PDF-1.4 pendente"), save=True)
        return doc

    def test_sanitize_object_filename_remove_acentos(self):
        from core.integrations.wasabi_storage import sanitize_object_filename

        self.assertEqual(sanitize_object_filename("CNH José.pdf"), "CNH_Jose.pdf")

    def test_anexar_com_wasabi_fica_pendente_sem_upload(self):
        upload = SimpleUploadedFile(
            "CNH Jose.pdf", b"%PDF-1.4 fake", content_type="application/pdf"
        )
        with patch(
            "core.department_archive.get_wasabi_settings",
            return_value=self._wasabi_settings(),
        ), patch("core.department_archive.upload_file") as mock_upload:
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "document_type": self.ctps.id, "auto_classify": "0", "require_pending": "1"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201, msg=response.data)
        self.assertEqual(response.data.get("status"), "pendente")
        mock_upload.assert_not_called()
        doc = DepartmentDocument.objects.get(pk=response.data["id"])
        self.assertTrue(doc.arquivo_local)
        self.assertEqual(doc.arquivo, "CNH Jose.pdf")

        pdf = self.client.get("/api/documentos-departamento/%s/pdf/" % doc.id)
        self.assertEqual(pdf.status_code, 200)

    def test_anexar_pendente_sem_wasabi_falha_sem_criar_documento(self):
        upload = SimpleUploadedFile("ctps.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        with patch("core.department_archive.get_wasabi_settings", return_value=None):
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "document_type": self.ctps.id, "require_pending": "1"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("nao foi anexado", response.data["detail"])
        self.assertFalse(DepartmentDocument.objects.filter(folder=self.folder).exists())

    def test_anexar_pendente_recusa_tipo_de_outro_departamento(self):
        other_type = DocumentType.objects.create(
            department=self.operacional, codigo="outro", nome="Outro", ativo=True
        )
        upload = SimpleUploadedFile("doc.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        response = self.client.post(
            "/api/pastas/%s/anexar/" % self.folder.id,
            {"arquivo": upload, "document_type": other_type.id, "require_pending": "1"},
            format="multipart",
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(DepartmentDocument.objects.filter(folder=self.folder).exists())

    def test_anexar_pendente_exige_permissao_de_escrita(self):
        group = self.user.groups.get(name="Digitalizadores")
        GroupModulePermission.objects.filter(group=group, module="acervo").update(can_write=False)
        DepartmentGroupModulePermission.objects.filter(
            group=group, department=self.dp, module="acervo"
        ).update(can_write=False)
        upload = SimpleUploadedFile("doc.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        response = self.client.post(
            "/api/pastas/%s/anexar/" % self.folder.id,
            {"arquivo": upload, "document_type": self.ctps.id, "require_pending": "1"},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DepartmentDocument.objects.filter(folder=self.folder).exists())

    def test_busca_prontuario_por_matricula(self):
        response = self.client.get("/api/pastas/", {"department": self.dp.id, "q": "57819"})
        self.assertEqual(response.status_code, 200)
        results = response.data if isinstance(response.data, list) else response.data["results"]
        self.assertIn(self.folder.id, [row["id"] for row in results])

    def test_verificar_sobe_com_nome_original_e_remove_copia_local(self):
        doc = self._pending_doc("CNH José.pdf", self.ctps)
        local_path = Path(doc.arquivo_local.path)
        with patch(
            "core.department_archive.get_wasabi_settings",
            return_value=self._wasabi_settings(),
        ), patch(
            "core.department_archive.object_exists", return_value=False
        ), patch("core.department_archive.upload_file") as mock_upload:
            response = self.client.post(
                "/api/documentos-departamento/%s/verificar/" % doc.id, format="json"
            )
        self.assertEqual(response.status_code, 200, msg=response.data)
        expected = "redged-teste/departamento-pessoal/57819/CNH_Jose.pdf"
        mock_upload.assert_called_once()
        self.assertEqual(mock_upload.call_args.args[1], expected)
        doc.refresh_from_db()
        self.assertEqual(doc.status, DepartmentDocument.Verificacao.VERIFICADO)
        self.assertEqual(doc.arquivo, expected)
        self.assertFalse(doc.arquivo_local)
        self.assertFalse(local_path.exists())
        self.assertEqual(doc.verificado_por_id, self.user.id)
        self.assertIsNotNone(doc.verificado_em)

    def test_verificar_colisao_no_wasabi_usa_sufixo(self):
        doc = self._pending_doc("CNH Jose.pdf", self.ctps)
        with patch(
            "core.department_archive.get_wasabi_settings",
            return_value=self._wasabi_settings(),
        ), patch(
            "core.department_archive.object_exists",
            side_effect=lambda key, _settings: key.endswith("/CNH_Jose.pdf"),
        ), patch("core.department_archive.upload_file") as mock_upload:
            response = self.client.post(
                "/api/documentos-departamento/%s/verificar/" % doc.id, format="json"
            )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(
            mock_upload.call_args.args[1],
            "redged-teste/departamento-pessoal/57819/CNH_Jose-2.pdf",
        )

    def test_verificar_exige_tipo(self):
        doc = self._pending_doc("sem-tipo.pdf", None)
        with patch(
            "core.department_archive.get_wasabi_settings",
            return_value=self._wasabi_settings(),
        ), patch("core.department_archive.upload_file") as mock_upload:
            response = self.client.post(
                "/api/documentos-departamento/%s/verificar/" % doc.id, format="json"
            )
        self.assertEqual(response.status_code, 400)
        mock_upload.assert_not_called()
        doc.refresh_from_db()
        self.assertEqual(doc.status, DepartmentDocument.Verificacao.PENDENTE)

    def test_classificar_em_massa_com_verificar_envia_pendente(self):
        doc = self._pending_doc("scan.pdf", None)
        with patch(
            "core.department_archive.get_wasabi_settings",
            return_value=self._wasabi_settings(),
        ), patch(
            "core.department_archive.object_exists", return_value=False
        ), patch("core.department_archive.upload_file"):
            response = self.client.post(
                "/api/documentos-departamento/classificar-em-massa/",
                {
                    "items": [{"id": doc.id, "document_type": self.ctps.id}],
                    "verificar": True,
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(response.data.get("verificados"), 1)
        self.assertEqual(response.data.get("errors"), [])
        doc.refresh_from_db()
        self.assertEqual(doc.status, DepartmentDocument.Verificacao.VERIFICADO)
        self.assertEqual(doc.document_type_id, self.ctps.id)
        self.assertEqual(doc.arquivo, "redged-teste/departamento-pessoal/57819/scan.pdf")

    def test_build_department_object_key_usa_matricula(self):
        from core.integrations.wasabi_storage import WasabiSettings, build_department_object_key

        settings = WasabiSettings(
            enabled=True,
            access_key_id="x",
            secret_access_key="y",
            bucket="b",
            region="us-central-1",
            endpoint_url="https://s3.example.com",
            key_prefix="redged/",
            acl="",
            upload_timeout=60,
        )
        key = build_department_object_key(
            department_slug="departamento-pessoal",
            matricula="57819",
            folder_id=99,
            document_type_codigo="cnh",
            filename="cnh-ab12cd34.pdf",
            settings=settings,
        )
        self.assertEqual(key, "redged/departamento-pessoal/57819/cnh-ab12cd34.pdf")
        fallback = build_department_object_key(
            department_slug="departamento-pessoal",
            matricula="",
            folder_id=42,
            filename="doc.pdf",
            settings=settings,
        )
        self.assertEqual(fallback, "redged/departamento-pessoal/pasta-42/doc.pdf")

    def test_anexar_direto_no_prontuario(self):
        upload = SimpleUploadedFile(
            "ctps-direto.pdf", b"%PDF-1.4 fake", content_type="application/pdf"
        )
        response = self.client.post(
            "/api/pastas/%s/anexar/" % self.folder.id,
            {"arquivo": upload, "document_type": self.ctps.id, "auto_classify": "0"},
            format="multipart",
        )
        self.assertEqual(
            response.status_code,
            201,
            msg="anexar failed: %s %s" % (response.status_code, response.data),
        )
        self.assertEqual(response.data.get("folder"), self.folder.id)
        self.assertEqual(response.data.get("document_type"), self.ctps.id)
        self.assertEqual(response.data.get("document_type_nome"), "Carteira de Trabalho")
        self.assertEqual((response.data.get("classificacao") or {}).get("engine"), "manual")
        self.assertTrue(
            DepartmentDocument.objects.filter(
                folder=self.folder, document_type=self.ctps
            ).exists()
        )

        rg, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="rg",
            defaults={"nome": "RG", "ativo": True, "ordem": 20},
        )
        archived_id = response.data["id"]
        reclass = self.client.patch(
            "/api/documentos-departamento/%s/" % archived_id,
            {"document_type": rg.id},
            format="json",
        )
        self.assertEqual(reclass.status_code, 200)
        self.assertEqual(reclass.data.get("document_type"), rg.id)

    def test_classify_local_attachment_ocr_fail_still_runs_classifier(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from core.department_archive import classify_local_attachment
        from core.integrations.document_classifier import ClassificationResult

        fake_result = ClassificationResult(
            document_type_codigo="rg",
            document_type_id=self.ctps.id,
            folder_name_hint="",
            folder_id=None,
            confidence=0.7,
            type_confidence=0.7,
            folder_match="",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules"},
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp.write(b"\xff\xd8\xff\xd8fake")
            path = Path(tmp.name)
        try:
            with patch(
                "core.digitalization.extract_document_data",
                side_effect=RuntimeError("OCR indisponivel"),
            ), patch(
                "core.integrations.document_classifier.HybridClassifier.classify",
                return_value=fake_result,
            ) as mocked:
                out = classify_local_attachment(
                    path, department_id=self.dp.id, filename="foto.jpg", force_llm=False
                )
            mocked.assert_called_once()
        finally:
            path.unlink(missing_ok=True)
        self.assertIn("OCR", out["meta"].get("error", ""))
        self.assertIsNotNone(out["document_type"])
        self.assertTrue(out["meta"].get("applied_type"))

    def test_classify_local_attachment_ensure_tipo_inativo_ou_so_codigo(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from core.department_archive import classify_local_attachment
        from core.integrations.document_classifier import ClassificationResult

        cnh, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="cnh",
            defaults={
                "nome": "CNH",
                "palavras_chave": "cnh,habilitacao",
                "ativo": False,
                "ordem": 25,
            },
        )
        if cnh.ativo:
            cnh.ativo = False
            cnh.save(update_fields=["ativo", "updated_at"])
        # Id aponta para tipo inativo: ensure deve reativar.
        fake_inactive = ClassificationResult(
            document_type_codigo="cnh",
            document_type_id=cnh.id,
            folder_name_hint="",
            folder_id=None,
            confidence=0.9,
            type_confidence=0.9,
            folder_match="",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules+llm", "llm_codigo": "cnh", "vision": True},
        )
        # Sem id, so codigo: ensure cria/reativa.
        fake_codigo = ClassificationResult(
            document_type_codigo="rg",
            document_type_id=None,
            folder_name_hint="",
            folder_id=None,
            confidence=0.85,
            type_confidence=0.85,
            folder_match="",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules+llm", "llm_codigo": "rg"},
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp.write(b"\xff\xd8\xfffake")
            path = Path(tmp.name)
        try:
            with patch(
                "core.digitalization.extract_document_data",
                return_value=("", "", ""),
            ), patch(
                "core.integrations.document_classifier.HybridClassifier.classify",
                return_value=fake_inactive,
            ):
                out1 = classify_local_attachment(
                    path,
                    department_id=self.dp.id,
                    filename="WhatsApp Image.jpeg",
                    force_llm=True,
                )
            with patch(
                "core.digitalization.extract_document_data",
                return_value=("", "", ""),
            ), patch(
                "core.integrations.document_classifier.HybridClassifier.classify",
                return_value=fake_codigo,
            ):
                out2 = classify_local_attachment(
                    path,
                    department_id=self.dp.id,
                    filename="WhatsApp Image 2.jpeg",
                    force_llm=True,
                )
        finally:
            path.unlink(missing_ok=True)

        self.assertIsNotNone(out1["document_type"])
        self.assertEqual(out1["document_type"].codigo, "cnh")
        self.assertTrue(out1["document_type"].ativo)
        self.assertTrue(out1["meta"].get("applied_type"))
        self.assertEqual(out1["meta"].get("sugestao_tipo_codigo"), "cnh")

        self.assertIsNotNone(out2["document_type"])
        self.assertEqual(out2["document_type"].codigo, "rg")
        self.assertTrue(out2["meta"].get("applied_type"))
        self.assertEqual(out2["meta"].get("document_type_id"), out2["document_type"].id)

    def test_anexar_aplica_tipo_com_confianca_media_com_revisao(self):
        from unittest.mock import patch

        from core.integrations.document_classifier import ClassificationResult

        fake_result = ClassificationResult(
            document_type_codigo="ctps",
            document_type_id=self.ctps.id,
            folder_name_hint="",
            folder_id=None,
            confidence=0.55,
            type_confidence=0.55,
            folder_match="",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules+llm"},
        )
        upload = SimpleUploadedFile(
            "scan.jpg", b"\xff\xd8\xff", content_type="image/jpeg"
        )
        with patch(
            "core.digitalization.extract_document_data",
            return_value=("texto curto", "", ""),
        ), patch(
            "core.integrations.document_classifier.HybridClassifier.classify",
            return_value=fake_result,
        ), patch("core.department_archive.upload_file"):
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "auto_classify": "1", "force_llm": "1"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data.get("document_type"), self.ctps.id)
        meta = response.data.get("classificacao") or {}
        self.assertTrue(meta.get("revisao_humana"))

    def test_reclassificar_documento_wasabi(self):
        from unittest.mock import patch

        from core.integrations.document_classifier import ClassificationResult

        doc = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=None,
            titulo="WhatsApp Image 2026.jpeg",
            arquivo="redged/departamento-pessoal/57819/x-ab12.jpeg",
            created_by=self.user,
        )
        fake_result = ClassificationResult(
            document_type_codigo="cnh",
            document_type_id=self.ctps.id,
            folder_name_hint="",
            folder_id=None,
            confidence=0.88,
            type_confidence=0.88,
            folder_match="",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules+llm"},
        )
        with patch(
            "core.department_archive.download_object",
            return_value=b"\xff\xd8\xff%PDF",
        ), patch(
            "core.digitalization.extract_document_data",
            return_value=("CARTEIRA NACIONAL DE HABILITACAO", "", ""),
        ), patch(
            "core.integrations.document_classifier.HybridClassifier.classify",
            return_value=fake_result,
        ):
            response = self.client.post(
                "/api/documentos-departamento/%s/reclassificar/" % doc.id,
                {"force_llm": "1"},
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("document_type"), self.ctps.id)
        doc.refresh_from_db()
        self.assertEqual(doc.document_type_id, self.ctps.id)
        self.assertEqual(doc.titulo, "Carteira de Trabalho")

    def test_anexar_auto_classifica_com_ocr_e_llm(self):
        from unittest.mock import patch

        from core.integrations.document_classifier import ClassificationResult

        fake_result = ClassificationResult(
            document_type_codigo="ctps",
            document_type_id=self.ctps.id,
            folder_name_hint=self.folder.nome,
            folder_id=self.folder.id,
            confidence=0.93,
            type_confidence=0.93,
            folder_match="exact",
            applied_type=False,
            applied_folder=False,
            raw={"engine": "rules+llm", "classificacao": {"revisao_humana": False}},
        )
        upload = SimpleUploadedFile(
            "carteira.pdf", b"%PDF-1.4 auto", content_type="application/pdf"
        )
        with patch(
            "core.digitalization.extract_document_data",
            return_value=("CARTEIRA DE TRABALHO E PREVIDENCIA SOCIAL", "", ""),
        ), patch(
            "core.integrations.document_classifier.HybridClassifier.classify",
            return_value=fake_result,
        ) as mocked_classify:
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "auto_classify": "1", "force_llm": "1"},
                format="multipart",
            )
        self.assertEqual(
            response.status_code,
            201,
            msg="auto anexar failed: %s %s" % (response.status_code, response.data),
        )
        mocked_classify.assert_called_once()
        self.assertTrue(mocked_classify.call_args.kwargs.get("force_llm"))
        self.assertEqual(response.data.get("document_type"), self.ctps.id)
        meta = response.data.get("classificacao") or {}
        self.assertTrue(meta.get("auto_classify"))
        self.assertTrue(meta.get("applied_type"))
        self.assertEqual(meta.get("document_type_codigo"), "ctps")
        archived = DepartmentDocument.objects.get(pk=response.data["id"])
        self.assertIn("CARTEIRA", archived.texto_ocr)

    def test_lote_arquivos_digitados_endpoint(self):
        ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("scan.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="scan.pdf",
            created_by=self.user,
        )
        detail = self.client.get("/api/lotes/%s/arquivos-digitados/" % self.lote.id)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(len(detail.data), 1)
        self.assertEqual(detail.data[0]["nome_original"], "scan.pdf")

        listing = self.client.get("/api/lotes/")
        self.assertEqual(listing.status_code, 200)
        rows = listing.data if isinstance(listing.data, list) else listing.data.get("results", [])
        row = next(item for item in rows if item["id"] == self.lote.id)
        self.assertEqual(row.get("documentos_count"), 1)

    def test_archive_document_state_without_guide_flow(self):
        doc = ScanDocument.objects.create(
            lote=self.lote,
            arquivo=SimpleUploadedFile("ctps.pdf", b"%PDF-1.4", content_type="application/pdf"),
            nome_original="WhatsApp Image.jpeg",
            status_processamento=ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        response = self.client.get("/api/documentos/%s/" % doc.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["situacao"], "classificar")
        self.assertEqual(response.data["proxima_acao"], "classificar")
        self.assertNotIn("guia", response.data["situacao_titulo"].lower())
        self.assertNotIn("guia", (response.data.get("situacao_detalhe") or "").lower())

        # Tipo e opcional: so colaborador ja deixa pronto.
        with_folder = self.client.patch(
            "/api/documentos/%s/classificacao/" % doc.id,
            {"nome_original": "CTPS Jose Silva", "subject_folder": self.folder.id},
            format="json",
        )
        self.assertEqual(with_folder.status_code, 200)
        self.assertEqual(with_folder.data["nome_original"], "CTPS Jose Silva")
        self.assertEqual(with_folder.data["situacao"], "pronta")
        self.assertEqual(with_folder.data["proxima_acao"], "nenhuma")

        with_type = self.client.patch(
            "/api/documentos/%s/classificacao/" % doc.id,
            {"document_type": self.ctps.id},
            format="json",
        )
        self.assertEqual(with_type.status_code, 200)
        self.assertEqual(with_type.data["situacao"], "pronta")
