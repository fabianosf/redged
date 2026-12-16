"""Testes da API de pendencias documentais do DP."""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import (
    Department,
    DepartmentDocument,
    DepartmentGroupModulePermission,
    DepartmentMembership,
    DocumentType,
    GroupModulePermission,
    SubjectFolder,
)


User = get_user_model()


class PendenciasDocumentaisTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.user = User.objects.create_user("pend.user", password="x")
        group, _ = Group.objects.get_or_create(name="Digitalizadores")
        self.user.groups.add(group)
        GroupModulePermission.objects.update_or_create(
            group=group,
            module="acervo",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        DepartmentGroupModulePermission.objects.update_or_create(
            department=self.dp,
            group=group,
            module="acervo",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        DepartmentMembership.objects.create(
            user=self.user, department=self.dp, papel="gestor"
        )
        self.client.force_authenticate(self.user)

        self.ctps, _ = DocumentType.objects.update_or_create(
            department=self.dp,
            codigo="ctps",
            defaults={
                "nome": "CTPS",
                "ativo": True,
                "obrigatorio": True,
                "ordem": 10,
            },
        )
        self.aso, _ = DocumentType.objects.update_or_create(
            department=self.dp,
            codigo="aso",
            defaults={
                "nome": "ASO Periódico",
                "ativo": True,
                "obrigatorio": True,
                "ordem": 15,
            },
        )
        self.folder = SubjectFolder.objects.create(
            department=self.dp,
            nome="Carlos E. Silva",
            codigo_externo="004812",
            empresa="T. Redentor",
            situacao="ativo",
            created_by=self.user,
        )

    def test_incompleto_quando_falta_tipo_obrigatorio(self):
        response = self.client.get(
            f"/api/pendencias-documentais/?department={self.dp.id}"
        )
        self.assertEqual(response.status_code, 200)
        results = response.data["results"]
        self.assertTrue(any(r["gravidade"] == "incompleto" for r in results))
        self.assertGreaterEqual(response.data["counts"]["incompleto"], 1)
        self.assertTrue(
            any(
                r["document_type_codigo"] == "aso" and r["acao_sugerida"] == "novo_arquivo"
                for r in results
            )
        )

    def test_critico_e_vencendo_por_validade(self):
        hoje = date.today()
        DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.aso,
            titulo="ASO",
            data_validade=hoje - timedelta(days=2),
            created_by=self.user,
        )
        DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.ctps,
            titulo="CTPS",
            data_validade=hoje + timedelta(days=10),
            created_by=self.user,
        )
        response = self.client.get(
            f"/api/pendencias-documentais/?department={self.dp.id}"
        )
        self.assertEqual(response.status_code, 200)
        gravidades = {r["gravidade"] for r in response.data["results"]}
        self.assertIn("critico", gravidades)
        self.assertIn("vencendo", gravidades)
        crit = self.client.get(
            f"/api/pendencias-documentais/?department={self.dp.id}&status=critico"
        )
        self.assertTrue(all(r["gravidade"] == "critico" for r in crit.data["results"]))
        self.assertGreaterEqual(crit.data["counts"]["critico"], 1)

    def test_patch_validade_documento(self):
        doc = DepartmentDocument.objects.create(
            department=self.dp,
            folder=self.folder,
            document_type=self.aso,
            titulo="ASO",
            data_validade=date.today() - timedelta(days=1),
            created_by=self.user,
        )
        nova = (date.today() + timedelta(days=180)).isoformat()
        response = self.client.patch(
            f"/api/documentos-departamento/{doc.id}/",
            {"data_validade": nova},
            format="json",
        )
        self.assertEqual(response.status_code, 200, msg=response.data)
        doc.refresh_from_db()
        self.assertEqual(doc.data_validade.isoformat(), nova)
