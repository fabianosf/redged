"""Testes do classificador preciso (pistas BR + validacao LLM)."""

from __future__ import annotations

from django.test import SimpleTestCase, TestCase, override_settings
from unittest.mock import patch

from core.integrations.doc_hints import (
    extract_document_hints,
    is_valid_cpf,
    mask_cpf,
    mask_pii_in_text,
)
from core.integrations.document_types_catalog import ALLOWED_DOCUMENT_TYPE_SET
from core.integrations.llm_classify import (
    build_classifier_user_prompt,
    validate_classification_payload,
)


class DocHintsTests(SimpleTestCase):
    def test_valid_cpf_generates_hint(self):
        text = "Cadastro de Pessoas Fisicas\nCPF: 529.982.247-25\nNome: Teste"
        self.assertTrue(is_valid_cpf("52998224725"))
        hints = extract_document_hints(text, filename="cpf_scan.pdf")
        self.assertTrue(any("CPF valido" in h for h in hints["hints"]))
        self.assertEqual(hints["documents"][0]["kind"], "cpf")
        self.assertEqual(hints["documents"][0]["masked"], mask_cpf("52998224725"))

    def test_mask_pii_in_evidence(self):
        masked = mask_pii_in_text("documento CPF 529.982.247-25 ok")
        self.assertIn("***.***.***-25", masked)
        self.assertNotIn("529.982.247-25", masked)

    def test_keyword_hints_cnh_context(self):
        hints = extract_document_hints(
            "CARTEIRA NACIONAL DE HABILITACAO\nRegistro",
            filename="cnh.jpeg",
        )
        joined = " ".join(hints["hints"]).lower()
        self.assertIn("habilitacao", joined)
        self.assertIn("nome_arquivo", joined)


class ValidateClassificationPayloadTests(SimpleTestCase):
    def test_invalid_json_becomes_ilegivel(self):
        result = validate_classification_payload(None, invalid_reason="JSON invalido")
        self.assertEqual(result["tipo"], "ilegivel")
        self.assertTrue(result["revisao_humana"])
        self.assertEqual(result["document_type_codigo"], "ilegivel")

    def test_tipo_fora_da_lista_vira_outro_documento(self):
        result = validate_classification_payload(
            {
                "tipo": "passaporte_alienigena",
                "confianca": 0.95,
                "evidencias": ["texto"],
                "qualidade_leitura": "boa",
            }
        )
        self.assertEqual(result["tipo"], "outro_documento")
        self.assertTrue(result["revisao_humana"])
        self.assertIn(result["tipo"], ALLOWED_DOCUMENT_TYPE_SET)

    def test_baixa_confianca_marca_revisao_humana(self):
        result = validate_classification_payload(
            {
                "tipo": "rg",
                "confianca": 0.55,
                "evidencias": ["REGISTRO GERAL"],
                "qualidade_leitura": "media",
            }
        )
        self.assertEqual(result["tipo"], "rg")
        self.assertTrue(result["revisao_humana"])
        self.assertLess(result["confianca"], 0.70)

    def test_alta_confianca_sem_revisao(self):
        result = validate_classification_payload(
            {
                "tipo": "ctps",
                "confianca": 0.88,
                "evidencias": ["CARTEIRA DE TRABALHO"],
                "qualidade_leitura": "boa",
                "folder_name_hint": "Maria Souza",
            }
        )
        self.assertEqual(result["tipo"], "ctps")
        self.assertFalse(result["revisao_humana"])
        self.assertEqual(result["folder_name_hint"], "Maria Souza")

    def test_prompt_injeta_pistas_e_ocr(self):
        prompt = build_classifier_user_prompt(
            ocr_text="CARTEIRA DE TRABALHO",
            filename="ctps.pdf",
            hints={"hint_text": "- palavra-chave: CTPS"},
        )
        self.assertIn("CTPS", prompt)
        self.assertIn("CARTEIRA DE TRABALHO", prompt)
        self.assertIn("ctps.pdf", prompt)
        self.assertIn("rg", prompt)


@override_settings(MEDIA_ROOT="/tmp/redged-test-media-precise")
class HybridPreciseClassifierTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile

        from core.models import Department, DocumentType, Lote, ScanDocument, SubjectFolder

        User = get_user_model()
        self.user = User.objects.create_user("precise-user", password="x")
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.folder = SubjectFolder.objects.create(
            department=self.dp, nome="Jose Silva Lucas", created_by=self.user
        )
        self.ctps, _ = DocumentType.objects.get_or_create(
            department=self.dp,
            codigo="ctps",
            defaults={
                "nome": "CTPS",
                "palavras_chave": "carteira de trabalho,ctps",
                "ativo": True,
                "ordem": 10,
            },
        )
        self.lote = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO,
            nome_do_lote="Lote preciso",
            department=self.dp,
            created_by=self.user,
        )
        self.ScanDocument = ScanDocument
        self.SimpleUploadedFile = SimpleUploadedFile

    def test_llm_tipo_fora_acervo_aprende_e_aplica(self):
        from core.integrations.document_classifier import apply_classification_to_scan
        from core.models import DocumentType

        self.assertFalse(
            DocumentType.objects.filter(department=self.dp, codigo="passaporte").exists()
        )
        doc = self.ScanDocument.objects.create(
            lote=self.lote,
            arquivo=self.SimpleUploadedFile(
                "x.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
            nome_original="passaporte.pdf",
            texto_extraido="REPUBLICA FEDERATIVA PASSAPORTE",
            status_processamento=self.ScanDocument.ProcessingStatus.PROCESSED,
            created_by=self.user,
        )
        fake = {
            "tipo": "passaporte",
            "document_type_codigo": "passaporte",
            "confianca": 0.91,
            "confidence": 0.91,
            "revisao_humana": False,
            "qualidade_leitura": "boa",
            "evidencias": ["PASSAPORTE"],
            "folder_name_hint": "",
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
        ):
            result = apply_classification_to_scan(
                doc, self.dp.id, force_llm=True, replace_type=True
            )
        doc.refresh_from_db()
        self.assertEqual(doc.suggested_document_type_codigo, "passaporte")
        self.assertTrue(
            DocumentType.objects.filter(department=self.dp, codigo="passaporte").exists()
        )
        self.assertEqual(doc.document_type.codigo, "passaporte")
        self.assertTrue(result.applied_type)
        self.assertTrue((result.raw or {}).get("mapped_in_acervo"))
        self.assertTrue((result.raw or {}).get("classificacao", {}).get("tipo_criado"))

    def test_ensure_document_type_from_catalog(self):
        from core.integrations.document_types_catalog import ensure_document_type
        from core.models import DocumentType

        created, was_new = ensure_document_type(self.dp.id, "titulo_eleitor")
        self.assertTrue(was_new)
        self.assertEqual(created.codigo, "titulo_eleitor")
        self.assertTrue(created.ativo)
        again, was_new2 = ensure_document_type(self.dp.id, "titulo_eleitor")
        self.assertFalse(was_new2)
        self.assertEqual(again.id, created.id)
        self.assertIsNone(ensure_document_type(self.dp.id, "ilegivel")[0])
        self.assertEqual(
            DocumentType.objects.filter(department=self.dp, codigo="ilegivel").count(),
            0,
        )

    def test_outro_documento_mapeia_para_outros_no_acervo(self):
        from core.integrations.document_classifier import HybridClassifier
        from core.models import DocumentType

        fake = {
            "tipo": "outro_documento",
            "document_type_codigo": "outro_documento",
            "confianca": 0.9,
            "confidence": 0.9,
            "revisao_humana": True,
            "qualidade_leitura": "media",
            "evidencias": ["folha de ponto"],
            "folder_name_hint": "",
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
        ):
            result = HybridClassifier().classify(
                "",
                self.dp.id,
                filename="WhatsApp Image.jpeg",
                force_llm=True,
            )
        self.assertEqual(result.document_type_codigo, "outros")
        self.assertIsNotNone(result.document_type_id)
        self.assertTrue(
            DocumentType.objects.filter(
                department=self.dp, codigo="outros", ativo=True
            ).exists()
        )
        self.assertTrue((result.raw or {}).get("mapped_in_acervo"))

    def test_classify_with_llm_validation_path_invalid_json(self):
        from core.integrations import llm_classify as mod

        with patch.dict(
            "os.environ",
            {"REDGED_LLM_ENABLED": "1", "REDGED_LLM_API_KEY": "k"},
            clear=False,
        ), patch.object(
            mod,
            "_chat_completion",
            return_value='{"choices":[{"message":{"content":"nao-e-json"}}]}',
        ):
            result = mod.classify_with_llm(
                ocr_text="x",
                filename="a.pdf",
                types=[],
                precision=True,
            )
        self.assertIsNotNone(result)
        self.assertEqual(result["tipo"], "ilegivel")
        self.assertTrue(result["revisao_humana"])
