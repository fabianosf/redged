from django.test import TestCase, override_settings
from django.utils import timezone

from core import test_department_archive as archive_tests
from core.integrations.document_fields import (
    DOCUMENT_SCHEMAS,
    CTPS_CAMPOS,
    validar_valores,
)
from core.models import Department, DepartmentDocument, DocumentType, SubjectFolder

BUSCAR = "/api/documentos-departamento/buscar/"


class SchemaTests(TestCase):
    def test_esquema_ctps_cobre_os_campos_da_leitura(self):
        chaves = {campo["chave"] for campo in DOCUMENT_SCHEMAS["ctps"]["campos"]}
        self.assertEqual(chaves, set(CTPS_CAMPOS))

    def test_validar_valores_normaliza_e_reporta_erro(self):
        schema = DOCUMENT_SCHEMAS["ctps"]
        limpos, erros = validar_valores(
            schema,
            {"numero": "97.760", "uf_serie": "rj", "cpf": "02865600700", "data_emissao": "28/11/2000"},
        )
        self.assertEqual(erros, {})
        self.assertEqual(limpos["numero"], "97760")
        self.assertEqual(limpos["uf_serie"], "RJ")
        self.assertEqual(limpos["cpf"], "028.656.007-00")
        self.assertEqual(limpos["data_emissao"], "2000-11-28")
        self.assertEqual(limpos["serie"], "")

    def test_valor_invalido_vira_erro_e_nao_e_apagado_em_silencio(self):
        _limpos, erros = validar_valores(
            DOCUMENT_SCHEMAS["ctps"], {"cpf": "123", "data_emissao": "31/02/2000", "uf_serie": "RIO"}
        )
        self.assertEqual(set(erros), {"cpf", "data_emissao", "uf_serie"})


@override_settings(MEDIA_ROOT="/tmp/redged-test-media-busca")
class DocumentSearchTests(TestCase):
    # Reaproveita o cenario de DepartmentArchiveTests (departamento, pasta, tipo CTPS e permissoes).
    setUp_base = archive_tests.DepartmentArchiveTests.setUp

    def setUp(self):
        self.setUp_base()
        self.folder.cpf = "028.656.007-00"
        self.folder.empresa = "Redentor"
        self.folder.save()
        self.folder2 = SubjectFolder.objects.create(
            department=self.dp,
            nome="Maria Souza",
            codigo_externo="00123",
            cpf="11122233344",
            empresa="Barra",
            created_by=self.user,
        )
        self.rg, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="rg", defaults={"nome": "RG", "ativo": True, "ordem": 20}
        )
        self.ctps1 = self._doc(
            self.folder,
            self.ctps,
            {"numero": "97760", "serie": "132", "uf_serie": "RJ", "data_emissao": "2000-11-28"},
        )
        self.ctps2 = self._doc(
            self.folder2,
            self.ctps,
            {"numero": "55500", "serie": "001", "uf_serie": "SP", "data_emissao": "1995-05-02"},
        )
        self.rg1 = self._doc(self.folder, self.rg, None)

    def _doc(self, folder, tipo, confirmados):
        return DepartmentDocument.objects.create(
            department=folder.department,
            folder=folder,
            document_type=tipo,
            titulo=tipo.nome,
            arquivo="redged-teste/departamento-pessoal/%s/%s.pdf" % (folder.codigo_externo, tipo.codigo),
            status=DepartmentDocument.Verificacao.VERIFICADO,
            dados_confirmados=confirmados or {},
            dados_confirmados_em=timezone.now() if confirmados else None,
            dados_confirmados_por=self.user if confirmados else None,
            created_by=self.user,
        )

    def _buscar(self, **params):
        return self.client.get(BUSCAR, params)

    def _ids(self, response):
        self.assertEqual(response.status_code, 200, msg=getattr(response, "data", None))
        return {row["id"] for row in response.data["results"]}

    # --- ancora, tipo e paginacao ------------------------------------------
    def test_sem_filtro_recusa(self):
        self.assertEqual(self._buscar().status_code, 400)
        self.assertEqual(self._buscar(situacao="ativo").status_code, 400)

    def test_tipo_sozinho_lista_documentos_do_tipo_com_campos(self):
        response = self._buscar(tipo=self.ctps.id)
        self.assertEqual(self._ids(response), {self.ctps1.id, self.ctps2.id})
        linha = next(row for row in response.data["results"] if row["id"] == self.ctps1.id)
        self.assertEqual(linha["funcionario_nome"], "Jose Silva Lucas")
        self.assertEqual(linha["matricula"], "57819")
        self.assertEqual(linha["campos"]["numero"], "97760")
        self.assertTrue(linha["confirmado"])
        self.assertEqual(response.data["tipo"]["codigo"], "ctps")

    def test_paginacao(self):
        response = self._buscar(tipo=self.ctps.id, page_size=1)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(response.data["pages"], 2)
        self.assertEqual(len(response.data["results"]), 1)
        segunda = self._buscar(tipo=self.ctps.id, page_size=1, page=2)
        self.assertEqual(len(segunda.data["results"]), 1)
        self.assertNotEqual(response.data["results"][0]["id"], segunda.data["results"][0]["id"])

    # --- funcionario: CPF, matricula, nome ----------------------------------
    def test_cpf_com_e_sem_mascara_e_parcial(self):
        esperado = {self.ctps1.id, self.rg1.id}
        self.assertEqual(self._ids(self._buscar(cpf="028.656.007-00")), esperado)
        self.assertEqual(self._ids(self._buscar(cpf="02865600700")), esperado)
        # CPF da outra pasta esta salvo sem mascara; busca parcial acha mesmo assim.
        self.assertEqual(self._ids(self._buscar(cpf="1112223")), {self.ctps2.id})

    def test_cpf_curto_demais_recusa(self):
        self.assertEqual(self._buscar(cpf="12").status_code, 400)

    def test_matricula_com_e_sem_zero_a_esquerda(self):
        esperado = {self.ctps1.id, self.rg1.id}
        self.assertEqual(self._ids(self._buscar(matricula="57819")), esperado)
        self.assertEqual(self._ids(self._buscar(matricula="057819")), esperado)
        self.assertEqual(self._ids(self._buscar(matricula="00123")), {self.ctps2.id})

    def test_nome_por_partes_e_minimo_de_letras(self):
        self.assertEqual(
            self._ids(self._buscar(nome="silva lucas")), {self.ctps1.id, self.rg1.id}
        )
        self.assertEqual(self._buscar(nome="ab").status_code, 400)

    def test_nome_combinado_com_tipo(self):
        self.assertEqual(self._ids(self._buscar(tipo=self.ctps.id, nome="jose")), {self.ctps1.id})

    def test_busca_documento_cpf_por_nome_parcial_do_funcionario(self):
        cpf_type, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="cpf", defaults={"nome": "CPF", "ativo": True}
        )
        self.folder.nome = "DEJANE SILVA"
        self.folder.save()
        cpf_doc = self._doc(self.folder, cpf_type, None)
        self._doc(self.folder2, cpf_type, None)
        self.assertEqual(
            self._ids(self._buscar(department=self.dp.id, tipo=cpf_type.id, nome="dej")),
            {cpf_doc.id},
        )

    def test_busca_prontuario_por_nome_sem_documento_do_tipo(self):
        cpf_type, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="cpf", defaults={"nome": "CPF", "ativo": True}
        )
        self.folder.nome = "DEJANE SILVA"
        self.folder.save()
        self.assertEqual(
            self._ids(self._buscar(department=self.dp.id, tipo=cpf_type.id, nome="dej")), set()
        )
        response = self.client.get("/api/pastas/", {"department": self.dp.id, "q": "dej"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.data["results"]], [self.folder.id])

    def test_ctps_do_prontuario_pode_ser_cadastrada_editada_e_pesquisada_sem_arquivo(self):
        dados = {
            "numero": "00123", "serie": "132 RJ", "data_emissao": "28/11/2000",
            "uf_emissao": "RJ", "nome": "Maria Souza", "local_nascimento": "Rio de Janeiro",
            "uf_nascimento": "RJ", "data_nascimento": "1976-01-30", "filiacao": "Pai / Mãe",
            "documento_identidade": "RG 123", "chegada_brasil": "",
            "documento_estrangeiro": "RNE 123", "estrangeiro_expedido_em": "2020-01-01",
            "estrangeiro_uf": "SP", "observacoes": "Observação",
        }
        response = self.client.post(
            "/api/pastas/",
            {"department": self.dp.id, "nome": "Maria Souza", "empresa": "Redentor", "dados_ctps": dados},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        folder_id = response.data["id"]
        self.assertEqual(response.data["dados_ctps"]["numero"], "00123")
        self.assertEqual(response.data["dados_ctps"]["data_emissao"], "2000-11-28")
        self.assertIsNone(response.data["dados_ctps"]["chegada_brasil"])
        self.assertFalse(DepartmentDocument.objects.filter(folder_id=folder_id).exists())
        response = self.client.get("/api/pastas/", {
            "department": self.dp.id, "ctps_numero": "00123", "com_ctps": "1", "nome": "maria souza",
        })
        self.assertEqual([row["id"] for row in response.data["results"]], [folder_id])
        dados["observacoes"] = "Alterado"
        response = self.client.patch("/api/pastas/%s/" % folder_id, {"dados_ctps": dados}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["dados_ctps"]["observacoes"], "Alterado")
        self.assertEqual(SubjectFolder.objects.get(pk=folder_id).dados_ctps["numero"], "00123")

    def test_ctps_do_prontuario_rejeita_invalidos_e_preserva_cadastros_legados(self):
        url = "/api/pastas/%s/" % self.folder.id
        for dados in (
            {"numero": "1234", "serie": "1"},
            {"numero": "12345", "serie": ""},
            {"numero": "12345", "serie": "1", "uf_emissao": "XX"},
            {"numero": "12345", "serie": "1", "data_emissao": "31/02/2000"},
            {"numero": "12345", "serie": "1", "inexistente": "x"},
        ):
            self.assertEqual(self.client.patch(url, {"dados_ctps": dados}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(url, {"cargo": "Motorista"}, format="json").status_code, 200)
        self.assertEqual(self._buscar(tipo=self.ctps.id, **{"campo.numero_exato": "1234"}).status_code, 400)
        self.assertEqual(self.client.get("/api/pastas/", {"ctps_numero": "1234"}).status_code, 400)
        response = self.client.post(
            "/api/pastas/", {"department": self.dp.id, "nome": "Novo funcionário"}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("dados_ctps", response.data)

    def test_endereco_do_prontuario_criacao_edicao_e_preservacao(self):
        endereco = {
            "endereco": "Rua das Flores", "numero_endereco": "123", "apartamento": "201",
            "bairro": "Centro", "cidade": "Rio de Janeiro", "cep": "20000-000",
        }
        dados_ctps = {"numero": "00123", "serie": "12", "observacoes": "Anotação anterior"}
        response = self.client.post(
            "/api/pastas/",
            {"department": self.dp.id, "nome": "Ana Souza", "dados_ctps": dados_ctps, **endereco},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        folder_id = response.data["id"]
        for field, value in endereco.items():
            self.assertEqual(response.data[field], value)
        response = self.client.patch(
            "/api/pastas/%s/" % folder_id,
            {"apartamento": "302", "bairro": "", "dados_ctps": dados_ctps},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.get("/api/pastas/%s/" % folder_id)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["endereco"], endereco["endereco"])
        self.assertEqual(response.data["apartamento"], "302")
        self.assertEqual(response.data["bairro"], "")
        self.assertEqual(response.data["cep"], endereco["cep"])
        self.assertEqual(response.data["dados_ctps"]["observacoes"], "Anotação anterior")
        self.assertEqual(SubjectFolder.objects.get(pk=folder_id).apartamento, "302")

    def test_endereco_e_opcional_e_valida_tamanho(self):
        url = "/api/pastas/%s/" % self.folder.id
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        for field in ("endereco", "numero_endereco", "apartamento", "bairro", "cidade", "cep"):
            self.assertEqual(response.data[field], "")
        response = self.client.patch(url, {"cep": "1234567890"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("cep", response.data)

    def test_rg_cnh_sao_persistidos_atualizados_e_podem_ser_limpos(self):
        dados = {
            "numero_rg": "00.123.456-7", "numero_cnh": "00123456789",
            "data_emissao_cnh": "2020-01-03", "validade_cnh": "2030-01-03",
        }
        response = self.client.post(
            "/api/pastas/",
            {"department": self.dp.id, "nome": "Ana Souza",
             "dados_ctps": {"numero": "00123", "serie": "12"}, **dados},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        url = "/api/pastas/%s/" % response.data["id"]
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        for field, value in dados.items():
            self.assertEqual(response.data[field], value)
        response = self.client.patch(
            url, {"numero_rg": "999X", "numero_cnh": "", "validade_cnh": None}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["numero_rg"], "999X")
        self.assertEqual(response.data["numero_cnh"], "")
        self.assertEqual(response.data["data_emissao_cnh"], "2020-01-03")
        self.assertIsNone(response.data["validade_cnh"])
        folder = SubjectFolder.objects.get(pk=response.data["id"])
        self.assertEqual(folder.numero_rg, "999X")
        self.assertIsNone(folder.validade_cnh)

    def test_rg_cnh_opcionais_e_data_invalida_recusada(self):
        url = "/api/pastas/%s/" % self.folder.id
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["numero_rg"], "")
        self.assertEqual(response.data["numero_cnh"], "")
        self.assertIsNone(response.data["data_emissao_cnh"])
        self.assertIsNone(response.data["validade_cnh"])
        response = self.client.patch(url, {"validade_cnh": "2025-02-31"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("validade_cnh", response.data)

    def test_empresa_e_situacao(self):
        self.assertEqual(self._ids(self._buscar(empresa="barra")), {self.ctps2.id})
        self.folder2.situacao = SubjectFolder.Situacao.DESLIGADO
        self.folder2.save()
        self.assertEqual(
            self._ids(self._buscar(tipo=self.ctps.id, situacao="desligado")), {self.ctps2.id}
        )
        self.assertEqual(self._buscar(tipo=self.ctps.id, situacao="xx").status_code, 400)

    # --- campos do documento -------------------------------------------------
    def test_campos_numero_serie_e_uf(self):
        base = {"tipo": self.ctps.id}
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.numero": "97760"})), {self.ctps1.id})
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.numero": "977"})), {self.ctps1.id})
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.serie": "001"})), {self.ctps2.id})
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.uf_serie": "rj"})), {self.ctps1.id})

    def test_busca_ctps_por_numero_exato_preserva_zeros_e_exclui_outros_documentos(self):
        outra = self._doc(self.folder2, self.ctps, {"numero": "097760"})
        zeros = self._doc(self.folder2, self.ctps, {"numero": "00123"})
        self.rg1.dados_confirmados = {"numero": "97760"}
        self.rg1.save()
        base = {"department": self.dp.id, "tipo": self.ctps.id}
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.numero_exato": "97760"})), {self.ctps1.id})
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.numero_exato": "00123"})), {zeros.id})
        self.assertNotIn(outra.id, self._ids(self._buscar(**base, **{"campo.numero_exato": "97760"})))

    def test_busca_ctps_numero_exato_requer_confirmacao_e_cinco_digitos(self):
        sem_confirmar = self._doc(self.folder2, self.ctps, None)
        sem_confirmar.dados_confirmados = {"numero": "12345"}
        sem_confirmar.save()
        base = {"department": self.dp.id, "tipo": self.ctps.id}
        self.assertEqual(self._ids(self._buscar(**base, **{"campo.numero_exato": "12345"})), set())
        for numero in ("1234", "123456", "12a45"):
            self.assertEqual(self._buscar(**base, **{"campo.numero_exato": numero}).status_code, 400)
        self.assertEqual(self._buscar(tipo=self.rg.id, **{"campo.numero_exato": "12345"}).status_code, 400)

    def test_busca_ctps_por_nome_e_numero_combinados(self):
        base = {"department": self.dp.id, "tipo": self.ctps.id}
        self.assertEqual(self._ids(self._buscar(**base, nome="silva lucas")), {self.ctps1.id})
        self.assertEqual(
            self._ids(self._buscar(**base, nome="silva", **{"campo.numero_exato": "97760"})),
            {self.ctps1.id},
        )
        self.assertEqual(
            self._ids(self._buscar(**base, nome="maria", **{"campo.numero_exato": "97760"})), set()
        )

    def test_campo_data_emissao_por_periodo(self):
        base = {"tipo": self.ctps.id}
        self.assertEqual(
            self._ids(
                self._buscar(
                    **base, **{"campo.data_emissao_de": "01/01/2000", "campo.data_emissao_ate": "31/12/2000"}
                )
            ),
            {self.ctps1.id},
        )
        self.assertEqual(
            self._ids(self._buscar(**base, **{"campo.data_emissao_ate": "1999-12-31"})), {self.ctps2.id}
        )
        invalida = self._buscar(**base, **{"campo.data_emissao_de": "31/02/2000"})
        self.assertEqual(invalida.status_code, 400)

    def test_campo_sem_tipo_recusa(self):
        self.assertEqual(self._buscar(**{"campo.numero": "97760"}).status_code, 400)
        self.assertEqual(self._buscar(tipo=self.rg.id, **{"campo.numero": "1"}).status_code, 400)

    def test_campo_com_valor_invalido_recusa(self):
        resposta = self._buscar(tipo=self.ctps.id, **{"campo.numero": "abc"})
        self.assertEqual(resposta.status_code, 400)

    def test_dado_nao_confirmado_nao_entra_na_busca(self):
        sem_confirmar = self._doc(self.folder2, self.ctps, None)
        sem_confirmar.dados_extraidos = {"campos": {"numero": {"valor": "11111", "confianca": 0.9}}}
        sem_confirmar.save()
        self.assertEqual(
            self._ids(self._buscar(tipo=self.ctps.id, **{"campo.numero": "11111"})), set()
        )
        linha = next(
            row
            for row in self._buscar(tipo=self.ctps.id).data["results"]
            if row["id"] == sem_confirmar.id
        )
        self.assertFalse(linha["confirmado"])

    # --- busca livre ---------------------------------------------------------
    def test_busca_livre_acha_funcionario_matricula_cpf_e_campo(self):
        self.assertEqual(self._ids(self._buscar(busca="Maria")), {self.ctps2.id})
        self.assertEqual(self._ids(self._buscar(busca="57819")), {self.ctps1.id, self.rg1.id})
        self.assertEqual(self._ids(self._buscar(busca="028.656")), {self.ctps1.id, self.rg1.id})
        self.assertEqual(self._ids(self._buscar(busca="55500")), {self.ctps2.id})

    # --- escopo --------------------------------------------------------------
    def test_nao_mostra_documentos_de_departamento_sem_acesso(self):
        outro, _ = Department.objects.get_or_create(
            slug="rh-externo", defaults={"nome": "RH Externo", "pode_guia": False, "ativo": True}
        )
        pasta = SubjectFolder.objects.create(
            department=outro, nome="Jose Silva Lucas", codigo_externo="57819", created_by=self.user
        )
        tipo = DocumentType.objects.create(department=outro, codigo="ctps", nome="CTPS", ativo=True)
        escondido = self._doc(pasta, tipo, {"numero": "97760"})
        ids = self._ids(self._buscar(nome="jose"))
        self.assertNotIn(escondido.id, ids)
        self.assertIn(self.ctps1.id, ids)

    def test_sem_login_nega(self):
        self.client.force_authenticate(None)
        self.assertIn(self._buscar(tipo=self.ctps.id).status_code, (401, 403))


@override_settings(MEDIA_ROOT="/tmp/redged-test-media-busca")
class ConfirmarDadosTests(TestCase):
    setUp_base = archive_tests.DepartmentArchiveTests.setUp

    def setUp(self):
        self.setUp_base()
        self.rg, _ = DocumentType.objects.get_or_create(
            department=self.dp, codigo="rg", defaults={"nome": "RG", "ativo": True, "ordem": 20}
        )
        self.doc = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.ctps,
            titulo="CTPS",
            arquivo="redged-teste/departamento-pessoal/57819/ctps.pdf",
            status=DepartmentDocument.Verificacao.VERIFICADO,
            created_by=self.user,
        )
        self.url = "/api/documentos-departamento/%s/confirmar-dados/" % self.doc.id

    def test_esquemas_lista_ctps_com_campos_pesquisaveis(self):
        response = self.client.get("/api/documentos-departamento/esquemas/")
        self.assertEqual(response.status_code, 200)
        ctps = next(item for item in response.data["esquemas"] if item["codigo"] == "ctps")
        numero = next(campo for campo in ctps["campos"] if campo["chave"] == "numero")
        self.assertTrue(numero["pesquisavel"])

    def test_confirmar_normaliza_registra_quem_e_confere_com_prontuario(self):
        response = self.client.post(
            self.url,
            {"campos": {"numero": "97.760", "serie": "132", "uf_serie": "rj", "nome": "José Silva Lucas"}},
            format="json",
        )
        self.assertEqual(response.status_code, 200, msg=response.data)
        self.assertEqual(response.data["dados_confirmados"]["numero"], "97760")
        self.assertEqual(response.data["dados_confirmados"]["uf_serie"], "RJ")
        self.assertIsNotNone(response.data["dados_confirmados_em"])
        self.assertEqual(response.data["dados_confirmados_por_nome"], "dp.user")
        self.assertEqual(response.data["conferencia"]["nome"]["status"], "confere")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.dados_confirmados_por_id, self.user.id)

    def test_dado_confirmado_passa_a_ser_pesquisavel(self):
        self.client.post(self.url, {"campos": {"numero": "97760"}}, format="json")
        achou = self.client.get(BUSCAR, {"tipo": self.ctps.id, "campo.numero": "97760"})
        self.assertEqual([row["id"] for row in achou.data["results"]], [self.doc.id])

    def test_valor_invalido_recusa_sem_gravar(self):
        response = self.client.post(
            self.url, {"campos": {"numero": "97760", "cpf": "123"}}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("cpf", response.data["campos"])
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.dados_confirmados, {})

    def test_tudo_vazio_limpa_a_confirmacao(self):
        self.client.post(self.url, {"campos": {"numero": "97760"}}, format="json")
        response = self.client.post(self.url, {"campos": {"numero": ""}}, format="json")
        self.assertEqual(response.status_code, 200)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.dados_confirmados, {})
        self.assertIsNone(self.doc.dados_confirmados_em)
        self.assertIsNone(self.doc.dados_confirmados_por_id)

    def test_tipo_sem_ficha_recusa(self):
        outro = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.rg,
            titulo="RG",
            arquivo="redged-teste/departamento-pessoal/57819/rg.pdf",
            status=DepartmentDocument.Verificacao.VERIFICADO,
            created_by=self.user,
        )
        response = self.client.post(
            "/api/documentos-departamento/%s/confirmar-dados/" % outro.id,
            {"campos": {"numero": "1"}},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_campos_ausentes_recusa(self):
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)
