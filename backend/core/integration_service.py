import os
from dataclasses import dataclass

from django.db import transaction

from .integration_secrets import SecretsConfigurationError, decrypt_secrets, encrypt_secrets
from .integrations.wasabi_storage import wasabi_status_for_api
from .models import IntegrationConfig


@dataclass
class OracleSettings:
    enabled: bool
    host: str
    port: int
    service: str
    user: str
    password: str
    use_tcps: bool
    wallet_dir: str
    config_dir: str


def get_integration_config() -> IntegrationConfig:
    config, _ = IntegrationConfig.objects.get_or_create(pk=1)
    return config


def _read_secrets(config: IntegrationConfig) -> dict:
    if not config.secrets_ciphertext:
        return {}
    try:
        return decrypt_secrets(config.secrets_ciphertext)
    except SecretsConfigurationError:
        return {}


def _merge_secret(config: IntegrationConfig, key: str, value: str | None, *, clear: bool = False) -> None:
    secrets = _read_secrets(config)
    if clear:
        secrets.pop(key, None)
    elif value:
        secrets[key] = value
    else:
        return
    if secrets:
        config.secrets_ciphertext = encrypt_secrets(secrets)
    else:
        config.secrets_ciphertext = None


def _password_from_env() -> str:
    return os.environ.get("ORACLE_PASSWORD", "").strip()


def get_oracle_settings() -> OracleSettings | None:
    config = IntegrationConfig.objects.filter(pk=1).first()
    if config is None or not config.oracle_enabled:
        return None

    password = ""
    if config.secrets_ciphertext:
        try:
            secrets = decrypt_secrets(config.secrets_ciphertext)
            password = str(secrets.get("oracle_password") or "").strip()
        except SecretsConfigurationError:
            password = ""

    if not password:
        password = _password_from_env()

    host = (config.oracle_host or os.environ.get("ORACLE_HOST", "")).strip()
    service = (config.oracle_service or os.environ.get("ORACLE_SERVICE", "")).strip()
    user = (config.oracle_user or os.environ.get("ORACLE_USER", "")).strip()
    port_raw = config.oracle_port or os.environ.get("ORACLE_PORT", "1521")
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = 1521

    if not all([host, service, user, password]):
        return None

    wallet_dir = (
        config.oracle_wallet_dir or os.environ.get("ORACLE_WALLET_DIR", "")
    ).strip()
    config_dir = (
        config.oracle_config_dir or os.environ.get("ORACLE_CONFIG_DIR", "")
    ).strip()

    return OracleSettings(
        enabled=True,
        host=host,
        port=port,
        service=service,
        user=user,
        password=password,
        use_tcps=config.oracle_use_tcps,
        wallet_dir=wallet_dir,
        config_dir=config_dir,
    )


def is_oracle_configured() -> bool:
    return get_oracle_settings() is not None


def get_default_scanner_device() -> str:
    config = get_integration_config()
    device = (config.default_scanner_device or "").strip()
    if device:
        return device
    return os.environ.get("REDGED_DEFAULT_SCANNER_DEVICE", "").strip()


def _parse_escl_url_list(raw: str) -> list[str]:
    urls: list[str] = []
    for part in raw.replace("\n", ",").replace(";", ",").split(","):
        url = part.strip()
        if url and url not in urls:
            urls.append(url)
    return urls


def get_escl_manual_urls() -> list[str]:
    config = get_integration_config()
    stored = (getattr(config, "escl_manual_urls", None) or "").strip()
    urls = _parse_escl_url_list(stored)
    env_raw = os.environ.get("REDGED_ESCL_MANUAL_URLS", "").strip()
    for url in _parse_escl_url_list(env_raw):
        if url not in urls:
            urls.append(url)
    return urls


def get_escl_network_hosts() -> list[str]:
    config = get_integration_config()
    stored = (getattr(config, "escl_network_hosts", None) or "").strip()
    hosts = _parse_escl_url_list(stored)
    env_raw = os.environ.get("REDGED_ESCL_NETWORK_HOSTS", "").strip()
    for host in _parse_escl_url_list(env_raw):
        if host not in hosts:
            hosts.append(host)
    return hosts


@transaction.atomic
def append_escl_network_hosts(raw_hosts: str) -> list[str]:
    config = get_integration_config()
    stored = (getattr(config, "escl_network_hosts", None) or "").strip()
    merged = _parse_escl_url_list(stored)
    for host in _parse_escl_url_list(raw_hosts):
        if host not in merged:
            merged.append(host)
    config.escl_network_hosts = "\n".join(merged)
    config.save()
    return merged


def get_scanimage_bin() -> str:
    config = get_integration_config()
    binary = (config.scanimage_bin or "").strip()
    if binary:
        return binary
    return os.environ.get("REDGED_SCANIMAGE_BIN", "scanimage").strip() or "scanimage"


def integration_status_payload() -> dict:
    config = get_integration_config()
    settings = get_oracle_settings()
    return {
        "oracle": {
            "enabled": config.oracle_enabled,
            "configured": settings is not None,
            "host": config.oracle_host,
            "port": config.oracle_port,
            "service": config.oracle_service,
            "user": config.oracle_user,
            "use_tcps": config.oracle_use_tcps,
            "wallet_dir": config.oracle_wallet_dir,
            "config_dir": config.oracle_config_dir,
            "password_stored": bool(
                config.secrets_ciphertext or _password_from_env()
            ),
        },
        "scanner": {
            "default_device": config.default_scanner_device,
            "scanimage_bin": get_scanimage_bin(),
            "scanner_backend": (
                config.scanner_backend.strip()
                or os.environ.get("REDGED_SCANNER_BACKEND", "auto").strip()
                or "auto"
            ),
            "naps2_console_path": (
                config.naps2_console_path.strip()
                or os.environ.get("REDGED_NAPS2_CONSOLE", "").strip()
            ),
            "escl_manual_urls": getattr(config, "escl_manual_urls", "") or "",
            "escl_network_hosts": getattr(config, "escl_network_hosts", "") or "",
            "naps2_drivers": os.environ.get(
                "REDGED_NAPS2_DRIVERS", "twain,wia,escl"
            ).strip(),
            "scanner_backends": os.environ.get("REDGED_SCANNER_BACKENDS", "").strip(),
            "escl_mdns_enabled": os.environ.get(
                "REDGED_ESCL_ENABLE_MDNS", ""
            ).strip(),
            "agent_url": os.environ.get(
                "REDGED_AGENT_URL", "http://127.0.0.1:8765"
            ).strip(),
            "agent_download_url": os.environ.get(
                "REDGED_AGENT_DOWNLOAD_URL", ""
            ).strip(),
            "scanner_auto_discovery": os.environ.get(
                "REDGED_SCANNER_AUTO_DISCOVERY", "0"
            ).strip(),
            "scanner_discovery_cache_sec": os.environ.get(
                "REDGED_SCANNER_DISCOVERY_CACHE_SEC", "90"
            ).strip(),
        },
        "wasabi": wasabi_status_for_api(),
        "ldap": {
            "enabled": bool(config.ldap_enabled),
            "configured": bool(
                config.ldap_enabled
                and (config.ldap_host or "").strip()
                and (config.ldap_base_dn or "").strip()
                and (
                    not config.ldap_use_bind
                    or (
                        (config.ldap_bind_dn or "").strip()
                        and bool(_read_secrets(config).get("ldap_password"))
                    )
                )
            ),
            "use_bind": bool(config.ldap_use_bind),
            "password_stored": bool(_read_secrets(config).get("ldap_password")),
        },
    }


@transaction.atomic
def save_oracle_config(data: dict) -> IntegrationConfig:
    config = get_integration_config()
    config.oracle_enabled = bool(data.get("oracle_enabled", config.oracle_enabled))
    for field in (
        "oracle_host",
        "oracle_service",
        "oracle_user",
        "oracle_wallet_dir",
        "oracle_config_dir",
    ):
        if field in data:
            setattr(config, field, str(data.get(field) or "").strip())
    if "oracle_port" in data:
        try:
            config.oracle_port = int(data.get("oracle_port") or 1521)
        except (TypeError, ValueError):
            config.oracle_port = 1521
    if "oracle_use_tcps" in data:
        config.oracle_use_tcps = bool(data.get("oracle_use_tcps"))

    password = str(data.get("oracle_password") or "").strip()
    if password:
        _merge_secret(config, "oracle_password", password)

    config.save()
    return config


@transaction.atomic
def save_ldap_config(data: dict) -> IntegrationConfig:
    from core.integrations.ldap_auth import validate_ldap_user_filter

    config = get_integration_config()
    if "ldap_enabled" in data:
        config.ldap_enabled = bool(data.get("ldap_enabled"))
    for field in (
        "ldap_name",
        "ldap_host",
        "ldap_base_dn",
        "ldap_bind_dn",
        "ldap_user_filter",
        "ldap_login_attr",
    ):
        if field not in data:
            continue
        value = str(data.get(field) or "").strip()
        if field == "ldap_user_filter":
            value = validate_ldap_user_filter(value)
        if value:
            setattr(config, field, value)
    if "ldap_port" in data:
        raw_port = data.get("ldap_port")
        if raw_port is not None and str(raw_port).strip() != "":
            try:
                config.ldap_port = int(raw_port)
            except (TypeError, ValueError):
                pass
    if "ldap_use_bind" in data:
        config.ldap_use_bind = bool(data.get("ldap_use_bind"))
    if config.ldap_user_filter:
        config.ldap_user_filter = validate_ldap_user_filter(config.ldap_user_filter)
    if not config.ldap_user_filter:
        config.ldap_user_filter = "(&(objectClass=user)(sAMAccountName=%s))"
    if not config.ldap_login_attr:
        config.ldap_login_attr = "sAMAccountName"

    clear_password = bool(data.get("ldap_password_clear"))
    password = str(data.get("ldap_password") or "").strip()
    if clear_password:
        _merge_secret(config, "ldap_password", None, clear=True)
    elif password:
        _merge_secret(config, "ldap_password", password)

    config.save()
    return config


@transaction.atomic
def save_scanner_config(data: dict) -> IntegrationConfig:
    config = get_integration_config()
    if "default_scanner_device" in data:
        config.default_scanner_device = str(
            data.get("default_scanner_device") or ""
        ).strip()
    if "scanimage_bin" in data:
        config.scanimage_bin = str(data.get("scanimage_bin") or "").strip()
    if "scanner_backend" in data:
        value = str(data.get("scanner_backend") or "").strip().lower()
        if value in ("auto", "sane", "naps2", "escl", ""):
            config.scanner_backend = value
    if "naps2_console_path" in data:
        config.naps2_console_path = str(data.get("naps2_console_path") or "").strip()
    if "escl_manual_urls" in data:
        config.escl_manual_urls = str(data.get("escl_manual_urls") or "").strip()
    if "escl_network_hosts" in data:
        config.escl_network_hosts = str(data.get("escl_network_hosts") or "").strip()
    config.save()
    return config


def bootstrap_from_env() -> IntegrationConfig:
    config = get_integration_config()
    config.oracle_enabled = os.environ.get("ORACLE_ENABLED", "1") == "1"
    config.oracle_host = os.environ.get("ORACLE_HOST", "").strip()
    config.oracle_service = os.environ.get("ORACLE_SERVICE", "").strip()
    config.oracle_user = os.environ.get("ORACLE_USER", "").strip()
    try:
        config.oracle_port = int(os.environ.get("ORACLE_PORT", "1521"))
    except ValueError:
        config.oracle_port = 1521
    config.oracle_use_tcps = os.environ.get("ORACLE_USE_TCPS", "0") == "1"
    config.oracle_wallet_dir = os.environ.get("ORACLE_WALLET_DIR", "").strip()
    config.oracle_config_dir = os.environ.get("ORACLE_CONFIG_DIR", "").strip()
    config.default_scanner_device = os.environ.get(
        "REDGED_DEFAULT_SCANNER_DEVICE", ""
    ).strip()
    config.scanimage_bin = os.environ.get("REDGED_SCANIMAGE_BIN", "").strip()
    config.scanner_backend = os.environ.get("REDGED_SCANNER_BACKEND", "").strip()
    config.naps2_console_path = os.environ.get("REDGED_NAPS2_CONSOLE", "").strip()
    config.escl_manual_urls = os.environ.get("REDGED_ESCL_MANUAL_URLS", "").strip()
    config.escl_network_hosts = os.environ.get(
        "REDGED_ESCL_NETWORK_HOSTS", ""
    ).strip()

    password = _password_from_env()
    if password:
        _merge_secret(config, "oracle_password", password)

    config.save()
    return config


def parse_test_guia_allowlist() -> frozenset[str]:
    """Numeros de guia autorizados para desfazer envio de teste (REDGED_TEST_GUIA_NUMEROS)."""
    raw = os.environ.get("REDGED_TEST_GUIA_NUMEROS", "").strip()
    if not raw:
        return frozenset()
    return frozenset(part.strip() for part in raw.split(",") if part.strip())
