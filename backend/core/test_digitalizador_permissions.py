from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import (
    Department,
    DepartmentGroupModulePermission,
    DepartmentMembership,
    GroupModulePermission,
    Lote,
    SubjectFolder,
)
from core.module_permissions import (
    SEED_BY_GROUP,
    effective_matrix,
    matrix_for_group,
    seed_departamento_pessoal_digitalizadores_matrix,
    user_can_module,
)


User = get_user_model()


class DigitalizadorPermissionProfileTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.group, _ = Group.objects.get_or_create(name="Digitalizadores")
        for module, flags in SEED_BY_GROUP["Digitalizadores"].items():
            GroupModulePermission.objects.update_or_create(
                group=self.group,
                module=module,
                defaults=flags,
            )
        self.operacional, _ = Department.objects.get_or_create(
            slug="operacional",
            defaults={"nome": "Operacional", "pode_guia": True, "ativo": True},
        )
        self.operacional.pode_guia = True
        self.operacional.ativo = True
        self.operacional.save(update_fields=["pode_guia", "ativo", "updated_at"])
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.dp.pode_guia = False
        self.dp.ativo = True
        self.dp.save(update_fields=["pode_guia", "ativo", "updated_at"])

    def _user(self, username, department, papel="gestor"):
        user = User.objects.create_user(username, password="x")
        user.groups.add(self.group)
        DepartmentMembership.objects.create(
            user=user, department=department, papel=papel
        )
        return user

    def test_seed_caixas_read_only(self):
        matrix = SEED_BY_GROUP["Digitalizadores"]
        self.assertTrue(matrix["caixas"]["can_read"])
        self.assertFalse(matrix["caixas"]["can_write"])
        self.assertFalse(matrix["caixas"]["can_execute"])
        self.assertTrue(matrix["guias_legado"]["can_read"])
        self.assertFalse(matrix["guias_legado"]["can_write"])

    def test_matrix_for_group_matches_seed(self):
        stored = matrix_for_group(self.group)
        self.assertTrue(stored["digitalizacao"]["can_execute"])
        self.assertTrue(stored["relatorios"]["can_read"])
        self.assertFalse(stored["relatorios"]["can_write"])
        self.assertFalse(stored["admin"]["can_read"])
        self.assertFalse(stored["caixas"]["can_write"])

    def test_operacional_can_buscar_guias(self):
        user = self._user("dig.op", self.operacional)
        self.client.force_authenticate(user)
        response = self.client.get("/api/guias/buscar/", {"guia": "12345678"})
        # 200 (lista) ou 400 (filtro incompleto) — nao 403 de departamento
        self.assertNotEqual(response.status_code, 403)

    def test_dp_cannot_buscar_guias(self):
        user = self._user("dig.dp", self.dp)
        self.client.force_authenticate(user)
        response = self.client.get("/api/guias/buscar/", {"guia": "12345678"})
        self.assertEqual(response.status_code, 403)

    def test_dp_can_list_pastas_and_create_documento_lote(self):
        user = self._user("dig.dp2", self.dp)
        SubjectFolder.objects.create(
            department=self.dp, nome="Jose Silva Lucas", created_by=user
        )
        # Digitalizacao cria lotes via /api/lotes/; a matriz DP precisa de write em lotes.
        DepartmentGroupModulePermission.objects.update_or_create(
            department=self.dp,
            group=self.group,
            module="lotes",
            defaults={"can_read": True, "can_write": True, "can_execute": True},
        )
        self.client.force_authenticate(user)
        folders = self.client.get("/api/pastas/?department=%s" % self.dp.id)
        self.assertEqual(folders.status_code, 200)
        payload = folders.data if isinstance(folders.data, list) else folders.data.get("results", [])
        self.assertTrue(any(row["nome"] == "Jose Silva Lucas" for row in payload))
        # Novo formato: results + counts do prontuario.
        if isinstance(folders.data, dict):
            self.assertIn("counts", folders.data)

        created = self.client.post(
            "/api/lotes/",
            {
                "tipo_de_lote": "Documento",
                "nome_do_lote": "Lote DP",
                "department": self.dp.id,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["tipo_de_lote"], Lote.Tipo.DOCUMENTO)

    def test_me_departments_pode_ver_guia_flags(self):
        op = self._user("dig.flags.op", self.operacional)
        self.client.force_authenticate(op)
        op_me = self.client.get("/api/me/departments/")
        self.assertEqual(op_me.status_code, 200)
        self.assertTrue(op_me.data.get("pode_ver_guia") or op_me.data.get("pode_guia"))

        dp = self._user("dig.flags.dp", self.dp)
        self.client.force_authenticate(dp)
        dp_me = self.client.get("/api/me/departments/")
        self.assertEqual(dp_me.status_code, 200)
        # API pode expor pode_guia ou pode_ver_guia
        flag = dp_me.data.get("pode_ver_guia")
        if flag is None:
            flag = dp_me.data.get("pode_guia")
        self.assertFalse(bool(flag))

    def test_operacional_nao_ve_acervo_gestao_dp(self):
        """Digitalizador so no Operacional nao recebe modulo acervo (Gestao de DP)."""
        user = self._user("dig.op.acervo", self.operacional)
        DepartmentGroupModulePermission.objects.filter(
            department=self.operacional, group=self.group
        ).delete()
        self.assertFalse(user_can_module(user, "acervo", "read"))
        self.assertFalse(effective_matrix(user)["acervo"]["can_read"])
        self.client.force_authenticate(user)
        perms = self.client.get("/api/me/permissions/")
        self.assertEqual(perms.status_code, 200)
        self.assertFalse(perms.data["modules"]["acervo"]["can_read"])
        me = self.client.get("/api/me/departments/")
        self.assertNotIn("departamento-pessoal", me.data.get("membership_slugs") or [])
        self.assertIn("operacional", me.data.get("membership_slugs") or [])

    def test_dp_ve_acervo_gestao_dp(self):
        """Digitalizador no DP com matriz seed tem acervo (menu Gestao de DP)."""
        user = self._user("dig.dp.acervo", self.dp)
        DepartmentGroupModulePermission.objects.filter(
            department=self.dp, group=self.group
        ).delete()
        self.assertTrue(seed_departamento_pessoal_digitalizadores_matrix(force=True))
        self.assertTrue(user_can_module(user, "acervo", "read"))
        self.assertTrue(effective_matrix(user)["acervo"]["can_read"])
        self.client.force_authenticate(user)
        perms = self.client.get("/api/me/permissions/")
        self.assertEqual(perms.status_code, 200)
        self.assertTrue(perms.data["modules"]["acervo"]["can_read"])
        me = self.client.get("/api/me/departments/")
        self.assertIn("departamento-pessoal", me.data.get("membership_slugs") or [])
