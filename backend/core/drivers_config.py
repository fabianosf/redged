"""Load encrypted ERP connection settings from ged-openrio/drivers/conf2.

Decrypted erp.dat (JSON) fields observed in production bundle:
  sgbd, servidor, usuario, senha, porta, service name  (Oracle)
Optional nested object mariadb/mysql with the same keys for GED MariaDB (10.1.1.29:3306).
"""

from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from core.legacy_config import MariaDbConfig, merge_env_file


class DriversConfigError(Exception):
    pass


DEFAULT_MARIADB_HOST = "10.1.1.29"
DEFAULT_MARIADB_PORT = 3306
DEFAULT_MARIADB_DATABASE = "GED_DB"


@dataclass(frozen=True)
class OracleDriversConfig:
    host: str
    port: int
    service: str
    user: str
    password: str

    def env_lines(self) -> dict[str, str]:
        return {
            "ORACLE_ENABLED": "1",
            "ORACLE_HOST": self.host,
            "ORACLE_PORT": str(self.port),
            "ORACLE_SERVICE": self.service,
            "ORACLE_USER": self.user,
            "ORACLE_PASSWORD": self.password,
        }


@dataclass(frozen=True)
class DriversConfig:
    oracle: OracleDriversConfig | None
    mariadb: MariaDbConfig | None
    raw_sgbd: str | None = None

    def env_lines(self, drivers_root: Path, instant_client_dir: Path | None) -> dict[str, str]:
        lines: dict[str, str] = {
            "REDGED_DRIVERS_ROOT": str(drivers_root.resolve()),
        }
        if instant_client_dir and instant_client_dir.is_dir():
            lines["ORACLE_INSTANT_CLIENT_DIR"] = str(instant_client_dir.resolve())
        if self.mariadb:
            lines.update(self.mariadb.env_lines())
            lines["REDGED_LEGACY_AUTH"] = "1"
        if self.oracle:
            lines.update(self.oracle.env_lines())
        return lines


def default_drivers_paths(repo_root: Path) -> dict[str, Path]:
    root = repo_root / "drivers"
    conf = root / "conf2"
    return {
        "drivers_root": root,
        "key_file": conf / "chave.key",
        "erp_file": conf / "erp.dat",
        "erp_bd_file": conf / "erp_BD.dat",
    }


def resolve_drivers_root(explicit: str, backend_base: Path) -> Path:
    if explicit:
        return Path(explicit).resolve()
    env_root = os.environ.get("REDGED_DRIVERS_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    return (backend_base.parent.parent / "drivers").resolve()


def load_fernet_key(path: Path) -> bytes:
    if not path.is_file():
        raise DriversConfigError("Chave Fernet ausente: %s" % path)
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        raise DriversConfigError("Arquivo de chave vazio: %s" % path)
    return raw.encode("ascii")


def decrypt_erp_dat(ciphertext: str, key: bytes) -> str:
    token = (ciphertext or "").strip()
    if not token:
        raise DriversConfigError("erp.dat vazio.")
    try:
        return Fernet(key).decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as error:
        raise DriversConfigError("Falha ao descriptografar erp.dat (chave invalida?).") from error


def _normalize_sgbd(value: str) -> str:
    return (value or "").strip().lower()


def _pick_str(data: dict, *keys: str) -> str:
    for key in keys:
        if key in data and data[key] is not None:
            return str(data[key]).strip()
    return ""


def _pick_port(data: dict, default: int = 1521) -> int:
    raw = _pick_str(data, "porta", "port", "PORT")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _parse_oracle_block(data: dict) -> OracleDriversConfig | None:
    sgbd = _normalize_sgbd(_pick_str(data, "sgbd", "SGBD", "tipo"))
    if sgbd and sgbd not in ("oracle",):
        return None
    host = _pick_str(data, "servidor", "server", "host", "HOST")
    user = _pick_str(data, "usuario", "user", "USER")
    password = _pick_str(data, "senha", "password", "PASSWORD")
    service = _pick_str(data, "service name", "service_name", "service", "SERVICE", "sid", "SID")
    if not all([host, user, service]):
        return None
    return OracleDriversConfig(
        host=host,
        port=_pick_port(data, 1521),
        service=service,
        user=user,
        password=password,
    )


def _parse_mariadb_block(data: dict) -> MariaDbConfig | None:
    sgbd = _normalize_sgbd(_pick_str(data, "sgbd", "SGBD", "tipo"))
    if sgbd in ("oracle",):
        return None
    host = _pick_str(data, "servidor", "server", "host", "HOST") or DEFAULT_MARIADB_HOST
    user = _pick_str(data, "usuario", "user", "USER")
    password = _pick_str(data, "senha", "password", "PASSWORD")
    database = _pick_str(data, "database", "banco", "dbname", "DATABASE") or DEFAULT_MARIADB_DATABASE
    port = _pick_port(data, DEFAULT_MARIADB_PORT)
    if sgbd in ("mysql", "mariadb", "maria"):
        if not user:
            return None
        return MariaDbConfig(
            host=host,
            port=port,
            user=user,
            password=password,
            database=database,
        )
    if user and password:
        return MariaDbConfig(
            host=host,
            port=port,
            user=user,
            password=password,
            database=database,
        )
    return None


def parse_decrypted_payload(text: str) -> DriversConfig:
    text = (text or "").strip()
    if not text:
        raise DriversConfigError("Payload descriptografado vazio.")

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise DriversConfigError("Payload nao e JSON valido.") from error

    if not isinstance(payload, dict):
        raise DriversConfigError("Payload JSON deve ser um objeto.")

    oracle = _parse_oracle_block(payload)
    mariadb = _parse_mariadb_block(payload)

    for nested_key in ("mariadb", "mysql", "MariaDB", "MySQL", "ged"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict) and mariadb is None:
            nested_copy = dict(nested)
            if "sgbd" not in nested_copy:
                nested_copy["sgbd"] = "MariaDB"
            mariadb = _parse_mariadb_block(nested_copy)

    if mariadb is None and oracle is not None:
        mariadb = MariaDbConfig(
            host=DEFAULT_MARIADB_HOST,
            port=DEFAULT_MARIADB_PORT,
            user="",
            password="",
            database=DEFAULT_MARIADB_DATABASE,
        )

    raw_sgbd = _pick_str(payload, "sgbd", "SGBD") or None
    if oracle is None and mariadb is None:
        raise DriversConfigError("Nenhuma conexao Oracle ou MariaDB reconhecida no payload.")

    return DriversConfig(oracle=oracle, mariadb=mariadb, raw_sgbd=raw_sgbd)


def load_drivers_config(
    key_path: Path,
    erp_path: Path,
) -> DriversConfig:
    key = load_fernet_key(key_path)
    ciphertext = erp_path.read_text(encoding="utf-8", errors="replace")
    plaintext = decrypt_erp_dat(ciphertext, key)
    return parse_decrypted_payload(plaintext)


def detect_instant_client_dir(drivers_root: Path) -> Path | None:
    system = platform.system().lower()
    if system == "windows":
        candidate = (
            drivers_root
            / "oracle_win"
            / "oracle"
            / "instantclient_21_14"
        )
    else:
        candidate = drivers_root / "oracle_linux" / "instantclient_21_1"
    return candidate if candidate.is_dir() else None


def masked_summary(config: DriversConfig) -> str:
    lines: list[str] = []
    if config.raw_sgbd:
        lines.append("sgbd: %s" % config.raw_sgbd)
    if config.oracle:
        lines.append(
            "Oracle: %s@%s:%s/%s (senha: ***)"
            % (
                config.oracle.user,
                config.oracle.host,
                config.oracle.port,
                config.oracle.service,
            )
        )
    if config.mariadb:
        user = config.mariadb.user or "(nao definido no erp.dat; use .env ou erp atualizado)"
        lines.append(
            "MariaDB: %s@%s:%s/%s (senha: %s)"
            % (
                user,
                config.mariadb.host,
                config.mariadb.port,
                config.mariadb.database,
                "***" if config.mariadb.password else "(nao definida)",
            )
        )
    return "\n".join(lines)


def apply_mariadb_host_override(config: DriversConfig, host: str, port: int) -> DriversConfig:
    if config.mariadb is None:
        return config
    m = config.mariadb
    updated = MariaDbConfig(
        host=host or m.host,
        port=port or m.port,
        user=m.user,
        password=m.password,
        database=m.database,
    )
    return DriversConfig(oracle=config.oracle, mariadb=updated, raw_sgbd=config.raw_sgbd)


def build_drivers_env_updates(
    config: DriversConfig,
    drivers_root: Path,
    instant_client_dir: Path | None,
    mariadb_host_override: str = "",
) -> dict[str, str]:
    host = mariadb_host_override.strip() or DEFAULT_MARIADB_HOST
    config = apply_mariadb_host_override(config, host, DEFAULT_MARIADB_PORT)
    updates = config.env_lines(drivers_root, instant_client_dir)
    if config.mariadb and not config.mariadb.user:
        updates.pop("DATABASE_URL", None)
        updates.pop("MARIADB_PASSWORD", None)
        updates.pop("MARIADB_USER", None)
        updates["MARIADB_HOST"] = host
        updates["MARIADB_PORT"] = str(DEFAULT_MARIADB_PORT)
        updates["MARIADB_DATABASE"] = DEFAULT_MARIADB_DATABASE
        updates["REDGED_USE_MARIADB"] = "1"
        updates["REDGED_LEGACY_AUTH"] = "1"
    return updates


def import_drivers_to_env(
    env_path: Path,
    config: DriversConfig,
    drivers_root: Path,
    instant_client_dir: Path | None,
    mariadb_host_override: str = "",
) -> dict[str, str]:
    updates = build_drivers_env_updates(
        config, drivers_root, instant_client_dir, mariadb_host_override
    )
    merge_env_file(env_path, updates)
    return updates
