from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APIClient, APITestCase

from core.models import Caixa, Department, DepartmentMembership, GroupModulePermission
from core.module_permissions import SEED_BY_GROUP, set_department_group_matrix

User = get_user_model()


class CaixaDepartmentScopeTests(APITestCase):
    def setUp(self):
        self.operacional, _ = Department.objects.get_or_create(
            slug="operacional",
            defaults={"nome": "Operacional", "pode_guia": True, "ativo": True},
        )
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.dig, _ = Group.objects.get_or_create(name="Digitalizadores")
        GroupModulePermission.objects.update_or_create(
            group=self.dig,
            module="caixas",
            defaults={"can_read": True, "can_write": False, "can_execute": False},
        )
        self.operacional_user = User.objects.create_user("op.caixa", password="x")
        self.operacional_user.groups.add(self.dig)
        DepartmentMembership.objects.create(
            user=self.operacional_user, department=self.operacional, papel="gestor"
        )
        self.dp_user = User.objects.create_user("dp.caixa", password="x")
        self.dp_user.groups.add(self.dig)
        DepartmentMembership.objects.create(
            user=self.dp_user, department=self.dp, papel="gestor"
        )
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["caixas"] = {"can_read": True, "can_write": True, "can_execute": False}
        matrix["lotes"] = {"can_read": True, "can_write": True, "can_execute": True}
        set_department_group_matrix(self.dp.id, self.dig, matrix)
        Caixa.objects.create(
            caixa="CAIXA-OPER",
            localidade="BARRA",
            department=self.operacional,
        )
        self.client = APIClient()

    def test_dp_does_not_see_operacional_caixas(self):
        self.client.force_authenticate(self.dp_user)
        response = self.client.get("/api/caixas/?page=1&page_size=50")
        self.assertEqual(response.status_code, 200)
        results = response.data.get("results", response.data)
        codes = [row.get("caixa") for row in results]
        self.assertNotIn("CAIXA-OPER", codes)
        self.assertEqual(len(codes), 0)

    def test_dp_creates_caixa_in_own_department(self):
        self.client.force_authenticate(self.dp_user)
        response = self.client.post(
            "/api/caixas/",
            {"caixa": "DP-001", "localidade": "RH", "department": self.dp.id},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["department"], self.dp.id)
        self.client.force_authenticate(self.operacional_user)
        op_list = self.client.get("/api/caixas/?page=1&page_size=50")
        op_codes = [row["caixa"] for row in op_list.data["results"]]
        self.assertIn("CAIXA-OPER", op_codes)
        self.assertNotIn("DP-001", op_codes)