import os
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from core import test_department_archive as archive_tests
from core.integrations.document_fields import (
    campos_vazios,
    conferir_ctps,
    extract_ctps_fields,
    normalizar_campos_ctps,
    similaridade_nome,
)
from core.models import DepartmentDocument, DocumentType


def _campos(**valores):
    """Monta campos no formato {campo: {valor, confianca}} a partir de strings."""
    base = campos_vazios()
    for chave, valor in valores.items():
        base[chave] = {"valor": valor, "confianca": 0.9 if valor else 0.0}
    return base


class CtpsNormalizacaoTests(TestCase):
    def test_datas_em_formatos_brasileiros(self):
        saida = normalizar_campos_ctps(
            {
                "data_emissao": {"valor": "28.11.2000", "confianca": 0.8},
                "data_nascimento": {"valor": "30/01/72", "confianca": 0.7},
                "data_admissao": {"valor": "23/10/91", "confianca": 0.7},
            }
        )
        self.assertEqual(saida["data_emissao"]["valor"], "2000-11-28")
        self.assertEqual(saida["data_nascimento"]["valor"], "1972-01-30")
        self.assertEqual(saida["data_admissao"]["valor"], "1991-10-23")

    def test_data_invalida_vira_vazia_com_confianca_zero(self):
        saida = normalizar_campos_ctps({"data_emissao": {"valor": "31/02/2000", "confianca": 0.9}})
        self.assertEqual(saida["data_emissao"], {"valor": "", "confianca": 0.0})

    def test_cpf_formatado_e_invalido(self):
        ok = normalizar_campos_ctps({"cpf": {"valor": "02865600700", "confianca": 0.9}})
        self.assertEqual(ok["cpf"]["valor"], "028.656.007-00")
        ruim = normalizar_campos_ctps({"cpf": {"valor": "1234", "confianca": 0.9}})
        self.assertEqual(ruim["cpf"]["valor"], "")

    def test_numero_serie_e_uf(self):
        saida = normalizar_campos_ctps(
            {
                "numero": {"valor": "97.760", "confianca": 0.9},
                "serie": {"valor": "132", "confianca": 0.9},
                "uf_serie": {"valor": "rj", "confianca": 0.9},
            }
        )
        self.assertEqual(saida["numero"]["valor"], "97760")
        self.assertEqual(saida["serie"]["valor"], "132")
        self.assertEqual(saida["uf_serie"]["valor"], "RJ")
        invalida = normalizar_campos_ctps({"uf_serie": {"valor": "RIO", "confianca": 0.9}})
        self.assertEqual(invalida["uf_serie"]["valor"], "")

    def test_formato_fixo_mesmo_sem_campos(self):
        saida = normalizar_campos_ctps({})
        self.assertEqual(set(saida), set(campos_vazios()))
        self.assertTrue(all(item["valor"] == "" for item in saida.values()))


class CtpsConferenciaTests(TestCase):
    def test_nome_igual_com_acento_e_caixa_confere(self):
        resultado = conferir_ctps(
            campos=_campos(nome="José da Silva Lucas"),
            prontuario_nome="JOSE SILVA LUCAS",
        )
        self.assertEqual(resultado["nome"]["status"], "confere")
        self.assertEqual(resultado["situacao"], "confere")

    def test_nome_de_outra_pessoa_diverge(self):
        resultado = conferir_ctps(
            campos=_campos(nome="Dejair Nascimento da Silva"),
            prontuario_nome="DJALMA NASCIMENTO DA SILVA",
        )
        self.assertLess(similaridade_nome("Dejair Nascimento da Silva", "DJALMA NASCIMENTO DA SILVA"), 0.9)
        self.assertEqual(resultado["nome"]["status"], "diverge")
        self.assertEqual(resultado["situacao"], "diverge")

    def test_cpf_compara_so_digitos(self):
        resultado = conferir_ctps(
            campos=_campos(nome="Jose Silva Lucas", cpf="028.656.007-00"),
            prontuario_nome="Jose Silva Lucas",
            prontuario_cpf="02865600700",
        )
        self.assertEqual(resultado["cpf"]["status"], "confere")

    def test_cpf_diferente_diverge(self):
        resultado = conferir_ctps(
            campos=_campos(nome="Jose Silva Lucas", cpf="111.222.333-44"),
            prontuario_nome="Jose Silva Lucas",
            prontuario_cpf="02865600700",
        )
        self.assertEqual(resultado["cpf"]["status"], "diverge")
        self.assertEqual(resultado["situacao"], "diverge")

    def test_sem_campos_lidos_fica_nao_lido(self):
        resultado = conferir_ctps(campos=None, prontuario_nome="Jose", prontuario_cpf="")
        self.assertEqual(resultado["situacao"], "nao_lido")

    def test_sem_cpf_no_prontuario_nao_compara(self):
        resultado = conferir_ctps(
            campos=_campos(nome="Jose Silva Lucas", cpf="028.656.007-00"),
            prontuario_nome="Jose Silva Lucas",
            prontuario_cpf="",
        )
        self.assertEqual(resultado["cpf"]["status"], "sem_dado")
        self.assertEqual(resultado["situacao"], "confere")


class CtpsExtracaoLlmTests(TestCase):
    ENVELOPE = (
        '{"choices": [{"message": {"content": "{\\"campos\\": {'
        '\\"nome\\": {\\"valor\\": \\"Jose Silva Lucas\\", \\"confianca\\": 0.9}, '
        '\\"cpf\\": {\\"valor\\": \\"02865600700\\", \\"confianca\\": 0.8}}}"}}]}'
    )

    def test_sem_chave_devolve_erro_sem_levantar(self):
        with patch("core.integrations.document_fields.llm_configured", return_value=False):
            resultado = extract_ctps_fields(Path("qualquer.jpg"))
        self.assertIn("IA desligada", resultado["erro"])
        self.assertEqual(set(resultado["campos"]), set(campos_vazios()))

    def test_lê_json_da_resposta_e_normaliza(self):
        with patch("core.integrations.document_fields.llm_configured", return_value=True), patch(
            "core.integrations.document_fields.llm_vision_model", return_value="modelo-teste"
        ), patch(
            "core.integrations.document_fields._image_data_url", return_value="data:image/jpeg;base64,AAAA"
        ), patch(
            "core.integrations.document_fields._chat_completion", return_value=self.ENVELOPE
        ) as mocked:
            resultado = extract_ctps_fields(Path("ctps.jpg"))
        mocked.assert_called_once()
        self.assertEqual(resultado["erro"], "")
        self.assertEqual(resultado["modelo"], "modelo-teste")
        self.assertEqual(resultado["campos"]["nome"]["valor"], "Jose Silva Lucas")
        self.assertEqual(resultado["campos"]["cpf"]["valor"], "028.656.007-00")

    def test_resposta_sem_json_vira_erro(self):
        ruim = '{"choices": [{"message": {"content": "desculpe, nao consigo"}}]}'
        with patch("core.integrations.document_fields.llm_configured", return_value=True), patch(
            "core.integrations.document_fields.llm_vision_model", return_value="m"
        ), patch(
            "core.integrations.document_fields._image_data_url", return_value="data:image/jpeg;base64,AAAA"
        ), patch("core.integrations.document_fields._chat_completion", return_value=ruim):
            resultado = extract_ctps_fields(Path("ctps.jpg"))
        self.assertIn("sem JSON", resultado["erro"])

    def test_sem_nenhum_campo_legivel_avisa(self):
        vazio = '{"choices": [{"message": {"content": "{\\"campos\\": {}}"}}]}'
        with patch("core.integrations.document_fields.llm_configured", return_value=True), patch(
            "core.integrations.document_fields.llm_vision_model", return_value="m"
        ), patch(
            "core.integrations.document_fields._image_data_url", return_value="data:image/jpeg;base64,AAAA"
        ), patch("core.integrations.document_fields._chat_completion", return_value=vazio):
            resultado = extract_ctps_fields(Path("ctps.jpg"))
        self.assertIn("Nenhum campo legivel", resultado["erro"])


@override_settings(MEDIA_ROOT="/tmp/redged-test-media-ctps")
class CtpsAnexoEReleituraTests(TestCase):
    # Reaproveita o cenario de DepartmentArchiveTests (departamento, pasta, tipo CTPS e permissoes).
    setUp = archive_tests.DepartmentArchiveTests.setUp
    _wasabi_settings = archive_tests.DepartmentArchiveTests._wasabi_settings
    _pending_doc = archive_tests.DepartmentArchiveTests._pending_doc

    LEITURA_NOME_DIFERENTE = {
        "tipo": "ctps",
        "erro": "",
        "modelo": "m",
        "campos": _campos(nome="Dejair Nascimento da Silva", cpf=""),
    }
    LEITURA_NOME_IGUAL = {
        "tipo": "ctps",
        "erro": "",
        "modelo": "m",
        "campos": _campos(nome="Jose Silva Lucas", cpf="028.656.007-00"),
    }

    def test_anexar_ctps_nao_le_automaticamente_por_padrao(self):
        upload = SimpleUploadedFile("CTPS.jpg", b"\xff\xd8\xff\xd9", content_type="image/jpeg")
        with patch.dict(os.environ, {"REDGED_CTPS_LEITURA_AUTO": "0"}), patch(
            "core.department_archive.get_wasabi_settings", return_value=self._wasabi_settings()
        ), patch("core.department_archive.extract_ctps_fields") as mocked:
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "document_type": self.ctps.id, "auto_classify": "0"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201, msg=response.data)
        mocked.assert_not_called()
        self.assertEqual(response.data["dados_extraidos"], {})
        self.assertIsNone(response.data["dados_lidos_em"])
        self.assertEqual(response.data["conferencia"]["situacao"], "nao_lido")

    def test_anexar_ctps_com_leitura_automatica_ligada_le_e_confere(self):
        upload = SimpleUploadedFile("CTPS.jpg", b"\xff\xd8\xff\xd9", content_type="image/jpeg")
        with patch.dict(os.environ, {"REDGED_CTPS_LEITURA_AUTO": "1"}), patch(
            "core.department_archive.get_wasabi_settings", return_value=self._wasabi_settings()
        ), patch(
            "core.department_archive.extract_ctps_fields", return_value=self.LEITURA_NOME_DIFERENTE
        ) as mocked:
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "document_type": self.ctps.id, "auto_classify": "0"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201, msg=response.data)
        mocked.assert_called_once()
        self.assertEqual(response.data["dados_extraidos"]["campos"]["nome"]["valor"], "Dejair Nascimento da Silva")
        self.assertIsNotNone(response.data["dados_lidos_em"])
        self.assertEqual(response.data["conferencia"]["situacao"], "diverge")

    def test_anexar_outro_tipo_nao_chama_leitura_de_ctps(self):
        rg, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="rg", defaults={"nome": "RG", "ativo": True, "ordem": 20}
        )
        upload = SimpleUploadedFile("RG.jpg", b"\xff\xd8\xff\xd9", content_type="image/jpeg")
        with patch(
            "core.department_archive.get_wasabi_settings", return_value=self._wasabi_settings()
        ), patch("core.department_archive.extract_ctps_fields") as mocked:
            response = self.client.post(
                "/api/pastas/%s/anexar/" % self.folder.id,
                {"arquivo": upload, "document_type": rg.id, "auto_classify": "0"},
                format="multipart",
            )
        self.assertEqual(response.status_code, 201, msg=response.data)
        mocked.assert_not_called()
        self.assertIsNone(response.data["conferencia"])

    def test_ler_dados_em_pendente_regrava_ficha(self):
        doc = self._pending_doc("CTPS.jpg", self.ctps)
        with patch(
            "core.department_archive.extract_ctps_fields", return_value=self.LEITURA_NOME_IGUAL
        ):
            response = self.client.post("/api/documentos-departamento/%s/ler-dados/" % doc.id)
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(response.data["conferencia"]["situacao"], "confere")
        doc.refresh_from_db()
        self.assertEqual(doc.dados_extraidos["campos"]["nome"]["valor"], "Jose Silva Lucas")
        self.assertIsNotNone(doc.dados_lidos_em)

    def test_ler_dados_em_verificado_baixa_do_wasabi(self):
        doc = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.ctps,
            titulo="CTPS",
            arquivo="redged-teste/departamento-pessoal/57819/CTPS.jpg",
            status=DepartmentDocument.Verificacao.VERIFICADO,
            created_by=self.user,
        )
        with patch(
            "core.department_archive.download_object", return_value=b"\xff\xd8\xff\xd9"
        ) as mock_download, patch(
            "core.department_archive.extract_ctps_fields", return_value=self.LEITURA_NOME_IGUAL
        ):
            response = self.client.post("/api/documentos-departamento/%s/ler-dados/" % doc.id)
        self.assertEqual(response.status_code, 200, msg=response.data)
        mock_download.assert_called_once_with("redged-teste/departamento-pessoal/57819/CTPS.jpg")
        self.assertEqual(response.data["status"], "verificado")

    def test_ler_dados_recusa_tipo_que_nao_e_ctps(self):
        rg, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="rg", defaults={"nome": "RG", "ativo": True, "ordem": 20}
        )
        doc = self._pending_doc("RG.jpg", rg)
        with patch("core.department_archive.extract_ctps_fields") as mocked:
            response = self.client.post("/api/documentos-departamento/%s/ler-dados/" % doc.id)
        self.assertEqual(response.status_code, 400)
        mocked.assert_not_called()

    def test_leitura_vazia_fica_nao_lido_sem_quebrar(self):
        doc = self._pending_doc("CTPS.jpg", self.ctps)
        vazio = {"tipo": "ctps", "erro": "Nenhum campo legivel nesta imagem.", "modelo": "m", "campos": campos_vazios()}
        with patch("core.department_archive.extract_ctps_fields", return_value=vazio):
            response = self.client.post("/api/documentos-departamento/%s/ler-dados/" % doc.id)
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(response.data["conferencia"]["situacao"], "nao_lido")
        self.assertEqual(response.data["dados_extraidos"]["erro"], "Nenhum campo legivel nesta imagem.")
