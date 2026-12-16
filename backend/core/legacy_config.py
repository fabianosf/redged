"""Parse legacy web2py GED configuration (appconfig.ini, db1.py, auth.key)."""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote


MYSQL_URI_RE = re.compile(
    r"^mysql://(?P<user>[^:]+):(?P<password>[^@]+)@(?P<host>[^:/]+)(?::(?P<port>\d+))?/(?P<name>.+)$"
)
ORACLE_DAL_RE = re.compile(
    r'DAL\s*\(\s*["\']oracle://(?P<user>[^/]+)/(?P<password>[^@]+)@'
    r"(?P<host>[^:]+):(?P<port>\d+)/(?P<service>[^\"']+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MariaDbConfig:
    host: str
    port: int
    user: str
    password: str
    database: str

    @property
    def database_url(self) -> str:
        user = quote(self.user, safe="")
        password = quote(self.password, safe="")
        port = self.port or 3306
        return f"mysql://{user}:{password}@{self.host}:{port}/{self.database}"

    def env_lines(self) -> dict[str, str]:
        return {
            "REDGED_USE_MARIADB": "1",
            "DATABASE_URL": self.database_url,
            "MARIADB_HOST": self.host,
            "MARIADB_PORT": str(self.port or 3306),
            "MARIADB_USER": self.user,
            "MARIADB_PASSWORD": self.password,
            "MARIADB_DATABASE": self.database,
        }


@dataclass(frozen=True)
class OracleLegacyConfig:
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


def parse_mysql_uri(uri: str) -> MariaDbConfig | None:
    uri = (uri or "").strip()
    match = MYSQL_URI_RE.match(uri)
    if not match:
        return None
    port_raw = match.group("port")
    return MariaDbConfig(
        host=match.group("host"),
        port=int(port_raw) if port_raw else 3306,
        user=match.group("user"),
        password=match.group("password"),
        database=match.group("name"),
    )


def parse_appconfig_ini(path: Path) -> MariaDbConfig | None:
    if not path.is_file():
        return None
    parser = configparser.ConfigParser()
    parser.read(path, encoding="utf-8")
    if not parser.has_section("db"):
        return None
    uri = parser.get("db", "uri", fallback="").strip()
    if not uri or uri.startswith("#"):
        return None
    return parse_mysql_uri(uri)


def parse_db1_oracle(path: Path) -> OracleLegacyConfig | None:
    if not path.is_file():
        return None
    match = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = ORACLE_DAL_RE.search(line)
        if match:
            break
    if not match:
        return None
    return OracleLegacyConfig(
        host=match.group("host"),
        port=int(match.group("port")),
        service=match.group("service"),
        user=match.group("user"),
        password=match.group("password"),
    )


def read_web2py_auth_key(path: Path) -> str | None:
    if not path.is_file():
        return None
    key = path.read_text(encoding="utf-8", errors="replace").strip()
    return key or None


def default_legacy_paths(repo_root: Path) -> dict[str, Path]:
    ged_app = repo_root / "web2py" / "applications" / "ged"
    return {
        "appconfig": ged_app / "private" / "appconfig.ini",
        "db1": ged_app / "models" / "db1.py",
        "auth_key": ged_app / "private" / "auth.key",
    }


def merge_env_file(env_path: Path, updates: dict[str, str]) -> None:
    lines: list[str] = []
    seen: set[str] = set()
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in line:
                key, _, _ = line.partition("=")
                key = key.strip()
                if key in updates:
                    lines.append(f"{key}={updates[key]}")
                    seen.add(key)
                    continue
            lines.append(line)
    for key, value in updates.items():
        if key not in seen:
            lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
