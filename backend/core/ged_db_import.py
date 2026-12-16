"""One-shot import of legacy GED_DB (MariaDB) rows into RedGED SQLite models."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from django.contrib.auth.models import Group
from django.db import connection, transaction

from core.legacy_config import MariaDbConfig, parse_mysql_uri
from core.models import Caixa, Guia, Lote, LoteDeGuia, Status

BATCH_SIZE = 500
FETCH_BATCH_SIZE = 5000
STREAMING_TABLES = frozenset({"guia", "lote_de_guia"})
OPERATIONAL_TABLES = ("lote_de_guia", "guia", "lote", "caixa", "status")
IMPORT_ORDER = ("status", "caixa", "lote", "guia", "lote_de_guia")


@dataclass
class TableImportStats:
    table: str
    source_count: int
    imported: int = 0


@dataclass
class GedDbImportReport:
    dry_run: bool
    tables: list[TableImportStats] = field(default_factory=list)
    groups_created: int = 0
    groups_existing: int = 0

    def total_imported(self) -> int:
        return sum(item.imported for item in self.tables)


class GedDbImportError(Exception):
    pass


def mariadb_config_from_env() -> MariaDbConfig:
    # Origem explicita (GED_DB legado), separada do banco de destino do app.
    source_host = os.environ.get("GED_SOURCE_HOST", "").strip()
    if source_host:
        try:
            source_port = int(os.environ.get("GED_SOURCE_PORT", "3306"))
        except ValueError:
            source_port = 3306
        return MariaDbConfig(
            host=source_host,
            port=source_port,
            user=os.environ.get("GED_SOURCE_USER", ""),
            password=os.environ.get("GED_SOURCE_PASSWORD", ""),
            database=os.environ.get("GED_SOURCE_DATABASE", "GED_DB"),
        )

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url.startswith("mysql://"):
        return parse_mysql_uri(database_url)

    host = os.environ.get("MARIADB_HOST", "").strip()
    if not host:
        raise GedDbImportError(
            "Defina MARIADB_HOST (e MARIADB_USER/MARIADB_PASSWORD) para importar do GED_DB."
        )
    port_raw = os.environ.get("MARIADB_PORT", "3306")
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = 3306
    return MariaDbConfig(
        host=host,
        port=port,
        user=os.environ.get("MARIADB_USER", "ged-user"),
        password=os.environ.get("MARIADB_PASSWORD", ""),
        database=os.environ.get("MARIADB_DATABASE", "GED_DB"),
    )


def open_ged_source_connection(config: MariaDbConfig):
    try:
        import MySQLdb
        from MySQLdb import cursors
    except ImportError as error:
        raise GedDbImportError(
            "mysqlclient (MySQLdb) e necessario para importar do MariaDB."
        ) from error

    ssl = os.environ.get("MARIADB_SSL", "0") == "1"
    kwargs: dict[str, Any] = {
        "host": config.host,
        "port": config.port,
        "user": config.user,
        "passwd": config.password,
        "db": config.database,
        "charset": "utf8mb4",
        "cursorclass": cursors.DictCursor,
    }
    if ssl:
        kwargs["ssl"] = {"check_hostname": False}
        ca_path = os.environ.get("MARIADB_SSL_CA", "").strip()
        if ca_path:
            kwargs["ssl"] = {"ca": ca_path}
    return MySQLdb.connect(**kwargs)


def _table_count(source_conn, table: str, limit: int | None) -> int:
    with source_conn.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS c FROM `%s`" % table)
        row = cursor.fetchone()
        total = int(row["c"] if isinstance(row, dict) else row[0])
        if limit is not None:
            return min(total, limit)
        return total


def _fetch_rows(source_conn, table: str, limit: int | None) -> list[dict[str, Any]]:
    query = "SELECT * FROM `%s`" % table
    params: tuple[Any, ...] = ()
    if limit is not None:
        query += " LIMIT %s"
        params = (limit,)
    with source_conn.cursor() as cursor:
        cursor.execute(query, params)
        rows = cursor.fetchall()
    return [dict(row) for row in rows]


def _iter_table_rows(
    source_conn, table: str, limit: int | None = None, batch_size: int = FETCH_BATCH_SIZE
):
    last_id = 0
    remaining = limit
    while True:
        chunk = batch_size
        if remaining is not None:
            if remaining <= 0:
                break
            chunk = min(chunk, remaining)
        with source_conn.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM `%s` WHERE id > %%s ORDER BY id ASC LIMIT %%s" % table,
                (last_id, chunk),
            )
            rows = [dict(row) for row in cursor.fetchall()]
        if not rows:
            break
        yield rows
        last_id = max(_as_int(row.get("id")) or last_id for row in rows)
        if remaining is not None:
            remaining -= len(rows)
        if len(rows) < chunk:
            break


def _as_str(value: Any, max_len: int | None = None) -> str:
    if value is None:
        return ""
    text = str(value)
    if max_len is not None:
        return text[:max_len]
    return text


def _as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return None


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def clear_operational_sqlite() -> None:
    LoteDeGuia.objects.all().delete()
    Guia.objects.all().delete()
    Lote.objects.all().delete()
    Caixa.objects.all().delete()
    Status.objects.all().delete()


def _reset_sqlite_sequence(model) -> None:
    table = model._meta.db_table
    max_id = model.objects.order_by("-id").values_list("id", flat=True).first()
    seq = max_id or 0
    if connection.vendor == "mysql":
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE `%s` AUTO_INCREMENT = %%s" % table, [seq + 1]
            )
        return
    if connection.vendor != "sqlite":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE sqlite_sequence SET seq = %s WHERE name = %s",
            [seq, table],
        )


def import_auth_groups(source_conn) -> tuple[int, int]:
    rows = _fetch_rows(source_conn, "auth_group", None)
    created = 0
    existing = 0
    for row in rows:
        name = _as_str(row.get("role")).strip()
        if not name:
            continue
        _, was_created = Group.objects.get_or_create(name=name)
        if was_created:
            created += 1
        else:
            existing += 1
    return created, existing


def _import_status(rows: Iterable[dict[str, Any]]) -> int:
    objects = []
    for row in rows:
        pk = _as_int(row.get("id"))
        if pk is None:
            continue
        objects.append(
            Status(
                id=pk,
                name=_as_str(row.get("name")),
                highlight_color=_as_str(row.get("highlight_color"), 32),
            )
        )
    if not objects:
        return 0
    Status.objects.bulk_create(objects, ignore_conflicts=True)
    _reset_sqlite_sequence(Status)
    return len(objects)


def _import_caixa(rows: Iterable[dict[str, Any]]) -> int:
    objects = []
    for row in rows:
        pk = _as_int(row.get("id"))
        if pk is None:
            continue
        objects.append(
            Caixa(
                id=pk,
                caixa=_as_str(row.get("caixa"), 255),
                localidade=_as_str(row.get("localidade"), 255),
                prateleira=_as_str(row.get("prateleira"), 255),
                created_by_id=None,
            )
        )
    if not objects:
        return 0
    for start in range(0, len(objects), BATCH_SIZE):
        Caixa.objects.bulk_create(objects[start : start + BATCH_SIZE], ignore_conflicts=True)
    _reset_sqlite_sequence(Caixa)
    return len(objects)


def _import_lote(rows: Iterable[dict[str, Any]]) -> int:
    valid_types = {choice.value for choice in Lote.Tipo}
    objects = []
    for row in rows:
        pk = _as_int(row.get("id"))
        if pk is None:
            continue
        tipo = _as_str(row.get("tipo_de_lote"), 16)
        if tipo not in valid_types:
            continue
        caixa_id = _as_int(row.get("caixa_id"))
        objects.append(
            Lote(
                id=pk,
                tipo_de_lote=tipo,
                nome_do_lote=_as_str(row.get("nome_do_lote"), 255),
                caixa_id=caixa_id,
                created_by_id=None,
            )
        )
    if not objects:
        return 0
    for start in range(0, len(objects), BATCH_SIZE):
        Lote.objects.bulk_create(objects[start : start + BATCH_SIZE], ignore_conflicts=True)
    _reset_sqlite_sequence(Lote)
    return len(objects)


def _import_guia(rows: Iterable[dict[str, Any]]) -> int:
    objects = []
    for row in rows:
        pk = _as_int(row.get("id"))
        if pk is None:
            continue
        guia_num = _as_str(row.get("guia"), 255).strip()
        if not guia_num:
            continue
        status_val = row.get("status")
        if status_val is None and "status_id" in row:
            status_val = row.get("status_id")
        objects.append(
            Guia(
                id=pk,
                guia=guia_num,
                arquivo=_as_str(row.get("arquivo"), 1024),
                data_guia=_as_date(row.get("data_guia")),
                empresa=_as_str(row.get("empresa"), 255),
                linha=_as_str(row.get("linha"), 255),
                carro=_as_str(row.get("carro"), 255),
                placa=_as_str(row.get("placa"), 32),
                matricula_motorista=_as_str(row.get("matricula_motorista"), 255),
                nome_motorista=_as_str(row.get("nome_motorista"), 255),
                caixa_id=_as_int(row.get("caixa_id")),
                lote_id=_as_int(row.get("lote_id")),
                status_id=_as_int(status_val),
                created_by_id=None,
            )
        )
    if not objects:
        return 0
    for start in range(0, len(objects), BATCH_SIZE):
        Guia.objects.bulk_create(objects[start : start + BATCH_SIZE], ignore_conflicts=True)
    _reset_sqlite_sequence(Guia)
    return len(objects)


def _import_lote_de_guia(rows: Iterable[dict[str, Any]]) -> int:
    objects = []
    for row in rows:
        pk = _as_int(row.get("id"))
        if pk is None:
            continue
        guia_num = _as_str(row.get("guia"), 255).strip()
        if not guia_num:
            continue
        status_id = _as_int(row.get("status"))
        objects.append(
            LoteDeGuia(
                id=pk,
                guia=guia_num,
                arquivo=_as_str(row.get("arquivo"), 1024),
                data_guia=_as_date(row.get("data_guia")),
                empresa=_as_str(row.get("empresa"), 255),
                linha=_as_str(row.get("linha"), 255),
                carro=_as_str(row.get("carro"), 255),
                placa=_as_str(row.get("placa"), 32),
                matricula_motorista=_as_str(row.get("matricula_motorista"), 255),
                nome_motorista=_as_str(row.get("nome_motorista"), 255),
                caixa_id=_as_int(row.get("caixa_id")),
                lote_id=_as_int(row.get("lote_id")),
                status_id=status_id,
                created_by_id=None,
            )
        )
    if not objects:
        return 0
    for start in range(0, len(objects), BATCH_SIZE):
        LoteDeGuia.objects.bulk_create(
            objects[start : start + BATCH_SIZE], ignore_conflicts=True
        )
    _reset_sqlite_sequence(LoteDeGuia)
    return len(objects)


def _import_guia_stream(source_conn, limit: int | None) -> int:
    total = 0
    for batch in _iter_table_rows(source_conn, "guia", limit):
        total += _import_guia(batch)
    if total:
        _reset_sqlite_sequence(Guia)
    return total


def _import_lote_de_guia_stream(source_conn, limit: int | None) -> int:
    total = 0
    for batch in _iter_table_rows(source_conn, "lote_de_guia", limit):
        total += _import_lote_de_guia(batch)
    if total:
        _reset_sqlite_sequence(LoteDeGuia)
    return total


def import_ged_data(
    *,
    dry_run: bool = False,
    clear: bool = False,
    import_groups: bool = False,
    limit: int | None = None,
    source_conn=None,
) -> GedDbImportReport:
    if clear and connection.vendor != "sqlite":
        raise GedDbImportError("--clear so e permitido com SQLite.")

    owns_connection = source_conn is None
    if owns_connection:
        config = mariadb_config_from_env()
        target = connection.settings_dict
        if (
            connection.vendor == "mysql"
            and config.host == target.get("HOST")
            and str(config.port) == str(target.get("PORT") or 3306)
            and config.database == target.get("NAME")
        ):
            raise GedDbImportError(
                "Origem e destino sao o mesmo banco. Defina GED_SOURCE_* para o GED_DB legado."
            )
        source_conn = open_ged_source_connection(config)

    report = GedDbImportReport(dry_run=dry_run)
    try:
        for table in OPERATIONAL_TABLES:
            count = _table_count(source_conn, table, limit)
            stats = TableImportStats(table=table, source_count=count)
            report.tables.append(stats)

        if dry_run:
            if import_groups:
                group_count = _table_count(source_conn, "auth_group", None)
                report.groups_created = group_count
            return report

        if clear:
            clear_operational_sqlite()

        if import_groups:
            created, existing = import_auth_groups(source_conn)
            report.groups_created = created
            report.groups_existing = existing

        importers = {
            "status": _import_status,
            "caixa": _import_caixa,
            "lote": _import_lote,
        }
        stream_importers = {
            "guia": _import_guia_stream,
            "lote_de_guia": _import_lote_de_guia_stream,
        }
        for table in IMPORT_ORDER:
            stats = next(item for item in report.tables if item.table == table)
            if table in STREAMING_TABLES:
                stats.imported = stream_importers[table](source_conn, limit)
            else:
                rows = _fetch_rows(source_conn, table, limit)
                stats.imported = importers[table](rows)

        return report
    finally:
        if owns_connection and source_conn is not None:
            source_conn.close()
