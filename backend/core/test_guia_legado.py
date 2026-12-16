from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from core.guide_files import GuideFileNotFound, load_guia_legado_file
from core.models import Caixa, Guia, GuiaLegado, GroupModulePermission
from core.module_permissions import seed_default_group_permissions


class GuiaLegadoFileTests(TestCase):
    def test_requires_arquivo(self):
        with self.assertRaises(GuideFileNotFound):
            load_guia_legado_file(SimpleNamespace(guia="1", arquivo=""))

    @patch("core.guide_files.wasabi_storage.is_wasabi_configured", return_value=True)
    @patch(
        "core.guide_files.wasabi_storage.download_object",
        return_value=b"%PDF-1.4 legado",
    )
    def test_reads_wasabi_legado_only(self, download, _configured):
        loaded = load_guia_legado_file(
            SimpleNamespace(guia="841877", arquivo="guia-0-005gJ.pdf")
        )
        self.assertEqual(loaded.source, "wasabi")
        self.assertTrue(loaded.data.startswith(b"%PDF"))
        download.assert_called()


class GuiaLegadoApiTests(TestCase):
    def setUp(self):
        seed_default_group_permissions()
        user_model = get_user_model()
        self.user = user_model.objects.create_user("legado.user", password="x")
        group = Group.objects.get(name="Somente Consulta")
        self.user.groups.add(group)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.row = GuiaLegado.objects.create(
            guia="841877",
            empresa="VIAÃ‡ÃƒO REDENTOR",
            caixa="04281",
            arquivo="guia-0-005gJ.pdf",
            ano=2009,
        )

    def test_list_and_search(self):
        response = self.client.get("/api/guias-legado/?q=841877")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["guia"], "841877")

    @patch("core.views.load_guia_legado_file")
    def test_pdf_endpoint(self, load_file):
        load_file.return_value = SimpleNamespace(
            data=b"%PDF-1.4",
            content_type="application/pdf",
            source="wasabi",
        )
        response = self.client.get("/api/guias-legado/%s/pdf/" % self.row.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-RedGED-Origem"], "wasabi")
        self.assertEqual(response.content[:4], b"%PDF")


class GuiaBuscaUnificadaTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin = user_model.objects.create_superuser("busca.admin", password="x")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.guia = Guia.objects.create(
            guia="100", arquivo="guias/100.pdf", data_guia="2026-11-04", linha="600"
        )
        GuiaLegado.objects.create(guia="100", arquivo="legado/100.pdf", data_viagem="2026-11-04")
        self.legado = GuiaLegado.objects.create(
            guia="200", arquivo="legado/200.pdf", data_viagem="2026-11-04"
        )

    def test_requires_guia_or_period(self):
        self.assertEqual(self.client.get("/api/guias/buscar/").status_code, 400)

    def test_buscar_guia_parcial_istartswith(self):
        Guia.objects.create(
            guia="1326312268",
            arquivo="guias/parcial.pdf",
            data_guia="2026-11-10",
        )
        response = self.client.get("/api/guias/buscar/?guia=132631")
        self.assertEqual(response.status_code, 200)
        codes = {item["guia"] for item in response.data["results"]}
        self.assertIn("1326312268", codes)

    def test_buscar_ignores_definitive_guia_without_number(self):
        Guia.objects.create(guia="", arquivo="sem-numero.pdf", data_guia="2026-11-04")
        Guia.objects.create(guia="   ", data_guia="2026-11-04")
        Guia.objects.create(guia="555", data_guia="2026-11-04")
        response = self.client.get("/api/guias/buscar/?data_inicial=2026-11-04")
        self.assertEqual(response.status_code, 200)
        codes = {item["guia"] for item in response.data["results"]}
        self.assertIn("100", codes)
        self.assertIn("200", codes)
        self.assertIn("555", codes)
        self.assertNotIn("", codes)

    def test_one_row_per_guia_prefers_guia(self):
        response = self.client.get("/api/guias/buscar/?data_inicial=2026-11-04")
        self.assertEqual(response.status_code, 200)
        by_code = {item["guia"]: item for item in response.data["results"]}
        self.assertEqual(len(response.data["results"]), 2)
        self.assertEqual(by_code["100"]["situacao"], "digitalizada")
        self.assertEqual(by_code["100"]["guia_id"], self.guia.id)
        self.assertIsNotNone(by_code["100"]["legado_id"])
        self.assertEqual(by_code["200"]["situacao"], "legado")
        self.assertIsNone(by_code["200"]["guia_id"])

    def test_busca_filtros_avancados(self):
        caixa = Caixa.objects.create(caixa="15001", localidade="x", prateleira="y")
        Guia.objects.create(
            guia="300",
            arquivo="guia-3.pdf",
            data_guia="2024-05-10",
            matricula_motorista="076521",
            nome_motorista="JOSE",
            caixa=caixa,
        )
        base = "/api/guias/buscar/"
        for query in ("matricula=76521", "caixa=15001", "ano=2024&arquivo=guia-3", "carro=&matricula=076521"):
            response = self.client.get(base + "?" + query)
            self.assertEqual(response.status_code, 200, query)
            self.assertEqual([item["guia"] for item in response.data["results"]], ["300"], query)
        self.assertEqual(self.client.get(base + "?motorista=JOSE").status_code, 400)
        self.assertEqual(self.client.get(base + "?arquivo=guia-3").status_code, 400)
        self.assertEqual(self.client.get(base + "?ano=24").status_code, 400)

    def test_busca_caixa_existente_e_inexistente(self):
        GuiaLegado.objects.create(guia="arq-1", caixa="04281", ano=2009, arquivo="arq-1.pdf")
        base = "/api/guias/buscar/"
        # Aceita a caixa com ou sem zero a esquerda.
        for number in ("04281", "4281"):
            response = self.client.get(base + "?caixa=" + number)
            self.assertEqual(response.status_code, 200, number)
            self.assertEqual([item["guia"] for item in response.data["results"]], ["arq-1"], number)
            self.assertNotIn("aviso", response.data)
        response = self.client.get(base + "?caixa=99999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"], [])
        self.assertEqual(response.data["aviso"], "A caixa 99999 nao existe.")
        # Caixa cadastrada, mas sem guias: nao e erro.
        Caixa.objects.create(caixa="11111", localidade="x", prateleira="y")
        response = self.client.get(base + "?caixa=11111")
        self.assertEqual(response.data["results"], [])
        self.assertNotIn("aviso", response.data)

    def test_caixas_lista_completa_e_paginada(self):
        Caixa.objects.create(caixa="", localidade="x", prateleira="1")
        Caixa.objects.create(caixa="02", localidade="b", prateleira="2")
        Caixa.objects.create(caixa="01", localidade="a", prateleira="1")
        # Sem ?page= devolve a lista completa (usada pelos seletores).
        self.assertIsInstance(self.client.get("/api/caixas/").data, list)
        page = self.client.get("/api/caixas/?page=1")
        self.assertEqual(page.data["count"], 3)
        self.assertEqual([item["caixa"] for item in page.data["results"]], ["01", "02", ""])
        self.assertEqual(self.client.get("/api/caixas/?page=1&q=02").data["count"], 1)

    def test_busca_livre_e_paginacao(self):
        for index in range(7):
            GuiaLegado.objects.create(
                guia="arq-%s" % index,
                caixa="04281",
                ano=2009,
                arquivo="ficha-%s.pdf" % index,
            )
        base = "/api/guias/buscar/"
        # Busca livre sozinha vale e procura em todos os campos do legado.
        response = self.client.get(base + "?q=ficha")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total"], 7)
        self.assertTrue(response.data["parcial"])
        # Combinada com uma ancora procura em todos os campos tambem na guia.
        response = self.client.get(base + "?q=ficha&caixa=04281")
        self.assertFalse(response.data["parcial"])
        page1 = self.client.get(base + "?caixa=04281&page_size=3&page=1")
        page3 = self.client.get(base + "?caixa=04281&page_size=3&page=3")
        self.assertEqual((page1.data["total"], page1.data["pages"]), (7, 3))
        self.assertEqual(len(page1.data["results"]), 3)
        self.assertEqual(len(page3.data["results"]), 1)
        ids = {item["id"] for page in (page1, page3) for item in page.data["results"]}
        self.assertEqual(len(ids), 4)
        self.assertEqual(self.client.get(base + "?q=ficha&page=0").status_code, 400)

    def test_busca_mostra_marcacoes_da_caixa(self):
        Caixa.objects.create(caixa="04281", localidade="x", prateleira="y", obsoleto=True)
        caixa_guia = Caixa.objects.create(caixa="15001", localidade="x", prateleira="y", legado=True)
        Guia.objects.create(guia="400", arquivo="g.pdf", data_guia="2024-01-02", caixa=caixa_guia)
        GuiaLegado.objects.create(guia="arq-9", caixa="4281", ano=2009, arquivo="a.pdf")
        base = "/api/guias/buscar/"
        # Caixa do cadastro casa com a do legado com ou sem zero a esquerda.
        legado = self.client.get(base + "?caixa=04281").data["results"][0]
        self.assertTrue(legado["caixa_obsoleta"])
        self.assertFalse(legado["caixa_legado"])
        guia = self.client.get(base + "?guia=400").data["results"][0]
        self.assertTrue(guia["caixa_legado"])
        self.assertFalse(guia["caixa_obsoleta"])
        # Marcacoes podem ser editadas pela API de Caixas.
        response = self.client.patch(
            "/api/caixas/%s/" % caixa_guia.id, {"obsoleto": True}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get(base + "?guia=400").data["results"][0]["caixa_obsoleta"])

    def test_caixas_marcar_em_lote_exclusivo(self):
        first = Caixa.objects.create(caixa="01", localidade="a", prateleira="1")
        second = Caixa.objects.create(caixa="02", localidade="b", prateleira="2")
        url = "/api/caixas/marcar/"
        response = self.client.post(
            url,
            {"itens": [{"id": first.id, "legado": True}, {"id": second.id, "obsoleto": True}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["atualizadas"], 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.legado, first.obsoleto), (True, False))
        self.assertEqual((second.legado, second.obsoleto), (False, True))
        # Desmarcar tudo tambem vale.
        self.client.post(url, {"itens": [{"id": first.id}]}, format="json")
        first.refresh_from_db()
        self.assertEqual((first.legado, first.obsoleto), (False, False))
        # Os dois ao mesmo tempo, ou caixa inexistente, nao grava nada.
        both = self.client.post(
            url, {"itens": [{"id": first.id, "legado": True, "obsoleto": True}]}, format="json"
        )
        self.assertEqual(both.status_code, 400)
        missing = self.client.post(
            url,
            {"itens": [{"id": second.id, "legado": True}, {"id": 999999}]},
            format="json",
        )
        self.assertEqual(missing.status_code, 400)
        second.refresh_from_db()
        self.assertEqual((second.legado, second.obsoleto), (False, True))
        self.assertEqual(self.client.post(url, {"itens": []}, format="json").status_code, 400)
        patch = self.client.patch(
            "/api/caixas/%s/" % first.id, {"legado": True, "obsoleto": True}, format="json"
        )
        self.assertEqual(patch.status_code, 400)

    def test_caixas_excluir_em_lote(self):
        group = Group.objects.get(name="Somente Consulta")
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="caixas",
            defaults={"can_read": True, "can_write": True, "can_execute": False},
        )
        first = Caixa.objects.create(caixa="11", localidade="a", prateleira="1", legado=True)
        second = Caixa.objects.create(caixa="12", localidade="b", prateleira="2", obsoleto=True)
        kept = Caixa.objects.create(caixa="13", localidade="c", prateleira="3")
        url = "/api/caixas/excluir/"
        denied = APIClient()
        reader = get_user_model().objects.create_user("caixa.leitor", password="x")
        reader.groups.add(group)
        GroupModulePermission.objects.filter(group=group, module="caixas").update(can_write=False)
        denied.force_authenticate(reader)
        self.assertEqual(
            denied.post(url, {"ids": [first.id]}, format="json").status_code,
            403,
        )
        GroupModulePermission.objects.filter(group=group, module="caixas").update(can_write=True)
        missing = self.client.post(url, {"ids": [first.id, 999999]}, format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertTrue(Caixa.objects.filter(id=first.id).exists())
        self.assertEqual(self.client.post(url, {"ids": []}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"ids": [True]}, format="json").status_code, 400)
        response = self.client.post(url, {"ids": [first.id, second.id, first.id]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["excluidas"], 2)
        self.assertFalse(Caixa.objects.filter(id__in=[first.id, second.id]).exists())
        self.assertTrue(Caixa.objects.filter(id=kept.id).exists())

    def test_legado_advanced_filters(self):
        GuiaLegado.objects.create(
            guia="17_GUIAMINISTERIAL_04281_20091001",
            caixa="04281",
            ano=2009,
            arquivo="17_GUIAMINISTERIAL_04281_20091001.pdf",
        )
        base = "/api/guias-legado/"
        response = self.client.get(base + "?caixa=04281&ano=2009")
        self.assertEqual(response.data["count"], 1)
        response = self.client.get(base + "?arquivo=GUIAMINISTERIAL&caixa=99999")
        self.assertEqual(response.data["count"], 0)
        response = self.client.get(base + "?guia=200&data_inicial=2026-11-01&data_final=2026-11-30")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(self.client.get(base + "?guia=" + "9" * 101).status_code, 400)

    def test_legado_pdf_with_only_guias_module(self):
        seed_default_group_permissions()
        user = get_user_model().objects.create_user("so.guias", password="x")
        group = Group.objects.create(name="So Guias")
        user.groups.add(group)
        GroupModulePermission.objects.create(
            group=group, module="guias", can_read=True, can_write=False, can_execute=False
        )
        client = APIClient()
        client.force_authenticate(user)
        with patch("core.views.load_guia_legado_file") as load_file:
            load_file.return_value = SimpleNamespace(
                data=b"%PDF-1.4", content_type="application/pdf", source="wasabi"
            )
            response = client.get("/api/guias-legado/%s/pdf/" % self.legado.id)
        self.assertEqual(response.status_code, 200)


class GuiaAlterarCaixaBulkTests(TestCase):
    def setUp(self):
        seed_default_group_permissions()
        self.admin = get_user_model().objects.create_superuser("bulk.guias", password="x")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.caixa_a = Caixa.objects.create(caixa="15634", localidade="A")
        self.caixa_b = Caixa.objects.create(caixa="BRT01", localidade="B")
        self.g1 = Guia.objects.create(
            guia="1001",
            matricula_motorista="5252271",
            caixa=self.caixa_a,
        )
        self.g2 = Guia.objects.create(
            guia="1002",
            matricula_motorista="5252271",
            caixa=self.caixa_a,
        )
        self.legado = GuiaLegado.objects.create(
            guia="9001",
            matricula_motorista="5252271",
            caixa="15634",
        )

    def test_bulk_move_guia_and_legado(self):
        response = self.client.post(
            "/api/guias/alterar-caixa/",
            {
                "guia_ids": [self.g1.id, self.g2.id],
                "legado_ids": [self.legado.id],
                "caixa_id": self.caixa_b.id,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["atualizadas_guia"], 2)
        self.assertEqual(data["atualizadas_legado"], 1)
        self.assertEqual(data["caixa_nome"], "BRT01")
        self.g1.refresh_from_db()
        self.g2.refresh_from_db()
        self.legado.refresh_from_db()
        self.assertEqual(self.g1.caixa_id, self.caixa_b.id)
        self.assertEqual(self.g2.caixa_id, self.caixa_b.id)
        self.assertEqual(self.legado.caixa, "BRT01")

    def test_rejects_missing_selection(self):
        response = self.client.post(
            "/api/guias/alterar-caixa/",
            {"guia_ids": [], "legado_ids": [], "caixa_id": self.caixa_b.id},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_unknown_caixa(self):
        response = self.client.post(
            "/api/guias/alterar-caixa/",
            {"guia_ids": [self.g1.id], "legado_ids": [], "caixa_id": 999999},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_clear_caixa_on_guia(self):
        response = self.client.post(
            "/api/guias/alterar-caixa/",
            {"guia_ids": [self.g1.id], "legado_ids": [], "caixa_id": None},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.g1.refresh_from_db()
        self.assertIsNone(self.g1.caixa_id)
