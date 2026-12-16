"""Matriz de permissoes por grupo (modulo x ler/modificar/executar).

Grupo define *o que* (teto global); departamento define *onde* e pode
restringir modulos via ``DepartmentGroupModulePermission``.
Administradores (e superusuario) passam por tudo.
"""

from __future__ import annotations

from django.contrib.auth.models import Group
from rest_framework.exceptions import PermissionDenied

from .departments import (
    is_app_admin,
    operacional_department,
    readable_department_ids,
    user_has_legacy_fallback,
)
from .models import DepartmentGroupModulePermission, GroupModulePermission

MODULES = tuple(choice[0] for choice in GroupModulePermission.Module.choices)
MODULE_LABELS = dict(GroupModulePermission.Module.choices)

CAPABILITIES = ("read", "write", "execute")
CAPABILITY_FLAGS = {
    "read": "can_read",
    "write": "can_write",
    "execute": "can_execute",
}

# Front section key -> module code
# Modulos que continuam no backend mas nao aparecem na matriz do admin nem no menu.
UI_HIDDEN_MODULES = frozenset({"guias_legado"})

SECTION_MODULE = {
    "guias": "guias",
    "guias-oracle": "guias",
    "guias-nao-digitalizadas": "guias_nao_digitalizadas",
    "guias-do-lote": "guias_lote",
    "guia-legado": "guias",
    "lotes": "lotes",
    "caixas": "caixas",
    "digitalizacao": "digitalizacao",
    "configuracoes": "configuracoes",
    "acervo": "acervo",
    "pendencias-dp": "acervo",
    "documentos-dp": "acervo",
    "relatorios": "relatorios",
    "status": "admin",
    "departamentos": "admin",
    "usuarios": "admin",
    "grupos": "admin",
    "integracao": "admin",
    "auditoria": "admin",
}

# Semear grupos legados ao migrar / garantir defaults
SEED_BY_GROUP = {
    "Administradores": {
        module: {"can_read": True, "can_write": True, "can_execute": True}
        for module in MODULES
    },
    "Digitalizadores": {
        "guias": {"can_read": True, "can_write": True, "can_execute": True},
        "guias_lote": {"can_read": True, "can_write": True, "can_execute": True},
        "guias_legado": {"can_read": True, "can_write": False, "can_execute": False},
        "guias_nao_digitalizadas": {"can_read": True, "can_write": False, "can_execute": False},
        "lotes": {"can_read": True, "can_write": True, "can_execute": True},
        # Consulta de endereco fisico; alteracao fica com admin/gestor via matriz customizada.
        "caixas": {"can_read": True, "can_write": False, "can_execute": False},
        "digitalizacao": {"can_read": True, "can_write": True, "can_execute": True},
        "configuracoes": {"can_read": True, "can_write": True, "can_execute": True},
        "conferencia": {"can_read": True, "can_write": True, "can_execute": True},
        "acervo": {"can_read": True, "can_write": True, "can_execute": True},
        "relatorios": {"can_read": True, "can_write": False, "can_execute": False},
        "admin": {"can_read": False, "can_write": False, "can_execute": False},
    },
    "Somente Consulta": {
        module: {
            "can_read": module == "guias",
            "can_write": False,
            "can_execute": False,
        }
        for module in MODULES
    },
}

# Perfil padrao Departamento Pessoal x Digitalizadores (migration 0029).
# Digitalizacao em todo setor; Guias/Lotes/Caixas so se o admin ligar no Editar.
SEED_DP_DIGITALIZADORES = {
    module: {"can_read": False, "can_write": False, "can_execute": False}
    for module in MODULES
}
SEED_DP_DIGITALIZADORES.update(
    {
        "digitalizacao": {"can_read": True, "can_write": True, "can_execute": True},
        "acervo": {"can_read": True, "can_write": True, "can_execute": True},
        "relatorios": {"can_read": True, "can_write": False, "can_execute": False},
    }
)

MSG_MODULE = {
    "read": "Voce nao tem permissao para visualizar este modulo.",
    "write": "Voce nao tem permissao para modificar neste modulo.",
    "execute": "Voce nao tem permissao para executar esta acao.",
}


def empty_matrix():
    return {
        module: {"can_read": False, "can_write": False, "can_execute": False}
        for module in MODULES
    }


def full_matrix():
    return {
        module: {"can_read": True, "can_write": True, "can_execute": True}
        for module in MODULES
    }


def _or_flags(left: dict, right: dict) -> dict:
    return {
        "can_read": bool(left.get("can_read")) or bool(right.get("can_read")),
        "can_write": bool(left.get("can_write")) or bool(right.get("can_write")),
        "can_execute": bool(left.get("can_execute")) or bool(right.get("can_execute")),
    }


def _and_flags(left: dict, right: dict) -> dict:
    return {
        "can_read": bool(left.get("can_read")) and bool(right.get("can_read")),
        "can_write": bool(left.get("can_write")) and bool(right.get("can_write")),
        "can_execute": bool(left.get("can_execute")) and bool(right.get("can_execute")),
    }


def _effective_dept_flags(ceiling: dict, override: dict) -> dict:
    """Pare dept+grupo: ler = teto AND setor; escrever/executar = delegacao no setor."""
    can_read = bool(ceiling.get("can_read")) and bool(override.get("can_read"))
    can_write = bool(ceiling.get("can_read")) and bool(override.get("can_write"))
    can_execute = bool(ceiling.get("can_read")) and bool(override.get("can_execute"))
    if can_write or can_execute:
        can_read = True
    return {
        "can_read": can_read,
        "can_write": can_write,
        "can_execute": can_execute,
    }


def matrix_for_group(group: Group) -> dict:
    """Matriz completa do grupo (modulos sem linha = tudo False)."""
    matrix = empty_matrix()
    if group.name == "Administradores":
        return full_matrix()
    rows = GroupModulePermission.objects.filter(group=group)
    for row in rows:
        if row.module not in matrix:
            continue
        matrix[row.module] = {
            "can_read": bool(row.can_read),
            "can_write": bool(row.can_write),
            "can_execute": bool(row.can_execute),
        }
    return matrix


def global_matrix(user) -> dict:
    """Uniao (OR) das matrizes *globais* dos grupos do usuario. Admin = tudo."""
    if not user or not user.is_authenticated:
        return empty_matrix()
    if is_app_admin(user):
        return full_matrix()
    matrix = empty_matrix()
    group_ids = list(user.groups.values_list("id", flat=True))
    if not group_ids:
        return matrix
    rows = GroupModulePermission.objects.filter(group_id__in=group_ids)
    for row in rows:
        if row.module not in matrix:
            continue
        matrix[row.module] = _or_flags(
            matrix[row.module],
            {
                "can_read": row.can_read,
                "can_write": row.can_write,
                "can_execute": row.can_execute,
            },
        )
    return matrix


def matrix_for_department_group(department_id: int, group_id: int) -> dict:
    """Matriz salva do par dept+grupo; se vazia, retorna None (herda global)."""
    rows = list(
        DepartmentGroupModulePermission.objects.filter(
            department_id=department_id, group_id=group_id
        )
    )
    if not rows:
        return None
    matrix = empty_matrix()
    for row in rows:
        if row.module not in matrix:
            continue
        matrix[row.module] = {
            "can_read": bool(row.can_read),
            "can_write": bool(row.can_write),
            "can_execute": bool(row.can_execute),
        }
    return matrix


def effective_matrix_for_department(user, department_id: int | None) -> dict:
    """Matriz efetiva no departamento.

    Com overrides: leitura limitada pelo teto global e pelo setor; modificar/executar
    seguem o que o admin marcou no setor (desde que o teto global permita ler o modulo).
    Sem overrides: herda o teto global do grupo.
    """
    if not user or not user.is_authenticated:
        return empty_matrix()
    if is_app_admin(user):
        return full_matrix()
    ceiling = global_matrix(user)
    if department_id is None:
        return ceiling
    group_ids = list(user.groups.values_list("id", flat=True))
    if not group_ids:
        return empty_matrix()
    rows = list(
        DepartmentGroupModulePermission.objects.filter(
            department_id=department_id, group_id__in=group_ids
        )
    )
    if not rows:
        return ceiling
    override = empty_matrix()
    modules_touched = set()
    for row in rows:
        if row.module not in override:
            continue
        modules_touched.add(row.module)
        override[row.module] = _or_flags(
            override[row.module],
            {
                "can_read": row.can_read,
                "can_write": row.can_write,
                "can_execute": row.can_execute,
            },
        )
    result = empty_matrix()
    for module in MODULES:
        if module in modules_touched:
            result[module] = _effective_dept_flags(ceiling[module], override[module])
        else:
            result[module] = dict(ceiling[module])
    return result


def _user_department_ids(user) -> list[int]:
    ids = readable_department_ids(user)
    if ids is None:
        # Admin: nao precisa lista; caller ja short-circuita.
        return []
    if ids:
        return sorted(ids)
    if user_has_legacy_fallback(user):
        operacional = operacional_department()
        if operacional is not None:
            return [operacional.id]
    return []


def _departamento_pessoal_id() -> int | None:
    from .models import Department

    dept = Department.objects.filter(slug="departamento-pessoal").first()
    return dept.id if dept is not None else None


def user_linked_to_departamento_pessoal(user) -> bool:
    """True se o usuario tem vinculo (leitura) no Departamento Pessoal."""
    if not user or not user.is_authenticated:
        return False
    if is_app_admin(user):
        return True
    dp_id = _departamento_pessoal_id()
    if dp_id is None:
        return False
    return dp_id in set(_user_department_ids(user))


def effective_matrix(user) -> dict:
    """Uniao (OR) das matrizes efetivas em todos os departamentos do usuario.

    Modulo ``acervo`` (Gestao de DP) so entra se o usuario estiver vinculado ao
    Departamento Pessoal — evita menu/API de acervo para digitalizador so do
    Operacional que herda o teto global.
    """
    if not user or not user.is_authenticated:
        return empty_matrix()
    if is_app_admin(user):
        return full_matrix()
    dept_ids = _user_department_ids(user)
    if not dept_ids:
        matrix = global_matrix(user)
        matrix["acervo"] = {"can_read": False, "can_write": False, "can_execute": False}
        return matrix
    matrix = empty_matrix()
    for dept_id in dept_ids:
        for module, flags in effective_matrix_for_department(user, dept_id).items():
            matrix[module] = _or_flags(matrix[module], flags)
    dp_id = _departamento_pessoal_id()
    if dp_id is None or dp_id not in set(dept_ids):
        matrix["acervo"] = {"can_read": False, "can_write": False, "can_execute": False}
    else:
        # Nao misturar acervo herdado de outros setores: so conta o DP.
        matrix["acervo"] = effective_matrix_for_department(user, dp_id)["acervo"]
    return matrix


def effective_matrix_by_department(user) -> dict[str, dict]:
    """Mapa dept_id -> matriz efetiva (strings de id para JSON)."""
    if not user or not user.is_authenticated:
        return {}
    if is_app_admin(user):
        return {}
    return {
        str(dept_id): effective_matrix_for_department(user, dept_id)
        for dept_id in _user_department_ids(user)
    }


def user_can_module(
    user, module: str, capability: str = "read", department_id: int | None = None
) -> bool:
    if capability not in CAPABILITY_FLAGS:
        return False
    if not user or not user.is_authenticated:
        return False
    if is_app_admin(user):
        return True
    if module not in MODULES:
        return False
    # Acervo = Gestao de DP: exige vinculo no departamento-pessoal.
    if module == "acervo":
        dp_id = _departamento_pessoal_id()
        if dp_id is None:
            return False
        if department_id is not None and int(department_id) != int(dp_id):
            return False
        if not user_linked_to_departamento_pessoal(user):
            return False
        department_id = dp_id
    flag = CAPABILITY_FLAGS[capability]
    if department_id is not None:
        matrix = effective_matrix_for_department(user, department_id)
    else:
        matrix = effective_matrix(user)
    return bool(matrix.get(module, {}).get(flag))


def ensure_module(
    user, module: str, capability: str = "read", department_id: int | None = None
):
    if not user_can_module(user, module, capability, department_id=department_id):
        raise PermissionDenied(MSG_MODULE.get(capability, MSG_MODULE["read"]))


def permissions_payload(user) -> dict:
    matrix = effective_matrix(user)
    visible_labels = {
        key: label for key, label in MODULE_LABELS.items() if key not in UI_HIDDEN_MODULES
    }
    return {
        "is_admin": is_app_admin(user),
        "modules": matrix,
        "modules_global": global_matrix(user),
        "by_department": effective_matrix_by_department(user),
        "module_labels": visible_labels,
        "section_module": SECTION_MODULE,
    }


def set_group_matrix(group: Group, modules_payload: list | dict) -> dict:
    """Persiste a matriz. ``Administradores`` e forcado para tudo True."""
    if group.name == "Administradores":
        desired = full_matrix()
    else:
        desired = empty_matrix()
        items = modules_payload
        if isinstance(modules_payload, dict):
            items = [
                {"module": key, **values}
                for key, values in modules_payload.items()
            ]
        for item in items or []:
            module = str(item.get("module") or "").strip()
            if module not in MODULES:
                continue
            desired[module] = {
                "can_read": bool(item.get("can_read")),
                "can_write": bool(item.get("can_write")),
                "can_execute": bool(item.get("can_execute")),
            }
            # Modificar/executar implicam ler (evita matriz incoerente).
            if desired[module]["can_write"] or desired[module]["can_execute"]:
                desired[module]["can_read"] = True

    for module, flags in desired.items():
        GroupModulePermission.objects.update_or_create(
            group=group,
            module=module,
            defaults=flags,
        )
    # Remove modulos obsoletos
    GroupModulePermission.objects.filter(group=group).exclude(module__in=MODULES).delete()
    return matrix_for_group(group)


def set_department_group_matrix(
    department_id: int, group: Group, modules_payload: list | dict
) -> dict:
    """Persiste matriz dept×grupo. Administradores nao grava overrides (sempre full)."""
    if group.name == "Administradores":
        DepartmentGroupModulePermission.objects.filter(
            department_id=department_id, group=group
        ).delete()
        return full_matrix()

    desired = empty_matrix()
    items = modules_payload
    if isinstance(modules_payload, dict):
        items = [{"module": key, **values} for key, values in modules_payload.items()]
    for item in items or []:
        module = str(item.get("module") or "").strip()
        if module not in MODULES:
            continue
        desired[module] = {
            "can_read": bool(item.get("can_read")),
            "can_write": bool(item.get("can_write")),
            "can_execute": bool(item.get("can_execute")),
        }
        if desired[module]["can_write"] or desired[module]["can_execute"]:
            desired[module]["can_read"] = True

    for module, flags in desired.items():
        DepartmentGroupModulePermission.objects.update_or_create(
            department_id=department_id,
            group=group,
            module=module,
            defaults=flags,
        )
    DepartmentGroupModulePermission.objects.filter(
        department_id=department_id, group=group
    ).exclude(module__in=MODULES).delete()
    stored = matrix_for_department_group(department_id, group.id)
    return stored if stored is not None else empty_matrix()


def clear_department_group_matrix(department_id: int, group: Group) -> None:
    """Remove overrides: o grupo volta a herdar a matriz global neste dept."""
    DepartmentGroupModulePermission.objects.filter(
        department_id=department_id, group=group
    ).delete()


def seed_default_group_permissions():
    """Garante grupos legados + linhas da matriz."""
    for group_name, modules in SEED_BY_GROUP.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        for module, flags in modules.items():
            GroupModulePermission.objects.update_or_create(
                group=group,
                module=module,
                defaults=flags,
            )


def seed_departamento_pessoal_digitalizadores_matrix(*, force: bool = False) -> bool:
    """Aplica perfil DP x Digitalizadores. Retorna True se gravou.

    Por padrao nao sobrescreve se ja existir matriz no par (ajuste do admin).
    """
    from .models import Department

    department = Department.objects.filter(slug="departamento-pessoal").first()
    group = Group.objects.filter(name="Digitalizadores").first()
    if not department or not group:
        return False
    exists = DepartmentGroupModulePermission.objects.filter(
        department=department, group=group
    ).exists()
    if exists and not force:
        return False
    set_department_group_matrix(department.id, group, SEED_DP_DIGITALIZADORES)
    return True
