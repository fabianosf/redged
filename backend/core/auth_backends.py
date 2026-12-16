import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection, transaction

from core.legacy_models import LegacyAuthGroup, LegacyAuthMembership, LegacyAuthUser
from core.web2py_crypt import verify_web2py_password

User = get_user_model()

LEGACY_GROUP_NAMES = ("Administradores", "Digitalizadores", "Somente Consulta")


def legacy_auth_enabled() -> bool:
    return os.environ.get("REDGED_LEGACY_AUTH", "0") == "1"


def mariadb_configured() -> bool:
    return connection.vendor == "mysql"


def get_web2py_hmac_key() -> str:
    return os.environ.get("WEB2PY_AUTH_KEY", "").strip()


def find_legacy_user(login: str) -> LegacyAuthUser | None:
    login = (login or "").strip()
    if not login:
        return None
    user = LegacyAuthUser.objects.filter(email__iexact=login).first()
    if user:
        return user
    return LegacyAuthUser.objects.filter(email=login).first()


@transaction.atomic
def sync_django_user_from_legacy(legacy: LegacyAuthUser) -> User:
    username = (legacy.email or "").strip().lower()
    if not username:
        username = "legacy-%s" % legacy.id

    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            "email": legacy.email or "",
            "first_name": legacy.first_name or "",
            "last_name": legacy.last_name or "",
        },
    )
    if not created:
        changed = False
        for field, value in (
            ("email", legacy.email or ""),
            ("first_name", legacy.first_name or ""),
            ("last_name", legacy.last_name or ""),
        ):
            if getattr(user, field) != value:
                setattr(user, field, value)
                changed = True
        if changed:
            user.save(update_fields=["email", "first_name", "last_name"])

    group_ids = LegacyAuthMembership.objects.filter(user_id=legacy.id).values_list(
        "group_id", flat=True
    )
    roles = list(
        LegacyAuthGroup.objects.filter(id__in=group_ids).values_list("role", flat=True)
    )
    user.groups.clear()
    for role in roles:
        if not role:
            continue
        group, _ = Group.objects.get_or_create(name=role)
        user.groups.add(group)

    if legacy.registration_key and not user.is_active:
        user.is_active = False
        user.save(update_fields=["is_active"])

    return user


class Web2pyLegacyBackend:
    """Authenticate against auth_user on MariaDB (web2py CRYPT passwords)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not legacy_auth_enabled() or not mariadb_configured():
            return None
        if not username or password is None:
            return None

        hmac_key = get_web2py_hmac_key()
        if not hmac_key:
            return None

        legacy = find_legacy_user(username)
        if legacy is None:
            return None
        if legacy.registration_key:
            return None
        if not verify_web2py_password(password, legacy.password, hmac_key):
            return None

        return sync_django_user_from_legacy(legacy)

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


class LdapBackend:
    """Autentica no LDAP corporativo e espelha o usuario no Django."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        from core.integrations.ldap_auth import (
            LdapUnavailable,
            authenticate_ldap_user,
            is_ldap_configured,
        )

        if not is_ldap_configured():
            return None
        if not username or password is None:
            return None
        try:
            profile = authenticate_ldap_user(username, password)
        except LdapUnavailable as error:
            if request is not None:
                request.redged_ldap_error = str(error)
            try:
                from core.app_logging import log_app_error

                log_app_error(
                    source="ldap",
                    message="LDAP indisponivel durante autenticacao",
                    level="error",
                    username=(username or "")[:150],
                    path=getattr(request, "path", "") if request is not None else "",
                    detail=str(error),
                )
            except Exception:  # noqa: BLE001
                pass
            return None
        if profile is None:
            return None
        return sync_django_user_from_ldap(profile)

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


@transaction.atomic
def sync_django_user_from_ldap(profile: dict) -> User:
    username = (profile.get("username") or "").strip()
    if not username:
        raise ValueError("Perfil LDAP sem username.")
    defaults = {
        "email": (profile.get("email") or "")[:254],
        "first_name": (profile.get("first_name") or "")[:150],
        "last_name": (profile.get("last_name") or "")[:150],
        "is_active": True,
    }
    user, created = User.objects.get_or_create(username=username, defaults=defaults)
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    else:
        changed_fields = []
        for field in ("email", "first_name", "last_name"):
            value = defaults[field]
            if getattr(user, field) != value:
                setattr(user, field, value)
                changed_fields.append(field)
        if not user.is_active:
            user.is_active = True
            changed_fields.append("is_active")
        if changed_fields:
            user.save(update_fields=changed_fields)
    return user
