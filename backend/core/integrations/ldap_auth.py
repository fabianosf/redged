"""Autenticacao LDAP (Samba4/AD e UCS) para o RedGED."""

from __future__ import annotations

from dataclasses import dataclass

from ldap3 import ALL, Connection, Server, SUBTREE
from ldap3.core.exceptions import LDAPException, LDAPInvalidDnError

from core.integration_secrets import SecretsConfigurationError, decrypt_secrets
from core.integration_service import get_integration_config
from core.models import IntegrationConfig

DEFAULT_LDAP_LOGIN_ATTR = "sAMAccountName"
DEFAULT_LDAP_USER_FILTER = "(&(objectClass=user)(sAMAccountName=%s))"


class LdapUnavailable(RuntimeError):
    pass


class LdapConfigError(LdapUnavailable):
    """Configuracao/DN invalidos — o cliente deve corrigir os campos (HTTP 400)."""


class LdapAuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class LdapSettings:
    enabled: bool
    name: str
    host: str
    port: int
    base_dn: str
    bind_dn: str
    use_bind: bool
    user_filter: str
    login_attr: str
    bind_password: str


def _escape_ldap_filter(value: str) -> str:
    return (
        value.replace("\\", "\\5c")
        .replace("*", "\\2a")
        .replace("(", "\\28")
        .replace(")", "\\29")
        .replace("\x00", "\\00")
    )


def sanitize_ldap_user_filter(template: str) -> str:
    """Remove texto solto tipo 'ou filtro2' colado por engano no campo de filtro."""
    template = (template or "").strip()
    if not template:
        return ""
    lower = template.lower()
    for sep in (" ou ", " or ", "\nou ", "\nor "):
        idx = lower.find(sep)
        if idx > 0:
            template = template[:idx].strip()
            break
    return template


def validate_ldap_user_filter(template: str) -> str:
    """Valida e normaliza o filtro LDAP. Levanta LdapConfigError se invalido."""
    cleaned = sanitize_ldap_user_filter(template)
    if not cleaned:
        return ""
    if " ou " in cleaned.lower() or " or " in cleaned.lower():
        raise LdapConfigError(
            "Filtro LDAP invalido: remova o texto 'ou'/'or' e deixe apenas um filtro, "
            "ex.: (&(objectClass=inetOrgPerson)(uid=%s))"
        )
    if not cleaned.startswith("("):
        raise LdapConfigError(
            "Filtro LDAP deve comecar com '('. Ex.: (&(objectClass=inetOrgPerson)(uid=%s))"
        )
    if cleaned.count("(") != cleaned.count(")"):
        raise LdapConfigError("Filtro LDAP com parenteses desbalanceados.")
    return cleaned


def _build_user_filter(template: str, login_attr: str, username: str) -> str:
    safe = _escape_ldap_filter(username)
    template = sanitize_ldap_user_filter(template) or DEFAULT_LDAP_USER_FILTER
    attr = (login_attr or DEFAULT_LDAP_LOGIN_ATTR).strip() or DEFAULT_LDAP_LOGIN_ATTR
    if "%s" in template:
        return template % safe
    if "{username}" in template:
        return template.replace("{username}", safe)
    if f"({attr}=*)" in template:
        return template.replace(f"({attr}=*)", f"({attr}={safe})", 1)
    return "(&%s(%s=%s))" % (template if template.startswith("(") else "(%s)" % template, attr, safe)


def get_ldap_settings(config: IntegrationConfig | None = None) -> LdapSettings | None:
    config = config or get_integration_config()
    if not config.ldap_enabled:
        return None
    host = (config.ldap_host or "").strip()
    if not host:
        return None
    password = ""
    if config.secrets_ciphertext:
        try:
            secrets = decrypt_secrets(config.secrets_ciphertext)
        except SecretsConfigurationError:
            secrets = {}
        password = str(secrets.get("ldap_password") or "")
    return LdapSettings(
        enabled=True,
        name=(config.ldap_name or "").strip(),
        host=host,
        port=int(config.ldap_port or 389),
        base_dn=(config.ldap_base_dn or "").strip(),
        bind_dn=(config.ldap_bind_dn or "").strip(),
        use_bind=bool(config.ldap_use_bind),
        user_filter=sanitize_ldap_user_filter(
            config.ldap_user_filter or DEFAULT_LDAP_USER_FILTER
        )
        or DEFAULT_LDAP_USER_FILTER,
        login_attr=(config.ldap_login_attr or DEFAULT_LDAP_LOGIN_ATTR).strip()
        or DEFAULT_LDAP_LOGIN_ATTR,
        bind_password=password,
    )


def is_ldap_configured() -> bool:
    settings = get_ldap_settings()
    if settings is None:
        return False
    if not settings.base_dn:
        return False
    if settings.use_bind and (not settings.bind_dn or not settings.bind_password):
        return False
    return True


def _server(settings: LdapSettings) -> Server:
    return Server(settings.host, port=settings.port, get_info=ALL, connect_timeout=8)


def _service_connection(settings: LdapSettings) -> Connection:
    try:
        if settings.use_bind:
            conn = Connection(
                _server(settings),
                user=settings.bind_dn,
                password=settings.bind_password,
                auto_bind=True,
                receive_timeout=10,
            )
        else:
            conn = Connection(
                _server(settings),
                auto_bind=True,
                receive_timeout=10,
            )
    except LDAPInvalidDnError as error:
        raise LdapConfigError(
            "RootDN invalido. Use o formato AD, ex.: CN=Administrator,CN=Users,DC=grbf,DC=dom. "
            "Detalhe: %s" % error
        ) from error
    except LDAPException as error:
        raise LdapUnavailable("Nao foi possivel conectar ao LDAP: %s" % error) from error
    return conn


def test_ldap_connection(settings: LdapSettings | None = None) -> str:
    settings = settings or get_ldap_settings()
    if settings is None:
        raise LdapConfigError("LDAP desligado ou sem host.")
    if not settings.base_dn:
        raise LdapConfigError("Informe o BaseDN.")
    if settings.use_bind and not settings.bind_dn:
        raise LdapConfigError("Informe o RootDN para bind.")
    if settings.use_bind and not settings.bind_password:
        raise LdapConfigError("Informe a senha de bind do LDAP.")
    conn = _service_connection(settings)
    try:
        try:
            ok = conn.search(
                search_base=settings.base_dn,
                search_filter="(objectClass=*)",
                search_scope=SUBTREE,
                attributes=[settings.login_attr],
                size_limit=1,
            )
        except LDAPInvalidDnError as error:
            raise LdapConfigError(
                "BaseDN ou RootDN invalido. Use o formato AD, ex.: dc=grbf,dc=dom "
                "(com '='). Detalhe: %s" % error
            ) from error
        except LDAPException as error:
            raise LdapUnavailable("Busca LDAP falhou: %s" % error) from error
        if not ok and conn.result.get("result") not in (0, 4):
            raise LdapUnavailable("Busca LDAP falhou: %s" % conn.result)
    finally:
        conn.unbind()
    return "Conexao LDAP OK (%s:%s)." % (settings.host, settings.port)


def authenticate_ldap_user(username: str, password: str) -> dict | None:
    """Valida usuario/senha no LDAP. Devolve atributos basicos ou None."""
    username = (username or "").strip()
    if not username or password is None or password == "":
        return None
    settings = get_ldap_settings()
    if settings is None or not is_ldap_configured():
        return None

    user_filter = _build_user_filter(settings.user_filter, settings.login_attr, username)
    try:
        service = _service_connection(settings)
    except LdapUnavailable:
        raise

    try:
        found = service.search(
            search_base=settings.base_dn,
            search_filter=user_filter,
            search_scope=SUBTREE,
            attributes=[settings.login_attr, "cn", "mail", "givenName", "sn", "displayName"],
            size_limit=1,
        )
        if not found or not service.entries:
            return None
        entry = service.entries[0]
        user_dn = entry.entry_dn
    except LDAPException as error:
        try:
            from core.app_logging import log_app_error

            log_app_error(
                source="ldap",
                message="Falha na busca LDAP",
                level="error",
                username=username[:150],
                detail=str(error),
            )
        except Exception:  # noqa: BLE001
            pass
        raise LdapUnavailable("Falha na busca LDAP: %s" % error) from error
    finally:
        try:
            service.unbind()
        except Exception:  # noqa: BLE001
            pass

    try:
        user_conn = Connection(
            _server(settings),
            user=user_dn,
            password=password,
            auto_bind=True,
            receive_timeout=10,
        )
    except LDAPException:
        return None
    try:
        attrs = entry.entry_attributes_as_dict

        def first(name: str) -> str:
            values = attrs.get(name) or []
            return str(values[0]).strip() if values else ""

        display = first("displayName") or first("cn")
        given = first("givenName")
        sn = first("sn")
        if display and not given:
            parts = display.split(None, 1)
            given = parts[0]
            sn = parts[1] if len(parts) > 1 else sn
        return {
            "username": username,
            "dn": user_dn,
            "email": first("mail"),
            "first_name": given[:150],
            "last_name": sn[:150],
        }
    finally:
        try:
            user_conn.unbind()
        except Exception:  # noqa: BLE001
            pass
