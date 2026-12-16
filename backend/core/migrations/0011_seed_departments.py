from django.db import migrations

DEPARTMENTS = (
    ("ti", "T.I", False),
    ("juridico", "Juridico", False),
    ("saude", "Saude", False),
    ("contabil", "Contabil", False),
    ("operacional", "Operacional", True),
    ("rh", "RH", False),
    ("diretoria", "Diretoria", False),
)


def seed_departments(apps, schema_editor):
    Department = apps.get_model("core", "Department")
    Membership = apps.get_model("core", "DepartmentMembership")
    Lote = apps.get_model("core", "Lote")
    Group = apps.get_model("auth", "Group")

    created = {}
    for slug, nome, pode_guia in DEPARTMENTS:
        department, _ = Department.objects.get_or_create(
            slug=slug, defaults={"nome": nome, "pode_guia": pode_guia}
        )
        created[slug] = department
    operacional = created["operacional"]

    Lote.objects.filter(department__isnull=True).update(department=operacional)

    # Grupos antigos continuam valendo; quem estava neles entra no Operacional
    # com o mesmo poder que ja tinha (Digitalizadores podiam criar, editar e
    # apagar; Somente Consulta apenas ler).
    mapping = (
        ("Administradores", "gestor"),
        ("Digitalizadores", "gestor"),
        ("Somente Consulta", "leitor"),
    )
    order = {"leitor": 0, "editor": 1, "gestor": 2}
    wanted = {}
    for group_name, papel in mapping:
        group = Group.objects.filter(name=group_name).first()
        if group is None:
            continue
        for user_id in group.user_set.values_list("id", flat=True):
            current = wanted.get(user_id)
            if current is None or order[papel] > order[current]:
                wanted[user_id] = papel
    for user_id, papel in wanted.items():
        Membership.objects.get_or_create(
            user_id=user_id, department=operacional, defaults={"papel": papel}
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0010_departments"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(seed_departments, migrations.RunPython.noop),
    ]
