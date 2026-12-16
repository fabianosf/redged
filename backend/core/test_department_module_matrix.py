from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import (
    Department,
    DepartmentGroupModulePermission,
    DepartmentMembership,
    GroupModulePermission,
)
from core.module_permissions import (
    SEED_BY_GROUP,
    SEED_DP_DIGITALIZADORES,
    effective_matrix,
    ensure_module,
    global_matrix,
    seed_departamento_pessoal_digitalizadores_matrix,
    set_department_group_matrix,
    user_can_module,
)


User = get_user_model()


class DepartmentGroupModuleMatrixTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.dig_group, _ = Group.objects.get_or_create(name="Digitalizadores")
        for module, flags in SEED_BY_GROUP["Digitalizadores"].items():
            GroupModulePermission.objects.update_or_create(
                group=self.dig_group, module=module, defaults=flags
            )
        self.admin_group, _ = Group.objects.get_or_create(name="Administradores")
        self.dp, _ = Department.objects.get_or_create(
            slug="departamento-pessoal",
            defaults={"nome": "Departamento Pessoal", "pode_guia": False, "ativo": True},
        )
        self.dp.pode_guia = False
        self.dp.save(update_fields=["pode_guia", "updated_at"])
        self.user = User.objects.create_user("dig.matrix", password="x")
        self.user.groups.add(self.dig_group)
        DepartmentMembership.objects.create(
            user=self.user, department=self.dp, papel="gestor"
        )
        self.admin = User.objects.create_user("admin.matrix", password="x")
        self.admin.groups.add(self.admin_group)

    def test_inherit_global_without_rows(self):
        other, _ = Department.objects.get_or_create(
            slug="setor-sem-matriz",
            defaults={"nome": "Setor Sem Matriz", "pode_guia": False, "ativo": True},
        )
        DepartmentGroupModulePermission.objects.filter(
            department=other, group=self.dig_group
        ).delete()
        DepartmentMembership.objects.filter(user=self.user).delete()
        DepartmentMembership.objects.create(
            user=self.user, department=other, papel="gestor"
        )
        self.assertFalse(
            DepartmentGroupModulePermission.objects.filter(
                department=other, group=self.dig_group
            ).exists()
        )
        self.assertEqual(
            effective_matrix(self.user)["guias"]["can_read"],
            global_matrix(self.user)["guias"]["can_read"],
        )
        # Acervo (Gestao de DP) nao herda do teto global fora do departamento-pessoal.
        self.assertFalse(user_can_module(self.user, "acervo", "read"))
        self.assertFalse(effective_matrix(self.user)["acervo"]["can_read"])

    def test_dp_seed_hides_operacao_modules(self):
        """Digitalizador só no DP: digitalizacao/acervo; sem lotes/caixas/guias."""
        DepartmentGroupModulePermission.objects.filter(
            department=self.dp, group=self.dig_group
        ).delete()
        self.assertTrue(seed_departamento_pessoal_digitalizadores_matrix(force=True))
        self.assertTrue(user_can_module(self.user, "digitalizacao", "read"))
        self.assertTrue(user_can_module(self.user, "acervo", "read"))
        self.assertTrue(user_can_module(self.user, "relatorios", "read"))
        self.assertFalse(user_can_module(self.user, "lotes", "read"))
        self.assertFalse(user_can_module(self.user, "caixas", "read"))
        self.assertFalse(user_can_module(self.user, "guias", "read"))
        self.client.force_authenticate(self.user)
        response = self.client.get("/api/me/permissions/")
        self.assertEqual(response.status_code, 200)
        modules = response.data["modules"]
        self.assertTrue(modules["digitalizacao"]["can_read"])
        self.assertTrue(modules["acervo"]["can_read"])
        self.assertFalse(modules["lotes"]["can_read"])
        self.assertFalse(modules["caixas"]["can_read"])
        self.assertFalse(modules["guias"]["can_read"])
        for module, flags in SEED_DP_DIGITALIZADORES.items():
            self.assertEqual(
                modules[module]["can_read"],
                flags["can_read"] and global_matrix(self.user)[module]["can_read"],
            )

    def test_dept_delegates_caixas_write_without_global_write(self):
        """Admin marca Modificar em Caixas no setor; grupo global so Leitor."""
        GroupModulePermission.objects.update_or_create(
            group=self.dig_group,
            module="caixas",
            defaults={"can_read": True, "can_write": False, "can_execute": False},
        )
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["caixas"] = {"can_read": True, "can_write": True, "can_execute": False}
        set_department_group_matrix(self.dp.id, self.dig_group, matrix)
        self.assertTrue(user_can_module(self.user, "caixas", "read"))
        self.assertTrue(user_can_module(self.user, "caixas", "write"))
        self.client.force_authenticate(self.user)
        perms = self.client.get("/api/me/permissions/")
        self.assertTrue(perms.data["modules"]["caixas"]["can_write"])

    def test_dept_cannot_grant_write_if_global_read_off(self):
        GroupModulePermission.objects.update_or_create(
            group=self.dig_group,
            module="caixas",
            defaults={"can_read": False, "can_write": False, "can_execute": False},
        )
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["caixas"] = {"can_read": True, "can_write": True, "can_execute": False}
        set_department_group_matrix(self.dp.id, self.dig_group, matrix)
        self.assertFalse(user_can_module(self.user, "caixas", "write"))

    def test_configuracoes_independent_of_digitalizacao(self):
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["configuracoes"] = {
            "can_read": False,
            "can_write": False,
            "can_execute": False,
        }
        matrix["digitalizacao"] = {
            "can_read": True,
            "can_write": True,
            "can_execute": True,
        }
        set_department_group_matrix(self.dp.id, self.dig_group, matrix)
        self.assertTrue(user_can_module(self.user, "digitalizacao", "read"))
        self.assertFalse(user_can_module(self.user, "configuracoes", "read"))
        self.client.force_authenticate(self.user)
        response = self.client.get("/api/me/permissions/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["modules"]["digitalizacao"]["can_read"])
        self.assertFalse(response.data["modules"]["configuracoes"]["can_read"])
        self.assertEqual(
            response.data["section_module"]["configuracoes"], "configuracoes"
        )

    def test_restrict_guias_on_department(self):
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["guias"] = {"can_read": False, "can_write": False, "can_execute": False}
        matrix["guias_lote"] = {"can_read": False, "can_write": False, "can_execute": False}
        matrix["guias_nao_digitalizadas"] = {
            "can_read": False,
            "can_write": False,
            "can_execute": False,
        }
        set_department_group_matrix(self.dp.id, self.dig_group, matrix)
        self.assertFalse(user_can_module(self.user, "guias", "read"))
        self.assertTrue(user_can_module(self.user, "acervo", "read"))
        self.assertTrue(user_can_module(self.user, "digitalizacao", "execute"))
        with self.assertRaises(Exception):
            ensure_module(self.user, "guias", "read")

    def test_me_permissions_reflects_restriction(self):
        matrix = {
            module: dict(flags)
            for module, flags in SEED_BY_GROUP["Digitalizadores"].items()
        }
        matrix["guias"] = {"can_read": False, "can_write": False, "can_execute": False}
        set_department_group_matrix(self.dp.id, self.dig_group, matrix)
        self.client.force_authenticate(self.user)
        response = self.client.get("/api/me/permissions/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["modules"]["guias"]["can_read"])
        self.assertTrue(response.data["modules"]["acervo"]["can_read"])
        self.assertIn(str(self.dp.id), response.data.get("by_department", {}))

    def test_admin_put_and_reset(self):
        self.client.force_authenticate(self.admin)
        payload = {
            "group": self.dig_group.id,
            "modules": [
                {
                    "module": module,
                    "can_read": module in ("lotes", "digitalizacao", "acervo", "relatorios"),
                    "can_write": module in ("lotes", "digitalizacao", "acervo"),
                    "can_execute": module in ("lotes", "digitalizacao", "acervo"),
                }
                for module in SEED_BY_GROUP["Digitalizadores"]
            ],
        }
        put = self.client.put(
            "/api/departments/%s/module-permissions/?group=%s"
            % (self.dp.id, self.dig_group.id),
            payload,
            format="json",
        )
        self.assertEqual(put.status_code, 200)
        self.assertFalse(put.data["inherits_global"])
        get = self.client.get(
            "/api/departments/%s/module-permissions/?group=%s"
            % (self.dp.id, self.dig_group.id)
        )
        self.assertEqual(get.status_code, 200)
        by_mod = {row["module"]: row for row in get.data["modules"]}
        self.assertTrue(by_mod["acervo"]["can_read"])
        self.assertFalse(by_mod["guias"]["can_read"])

        reset = self.client.delete(
            "/api/departments/%s/module-permissions/reset/?group=%s"
            % (self.dp.id, self.dig_group.id)
        )
        self.assertEqual(reset.status_code, 200)
        get2 = self.client.get(
            "/api/departments/%s/module-permissions/?group=%s"
            % (self.dp.id, self.dig_group.id)
        )
        self.assertTrue(get2.data["inherits_global"])
