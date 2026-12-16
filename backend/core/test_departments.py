import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .departments import user_can, user_can_guia
from .models import (
    AccessLog,
    Department,
    DepartmentMembership,
    Lote,
    LoteDeGuia,
    ScanDocument,
)

User = get_user_model()


class DepartmentTestCase(TestCase):
    def setUp(self):
        wasabi_env = patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "0"})
        wasabi_env.start()
        self.addCleanup(wasabi_env.stop)
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        override = override_settings(MEDIA_ROOT=Path(self.tempdir.name))
        override.enable()
        self.addCleanup(override.disable)

        self.operacional = Department.objects.get(slug="operacional")
        self.juridico = Department.objects.get(slug="juridico")
        self.rh = Department.objects.get(slug="rh")
        self.admin = User.objects.create_user(username="admin", password="x")
        Group.objects.get_or_create(name="Administradores")[0].user_set.add(self.admin)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def member(self, username, department, papel):
        user = User.objects.create_user(username=username, password="x")
        DepartmentMembership.objects.create(
            user=user, department=department, papel=papel
        )
        return user

    def pdf(self, name="doc.pdf"):
        return SimpleUploadedFile(name, b"%PDF-1.4\nteste", content_type="application/pdf")


class SeedTests(DepartmentTestCase):
    def test_initial_departments_exist_and_only_operacional_handles_guides(self):
        slugs = set(Department.objects.values_list("slug", flat=True))
        self.assertEqual(
            slugs,
            {"ti", "juridico", "saude", "contabil", "operacional", "rh", "diretoria"},
        )
        self.assertEqual(
            list(Department.objects.filter(pode_guia=True).values_list("slug", flat=True)),
            ["operacional"],
        )


class RoleMatrixTests(DepartmentTestCase):
    def test_roles_map_to_actions(self):
        leitor = self.member("leitor", self.juridico, "leitor")
        editor = self.member("editor", self.juridico, "editor")
        gestor = self.member("gestor", self.juridico, "gestor")
        for user, allowed in (
            (leitor, {"ler"}),
            (editor, {"ler", "criar", "editar"}),
            (gestor, {"ler", "criar", "editar", "apagar"}),
        ):
            for acao in ("ler", "criar", "editar", "apagar"):
                self.assertEqual(
                    user_can(user, acao, self.juridico), acao in allowed, (user, acao)
                )
            self.assertFalse(user_can(user, "ler", self.rh))

    def test_admin_can_everything_and_guides_need_pode_guia(self):
        gestor = self.member("gestor", self.juridico, "gestor")
        self.assertTrue(user_can(self.admin, "apagar", self.rh))
        self.assertFalse(user_can(gestor, "criar", self.juridico, Lote.Tipo.GUIA_1))
        self.assertFalse(user_can_guia(gestor, "ler"))
        op = self.member("op", self.operacional, "editor")
        self.assertTrue(user_can(op, "criar", self.operacional, Lote.Tipo.GUIA_1))
        self.assertTrue(user_can_guia(op, "criar"))
        self.assertFalse(user_can_guia(op, "apagar"))

    def test_archived_department_is_read_only(self):
        gestor = self.member("gestor", self.rh, "gestor")
        self.rh.ativo = False
        self.rh.save()
        self.assertTrue(user_can(gestor, "ler", self.rh))
        self.assertFalse(user_can(gestor, "criar", self.rh))

    def test_legacy_groups_fall_back_to_operacional(self):
        digitalizador = User.objects.create_user(username="dig", password="x")
        Group.objects.create(name="Digitalizadores").user_set.add(digitalizador)
        consulta = User.objects.create_user(username="cons", password="x")
        Group.objects.create(name="Somente Consulta").user_set.add(consulta)
        self.assertTrue(user_can(digitalizador, "apagar", self.operacional))
        self.assertTrue(user_can(consulta, "ler", self.operacional))
        self.assertFalse(user_can(consulta, "criar", self.operacional))
        self.assertFalse(user_can(digitalizador, "ler", self.juridico))

    def test_user_without_roles_has_no_api_access(self):
        user = User.objects.create_user(username="sem", password="x")
        client = self.client_for(user)
        self.assertEqual(client.get("/api/lotes/").status_code, 403)


class LoteScopeTests(DepartmentTestCase):
    def setUp(self):
        super().setUp()
        self.lote_jur = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO,
            nome_do_lote="Contratos",
            department=self.juridico,
        )
        self.lote_rh = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO, nome_do_lote="Folha", department=self.rh
        )
        self.lote_op = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1,
            nome_do_lote="Guias",
            department=self.operacional,
        )
        self.lote_antigo = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Antigo"
        )

    def names(self, response):
        return {item["nome_do_lote"] for item in response.json()}

    def test_each_user_sees_only_own_department(self):
        user = self.member("ana", self.juridico, "leitor")
        response = self.client_for(user).get("/api/lotes/")
        self.assertEqual(self.names(response), {"Contratos"})
        self.assertEqual(
            self.client_for(user).get("/api/lotes/%s/" % self.lote_rh.id).status_code,
            404,
        )

    def test_operacional_user_sees_legacy_lotes_and_guides(self):
        user = self.member("op", self.operacional, "leitor")
        response = self.client_for(user).get("/api/lotes/")
        self.assertEqual(self.names(response), {"Guias", "Antigo"})

    def test_admin_sees_everything(self):
        response = self.client_for(self.admin).get("/api/lotes/")
        self.assertEqual(len(response.json()), 4)

    def test_department_filter(self):
        response = self.client_for(self.admin).get(
            "/api/lotes/?department=%s" % self.rh.id
        )
        self.assertEqual(self.names(response), {"Folha"})

    def test_reader_cannot_create_or_delete_but_editor_can_create(self):
        reader = self.member("leitor", self.juridico, "leitor")
        editor = self.member("editor", self.juridico, "editor")
        payload = {
            "tipo_de_lote": "Documento",
            "nome_do_lote": "Novo",
            "department": self.juridico.id,
        }
        self.assertEqual(self.client_for(reader).post("/api/lotes/", payload).status_code, 403)
        created = self.client_for(editor).post("/api/lotes/", payload)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()["department"], self.juridico.id)
        self.assertEqual(
            self.client_for(editor).delete("/api/lotes/%s/" % created.json()["id"]).status_code,
            403,
        )

    def test_default_department_is_used_when_user_has_only_one(self):
        editor = self.member("editor", self.rh, "editor")
        created = self.client_for(editor).post(
            "/api/lotes/", {"tipo_de_lote": "Documento", "nome_do_lote": "Sem dept"}
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()["department"], self.rh.id)

    def test_cannot_create_lote_in_foreign_department(self):
        editor = self.member("editor", self.juridico, "editor")
        response = self.client_for(editor).post(
            "/api/lotes/",
            {
                "tipo_de_lote": "Documento",
                "nome_do_lote": "X",
                "department": self.rh.id,
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_guide_lote_outside_operacional_is_denied_in_portuguese(self):
        gestor = self.member("gestor", self.juridico, "gestor")
        response = self.client_for(gestor).post(
            "/api/lotes/",
            {
                "tipo_de_lote": "Guia_1",
                "nome_do_lote": "Guias",
                "department": self.juridico.id,
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("Operacional", response.json()["detail"])

    def test_guide_tables_hidden_from_other_departments(self):
        LoteDeGuia.objects.create(guia="4700", lote=self.lote_op)
        gestor = self.member("gestor", self.juridico, "gestor")
        client = self.client_for(gestor)
        self.assertEqual(client.get("/api/guias-do-lote/").json(), [])
        self.assertEqual(client.get("/api/guias/").json()["results"], [])
        self.assertEqual(client.get("/api/relatorios/guias.csv").status_code, 403)
        self.assertEqual(
            self.client_for(self.admin).get("/api/guias-do-lote/").json()[0]["guia"],
            "4700",
        )

    def test_changing_department_requires_permission_on_target(self):
        editor = self.member("editor", self.juridico, "editor")
        response = self.client_for(editor).patch(
            "/api/lotes/%s/" % self.lote_jur.id, {"department": self.rh.id}
        )
        self.assertEqual(response.status_code, 403)


class DocumentAccessTests(DepartmentTestCase):
    def setUp(self):
        super().setUp()
        self.lote_jur = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO,
            nome_do_lote="Contratos",
            department=self.juridico,
        )
        self.lote_op = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1,
            nome_do_lote="Guias",
            department=self.operacional,
        )

    def upload(self, user, lote):
        with patch(
            "core.views.extract_document_data", return_value=("Texto", "", "")
        ):
            return self.client_for(user).post(
                "/api/documentos/",
                {"lote": lote.id, "arquivo": self.pdf()},
                format="multipart",
            )

    def test_editor_uploads_to_own_department_only(self):
        editor = self.member("editor", self.juridico, "editor")
        self.assertEqual(self.upload(editor, self.lote_jur).status_code, 201)
        self.assertEqual(self.upload(editor, self.lote_op).status_code, 403)

    def test_reader_cannot_upload(self):
        reader = self.member("leitor", self.juridico, "leitor")
        self.assertEqual(self.upload(reader, self.lote_jur).status_code, 403)

    def test_pdf_delivery_is_scoped_by_department(self):
        document = ScanDocument.objects.create(lote=self.lote_op, nome_original="g.pdf")
        document.arquivo.save("g.pdf", self.pdf(), save=True)
        outsider = self.member("jur", self.juridico, "gestor")
        denied = self.client_for(outsider).get("/api/documentos/%s/arquivo/" % document.id)
        self.assertEqual(denied.status_code, 404)

        operador = self.member("op", self.operacional, "leitor")
        allowed = self.client_for(operador).get(
            "/api/documentos/%s/arquivo/" % document.id
        )
        self.assertEqual(allowed.status_code, 200)
        allowed.close()

    def test_pdf_delivery_blocked_for_guide_when_department_loses_pode_guia(self):
        document = ScanDocument.objects.create(lote=self.lote_op, nome_original="g.pdf")
        document.arquivo.save("g.pdf", self.pdf(), save=True)
        operador = self.member("op", self.operacional, "gestor")
        self.operacional.pode_guia = False
        self.operacional.save()
        response = self.client_for(operador).get(
            "/api/documentos/%s/arquivo/" % document.id
        )
        self.assertIn(response.status_code, (403, 404))
        admin_response = self.client_for(self.admin).get(
            "/api/documentos/%s/arquivo/" % document.id
        )
        self.assertEqual(admin_response.status_code, 200)
        admin_response.close()

    def test_scan_endpoints_check_department(self):
        editor = self.member("editor", self.juridico, "editor")
        response = self.client_for(editor).post(
            "/api/lotes/%s/digitalizar/" % self.lote_op.id
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.client_for(editor)
            .post("/api/lotes/%s/processar-lote/" % self.lote_op.id)
            .status_code,
            403,
        )

    def test_documents_listing_is_scoped(self):
        ScanDocument.objects.create(lote=self.lote_op, nome_original="g.pdf")
        ScanDocument.objects.create(lote=self.lote_jur, nome_original="c.pdf")
        user = self.member("jur", self.juridico, "leitor")
        names = [d["nome_original"] for d in self.client_for(user).get("/api/documentos/").json()]
        self.assertEqual(names, ["c.pdf"])


class DepartmentAdminApiTests(DepartmentTestCase):
    def test_only_admin_can_write_departments(self):
        user = self.member("gestor", self.juridico, "gestor")
        client = self.client_for(user)
        self.assertEqual(client.post("/api/departments/", {"nome": "Novo"}).status_code, 403)
        self.assertEqual(
            client.patch("/api/departments/%s/" % self.juridico.id, {"nome": "X"}).status_code,
            403,
        )
        self.assertEqual(client.delete("/api/departments/%s/" % self.juridico.id).status_code, 403)

    def test_non_admin_lists_only_own_departments(self):
        user = self.member("jur", self.juridico, "leitor")
        names = [d["nome"] for d in self.client_for(user).get("/api/departments/").json()]
        self.assertEqual(names, ["Juridico"])
        self.assertEqual(
            len(self.client_for(self.admin).get("/api/departments/").json()), 7
        )

    def test_admin_creates_updates_and_logs(self):
        client = self.client_for(self.admin)
        created = client.post("/api/departments/", {"nome": "Compras"})
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()["slug"], "compras")
        self.assertFalse(created.json()["pode_guia"])
        updated = client.patch(
            "/api/departments/%s/" % created.json()["id"], {"nome": "Suprimentos"}
        )
        self.assertEqual(updated.json()["nome"], "Suprimentos")
        duplicate = client.post("/api/departments/", {"nome": "suprimentos"})
        self.assertEqual(duplicate.status_code, 400)
        actions = list(AccessLog.objects.values_list("action", flat=True))
        self.assertIn("departamento.criado", actions)
        self.assertIn("departamento.atualizado", actions)

    def test_delete_empty_removes_and_used_archives(self):
        client = self.client_for(self.admin)
        empty = client.post("/api/departments/", {"nome": "Vazio"}).json()
        self.assertEqual(client.delete("/api/departments/%s/" % empty["id"]).status_code, 204)
        self.assertFalse(Department.objects.filter(pk=empty["id"]).exists())

        Lote.objects.create(
            tipo_de_lote=Lote.Tipo.DOCUMENTO, nome_do_lote="L", department=self.rh
        )
        response = client.delete("/api/departments/%s/" % self.rh.id)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["arquivado"])
        self.rh.refresh_from_db()
        self.assertFalse(self.rh.ativo)

    def test_membership_crud_is_admin_only_and_unique(self):
        user = User.objects.create_user(username="maria", password="x")
        admin_client = self.client_for(self.admin)
        payload = {"user": user.id, "department": self.rh.id, "papel": "editor"}
        created = admin_client.post("/api/department-memberships/", payload)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(
            admin_client.post("/api/department-memberships/", payload).status_code, 400
        )
        updated = admin_client.patch(
            "/api/department-memberships/%s/" % created.json()["id"], {"papel": "gestor"}
        )
        self.assertEqual(updated.json()["papel"], "gestor")
        self.assertEqual(
            self.client_for(user).get("/api/department-memberships/").status_code, 403
        )
        listing = admin_client.get("/api/department-memberships/?department=%s" % self.rh.id)
        self.assertEqual(len(listing.json()), 1)
        removed = admin_client.delete("/api/department-memberships/%s/" % created.json()["id"])
        self.assertEqual(removed.status_code, 204)
        self.assertIn(
            "vinculo.removido", AccessLog.objects.values_list("action", flat=True)
        )

    def test_user_without_membership_loses_access_after_removal(self):
        user = self.member("maria", self.rh, "editor")
        self.assertEqual(self.client_for(user).get("/api/lotes/").status_code, 200)
        DepartmentMembership.objects.filter(user=user).delete()
        self.assertEqual(self.client_for(user).get("/api/lotes/").status_code, 403)

    def test_me_departments_payload(self):
        user = self.member("maria", self.rh, "editor")
        data = self.client_for(user).get("/api/me/departments/").json()
        self.assertFalse(data["is_admin"])
        self.assertFalse(data["pode_guia"])
        self.assertEqual(data["departments"][0]["papel"], "editor")
        self.assertEqual(data["departments"][0]["acoes"], ["ler", "criar", "editar"])
        self.assertEqual(data["membership_slugs"], ["rh"])
        self.assertTrue(data["departments"][0]["vinculado"])
        admin_data = self.client_for(self.admin).get("/api/me/departments/").json()
        self.assertTrue(admin_data["is_admin"])
        self.assertGreaterEqual(len(admin_data["departments"]), 7)
        # Admin sem membership: ve todos, mas membership_slugs vazio (menu por setor).
        self.assertEqual(admin_data["membership_slugs"], [])
        self.assertTrue(all(row["vinculado"] is False for row in admin_data["departments"]))

    def test_admin_membership_slugs_reflect_vinculo(self):
        DepartmentMembership.objects.create(
            user=self.admin, department=self.operacional, papel="gestor"
        )
        admin_data = self.client_for(self.admin).get("/api/me/departments/").json()
        self.assertEqual(admin_data["membership_slugs"], ["operacional"])
        by_slug = {row["slug"]: row for row in admin_data["departments"]}
        self.assertTrue(by_slug["operacional"]["vinculado"])
        dp = by_slug.get("departamento-pessoal") or by_slug.get("rh")
        self.assertIsNotNone(dp)
        self.assertFalse(dp["vinculado"])

    def test_users_endpoint_shows_departments(self):
        self.member("maria", self.rh, "editor")
        rows = self.client_for(self.admin).get("/api/usuarios/").json()
        maria = next(row for row in rows if row["username"] == "maria")
        self.assertEqual(maria["departamentos"][0]["nome"], "RH")
