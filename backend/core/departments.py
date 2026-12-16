"""Regras de acesso por departamento (setor).

Resumo:
- Administrador do aplicativo (superusuario ou grupo ``Administradores``) enxerga
  e altera tudo.
- Os demais usuarios agem apenas nos departamentos em que tem vinculo, com um
  papel: Leitor (ler), Editor (ler, criar, editar) ou Gestor (tudo).
- Guias (Guia_1/Guia_2) so existem em departamentos com ``pode_guia`` (Operacional).
- Compatibilidade: usuario SEM nenhum vinculo continua com o poder dos grupos
  antigos, dentro do Operacional (Digitalizadores = gestor, Somente Consulta =
  leitor). Lotes antigos sem departamento tambem pertencem ao Operacional.
"""

from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from .models import AccessLog, Department, DepartmentMembership, Lote

OPERACIONAL_SLUG = "operacional"
GUIA_TIPOS = (Lote.Tipo.GUIA_1, Lote.Tipo.GUIA_2)

ACOES = ("ler", "criar", "editar", "apagar")
PAPEL_ACOES = {
    DepartmentMembership.Papel.LEITOR: frozenset({"ler"}),
    DepartmentMembership.Papel.EDITOR: frozenset({"ler", "criar", "editar"}),
    DepartmentMembership.Papel.GESTOR: frozenset(ACOES),
}
LEGACY_PAPEIS = (
    ("Digitalizadores", DepartmentMembership.Papel.GESTOR),
    ("Somente Consulta", DepartmentMembership.Papel.LEITOR),
)
ACAO_VERBOS = {
    "ler": "visualizar",
    "criar": "criar",
    "editar": "alterar",
    "apagar": "apagar",
}
MSG_GUIA = "Guias so podem ser digitalizadas e impressas pelo setor Operacional."


def is_app_admin(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return bool(
        user.is_superuser or user.groups.filter(name="Administradores").exists()
    )


def operacional_department():
    return Department.objects.filter(slug=OPERACIONAL_SLUG).first()


def is_guia_tipo(tipo_lote) -> bool:
    return tipo_lote in GUIA_TIPOS


def has_memberships(user) -> bool:
    return DepartmentMembership.objects.filter(user=user).exists()


def user_roles(user) -> dict:
    """Mapa ``department_id -> papel`` efetivo (nao inclui o poder de admin)."""
    if not user or not user.is_authenticated:
        return {}
    rows = DepartmentMembership.objects.filter(user=user).values_list(
        "department_id", "papel"
    )
    roles = dict(rows)
    if roles:
        return roles
    operacional = operacional_department()
    if operacional is None:
        return {}
    names = set(user.groups.values_list("name", flat=True))
    for group_name, papel in LEGACY_PAPEIS:
        if group_name in names:
            roles[operacional.id] = papel
            break
    return roles


def user_has_legacy_fallback(user) -> bool:
    return bool(
        user
        and user.is_authenticated
        and not is_app_admin(user)
        and not has_memberships(user)
        and user_roles(user)
    )


def user_can_use_app(user, write=False) -> bool:
    """Entrada geral da API: ha algum papel que permita ler (ou escrever)?"""
    if not user or not user.is_authenticated:
        return False
    if is_app_admin(user):
        return True
    for papel in user_roles(user).values():
        if not write or PAPEL_ACOES[papel] - {"ler"}:
            return True
    return False


def _department_obj(department):
    if department is None:
        return operacional_department()
    if isinstance(department, Department):
        return department
    return Department.objects.filter(pk=department).first()


def user_can(user, acao, department, tipo_lote=None) -> bool:
    """``user`` pode ``acao`` (ler/criar/editar/apagar) no ``department``?

    ``department`` ``None`` significa dado antigo (Operacional). Para lotes de
    guia (``tipo_lote``) o departamento precisa ter ``pode_guia``.
    """
    if acao not in ACOES:
        return False
    if not user or not user.is_authenticated:
        return False
    if is_app_admin(user):
        return True
    dept = _department_obj(department)
    if dept is None:
        return False
    if is_guia_tipo(tipo_lote) and not dept.pode_guia:
        return False
    papel = user_roles(user).get(dept.id)
    if papel is None or acao not in PAPEL_ACOES[papel]:
        return False
    if not dept.ativo and acao != "ler":
        return False
    return True


def user_can_guia(user, acao="ler") -> bool:
    """Acesso a guias (tabela legada ``Guia``): so departamentos ``pode_guia``."""
    if is_app_admin(user):
        return True
    if not user or not user.is_authenticated:
        return False
    roles = user_roles(user)
    if not roles:
        return False
    for dept in Department.objects.filter(pk__in=roles.keys(), pode_guia=True):
        if not dept.ativo and acao != "ler":
            continue
        if acao in PAPEL_ACOES[roles[dept.id]]:
            return True
    return False


def deny_message(acao, department=None, tipo_lote=None) -> str:
    dept = _department_obj(department)
    if is_guia_tipo(tipo_lote) and dept is not None and not dept.pode_guia:
        return MSG_GUIA
    if dept is not None and not dept.ativo and acao != "ler":
        return "O departamento %s esta arquivado e aceita somente leitura." % dept.nome
    nome = dept.nome if dept is not None else "informado"
    return "Voce nao tem permissao para %s neste departamento (%s)." % (
        ACAO_VERBOS.get(acao, acao),
        nome,
    )


def ensure_can(user, acao, department, tipo_lote=None):
    if not user_can(user, acao, department, tipo_lote):
        raise PermissionDenied(deny_message(acao, department, tipo_lote))


def ensure_can_lote(user, acao, lote):
    ensure_can(user, acao, lote.department_id, lote.tipo_de_lote)


def ensure_can_guia(user, acao):
    if not user_can_guia(user, acao):
        raise PermissionDenied(MSG_GUIA)


def readable_department_ids(user):
    """``None`` = todos (admin); senao conjunto de ids com ao menos leitura."""
    if is_app_admin(user):
        return None
    return set(user_roles(user).keys())


def resolve_report_department_id(user, raw_value):
    """Parseia ``department_id`` do relatorio e valida acesso de leitura."""
    from rest_framework.exceptions import ValidationError

    raw = str(raw_value or "").strip()
    if not raw:
        return None
    try:
        dept_id = int(raw)
    except (TypeError, ValueError):
        raise ValidationError({"department_id": "Departamento invalido."})
    if not Department.objects.filter(pk=dept_id).exists():
        raise ValidationError({"department_id": "Departamento nao encontrado."})
    readable = readable_department_ids(user)
    if readable is not None and dept_id not in readable:
        raise PermissionDenied("Voce nao pode ver relatorio deste departamento.")
    return dept_id


def scope_by_department_for_report(
    queryset,
    user,
    path="department",
    *,
    department_id: int | None = None,
    apply_guia_filter=True,
):
    """Como ``scope_by_department``, com filtro opcional a um setor (admin ou usuario)."""
    qs = scope_by_department(
        queryset, user, path, apply_guia_filter=apply_guia_filter
    )
    if department_id is not None:
        qs = qs.filter(**{path: department_id})
    return qs


def scope_by_department(queryset, user, path="department", *, apply_guia_filter=True):
    """Restringe ``queryset`` aos departamentos que ``user`` pode ler.

    ``path`` e o caminho ate o campo ``department`` (ex.: ``department`` em
    Lote, ``lote__department`` em ScanDocument).
    ``apply_guia_filter``: lotes/documentos de digitalizacao escondem guias em
    depts sem pode_guia; pastas/tipos/acervo usam False (so filtro de dept).
    """
    ids = readable_department_ids(user)
    if ids is None:
        return queryset
    if not ids:
        return queryset.none()
    if not apply_guia_filter:
        return queryset.filter(**{"%s__in" % path: ids})
    prefix = path[: -len("department")]
    tipo_field = "%stipo_de_lote" % prefix
    nao_guia = ~Q(**{"%s__in" % tipo_field: GUIA_TIPOS})
    cond = Q(**{"%s__in" % path: ids}) & (
        nao_guia | Q(**{"%s__pode_guia" % path: True})
    )
    operacional = operacional_department()
    if operacional is not None and operacional.id in ids:
        # Dado antigo sem departamento pertence ao Operacional.
        legacy = Q(**{"%s__isnull" % path: True})
        if not operacional.pode_guia:
            legacy &= nao_guia
        cond |= legacy
    return queryset.filter(cond)


def writable_department_choices(user, tipo_lote=None):
    """Departamentos em que ``user`` pode criar (para escolher o padrao)."""
    queryset = Department.objects.filter(ativo=True)
    if is_guia_tipo(tipo_lote):
        queryset = queryset.filter(pode_guia=True)
    if is_app_admin(user):
        return list(queryset)
    roles = user_roles(user)
    return [
        dept
        for dept in queryset.filter(pk__in=roles.keys())
        if "criar" in PAPEL_ACOES[roles[dept.id]]
    ]


def real_membership_slugs(user) -> list[str]:
    """Slugs com DepartmentMembership real (sem poder admin / sem lista completa).

    Usuario legado sem vinculo herda ``operacional`` (compatibilidade).
    """
    if not user or not user.is_authenticated:
        return []
    slugs = list(
        Department.objects.filter(memberships__user=user)
        .order_by("slug")
        .values_list("slug", flat=True)
        .distinct()
    )
    if slugs:
        return slugs
    if user_has_legacy_fallback(user):
        operacional = operacional_department()
        if operacional is not None:
            return [operacional.slug]
    return []


def departments_payload(user) -> dict:
    admin = is_app_admin(user)
    roles = user_roles(user)
    membership_slugs = real_membership_slugs(user)
    membership_set = set(membership_slugs)
    items = []
    if admin:
        for dept in Department.objects.all():
            item = _department_item(dept, "admin", ACOES)
            # Admin ve todos os setores na lista; vinculado=True so com membership real.
            item["vinculado"] = dept.slug in membership_set
            items.append(item)
    else:
        for dept in Department.objects.filter(pk__in=roles.keys()):
            papel = roles[dept.id]
            acoes = PAPEL_ACOES[papel]
            if not dept.ativo:
                acoes = acoes & {"ler"}
            item = _department_item(dept, papel, [a for a in ACOES if a in acoes])
            item["vinculado"] = dept.slug in membership_set
            items.append(item)
    return {
        "is_admin": admin,
        "legacy": user_has_legacy_fallback(user),
        "pode_guia": user_can_guia(user, "criar"),
        "pode_ver_guia": user_can_guia(user, "ler"),
        "pode_escrever": user_can_use_app(user, write=True),
        # Menu por setor: so mostra bloco se o slug estiver aqui (inclui admin).
        "membership_slugs": membership_slugs,
        "departments": items,
    }


def _department_item(dept, papel, acoes):
    return {
        "id": dept.id,
        "slug": dept.slug,
        "nome": dept.nome,
        "pode_guia": dept.pode_guia,
        "ativo": dept.ativo,
        "papel": papel,
        "acoes": list(acoes),
    }


def log_access(actor, action, detail=""):
    AccessLog.objects.create(
        actor=actor if actor and actor.is_authenticated else None,
        action=action,
        detail=detail,
    )
    # Espelha na timeline unificada da Auditoria (ActivityLog).
    try:
        from .activity import mirror_access_to_activity

        mirror_access_to_activity(actor, action, detail)
    except Exception:  # noqa: BLE001 — auditoria nao derruba a operacao
        pass
