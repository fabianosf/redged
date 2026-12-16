from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class RenameSubjectFolderTableTests(TransactionTestCase):
    before = ("core", "0042_subjectfolder_apartamento_subjectfolder_bairro_and_more")
    after = ("core", "0043_alter_subjectfolder_table")
    latest = ("core", "0044_subjectfolder_data_emissao_cnh_and_more")

    def migrate_to(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def test_rename_preserves_rows_and_foreign_keys_in_both_directions(self):
        self.addCleanup(self.migrate_to, self.latest)
        apps = self.migrate_to(self.before)
        department = apps.get_model("core", "Department").objects.create(
            nome="Departamento Migração", slug="departamento-migracao"
        )
        folder = apps.get_model("core", "SubjectFolder").objects.create(
            department_id=department.pk,
            nome="Ana",
            codigo_externo="00123",
            endereco="Rua A",
            dados_ctps={"numero": "00123", "serie": "12"},
        )
        document = apps.get_model("core", "DepartmentDocument").objects.create(
            department_id=department.pk, folder_id=folder.pk, titulo="CTPS"
        )
        lote = apps.get_model("core", "Lote").objects.create(
            department_id=department.pk, default_subject_folder_id=folder.pk,
            tipo_de_lote="Documento", nome_do_lote="Teste",
        )

        for target, table in (
            (self.after, "core_dados_funcionario"),
            (self.before, "core_subjectfolder"),
            (self.after, "core_dados_funcionario"),
        ):
            apps = self.migrate_to(target)
            self.assertIn(table, connection.introspection.table_names())
            folder_after = apps.get_model("core", "SubjectFolder").objects.get(pk=folder.pk)
            self.assertEqual(folder_after.nome, "Ana")
            self.assertEqual(folder_after.codigo_externo, "00123")
            self.assertEqual(folder_after.endereco, "Rua A")
            self.assertEqual(folder_after.dados_ctps["numero"], "00123")
            self.assertEqual(
                apps.get_model("core", "DepartmentDocument").objects.get(pk=document.pk).folder.nome,
                "Ana",
            )
            self.assertEqual(
                apps.get_model("core", "Lote").objects.get(pk=lote.pk).default_subject_folder.nome,
                "Ana",
            )
            with connection.cursor() as cursor:
                constraints = connection.introspection.get_constraints(cursor, "core_departmentdocument")
            self.assertTrue(any(
                item["foreign_key"] == (table, "id") and item["columns"] == ["folder_id"]
                for item in constraints.values()
            ))
        apps = self.migrate_to(self.latest)
        folder_after = apps.get_model("core", "SubjectFolder").objects.get(pk=folder.pk)
        self.assertEqual(folder_after.nome, "Ana")
        self.assertEqual(folder_after.dados_ctps["numero"], "00123")
        self.assertEqual(folder_after.numero_rg, "")
        self.assertEqual(folder_after.numero_cnh, "")
        self.assertIsNone(folder_after.data_emissao_cnh)
        self.assertIsNone(folder_after.validade_cnh)
