"""Importa metadados LEGADO > GUIAS para GuiaLegado (PDF fica no Wasabi)."""

from __future__ import annotations

import os
import re
from datetime import date, datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.dateparse import parse_date

from core.ged_db_import import GedDbImportError, mariadb_config_from_env
from core.integrations import wasabi_storage
from core.models import Guia, GuiaLegado

BATCH = 1000
CANDIDATE_TABLES = (
    "guias_leg",
    "guia_legado",
    "guia_leg",
    "legado_guia",
    "guia",
)
# Ex.: 124_GUIAMINISTERIAL_04281_20091001_2_73_2015.09.26.16.04.37.pdf
_WASABI_META = re.compile(
    r"^(?P<head>\d+_)?(?P<tipo>[A-Za-z]+)_(?P<caixa>\d{5})_(?P<ymd>\d{8})_",
)


def _as_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _as_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = parse_date(str(value)[:10])
    return parsed


def _as_ano(value, data_viagem):
    raw = _as_str(value)
    if raw.isdigit() and 1900 <= int(raw) <= 2100:
        return int(raw)
    if data_viagem:
        return data_viagem.year
    return None


def _row_to_payload(row: dict) -> dict:
    lower = {str(k).lower(): v for k, v in row.items()}

    def get(*names, default=""):
        for name in names:
            if name in lower and lower[name] is not None:
                return lower[name]
        return default

    data_viagem = _as_date(
        get("data_viagem", "dat_viagem", "data_guia", "data", default=None)
    )
    arquivo = _as_str(get("arquivo", "arquivo1", "nome_arquivo", "file"))
    caixa = _as_str(get("caixa", "caixa_codigo", "caixa_id"))
    return {
        "guia": _as_str(get("guia", "nr_guia", "numero_guia", "cod_guia")) or arquivo or "sem-guia",
        "pag_ini": _as_str(get("pag_ini", "pagina_ini", "pagini")),
        "pag_fim": _as_str(get("pag_fim", "pagina_fim", "pagfim")),
        "empresa": _as_str(get("empresa", "nome_empresa")),
        "data_viagem": data_viagem,
        "linha": _as_str(get("linha")),
        "carro": _as_str(get("carro")),
        "placa": _as_str(get("placa")),
        "matricula_motorista": _as_str(get("matricula_motorista", "matricula", "mat_motorista")),
        "nome_motorista": _as_str(get("nome_motorista", "motorista")),
        "matricula_cobrador": _as_str(get("matricula_cobrador", "matric_c", "mat_cobrador")),
        "nome_cobrador": _as_str(get("nome_cobrador", "cobrador")),
        "caixa": caixa,
        "arquivo": arquivo,
        "ano": _as_ano(get("ano", default=None), data_viagem),
    }


class Command(BaseCommand):
    help = (
        "Importa ou enriquece core_guialegado. "
        "--enrich-from-local atualiza metadados a partir de Guia no DB_REDGED (por arquivo). "
        "Outras origens: GED MySQL, --from-local-guias (insert), --from-wasabi. "
        "PDFs no Wasabi em redged/legado/{arquivo}. Sem --clear no fluxo padrao."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--limit", type=int, default=None)
        parser.add_argument(
            "--table",
            default="",
            help="Tabela de origem no GED_DB (default: auto-detecta).",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Apaga GuiaLegado antes de importar.",
        )
        parser.add_argument(
            "--from-local-guias",
            action="store_true",
            help="Insere metadados de core_guia (DB_REDGED) em GuiaLegado.",
        )
        parser.add_argument(
            "--enrich-from-local",
            action="store_true",
            help=(
                "UPDATE GuiaLegado com metadados de Guia no DB_REDGED "
                "(match por basename de arquivo; nao apaga, nao duplica)."
            ),
        )
        parser.add_argument(
            "--from-wasabi",
            action="store_true",
            help=(
                "Indexa PDFs ja existentes em Wasabi redged/legado/ "
                "(pula arquivo ja presente em GuiaLegado; nao apaga)."
            ),
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]
        if options["clear"] and dry_run:
            raise CommandError("--clear nao pode ser usado com --dry-run.")
        sources = sum(
            bool(options[k])
            for k in ("from_local_guias", "from_wasabi", "enrich_from_local")
        )
        if sources > 1:
            raise CommandError(
                "Use apenas uma origem: --enrich-from-local, --from-local-guias ou --from-wasabi."
            )

        if options["clear"] and not dry_run:
            deleted, _ = GuiaLegado.objects.all().delete()
            self.stdout.write("GuiaLegado limpo: %s removido(s)." % deleted)

        if options["enrich_from_local"]:
            updated = self._enrich_from_local(dry_run=dry_run, limit=limit)
            if dry_run:
                self.stdout.write(
                    self.style.WARNING(
                        "Dry-run enrich: %s GuiaLegado seriam atualizados." % updated
                    )
                )
            else:
                self.stdout.write(
                    self.style.SUCCESS("Enriquecidas %s linha(s) GuiaLegado." % updated)
                )
            return

        if options["from_wasabi"]:
            imported = self._from_wasabi(dry_run=dry_run, limit=limit)
        elif options["from_local_guias"]:
            imported = self._from_local(dry_run=dry_run, limit=limit)
        else:
            imported = self._from_mysql(
                dry_run=dry_run,
                limit=limit,
                table=options["table"].strip(),
            )

        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run: %s linha(s), nada gravado." % imported))
        else:
            self.stdout.write(self.style.SUCCESS("Importadas %s guia(s) legado." % imported))

    @staticmethod
    def _arquivo_basename(arquivo: str) -> str:
        return (arquivo or "").strip().replace("\\", "/").rsplit("/", 1)[-1]

    def _payload_from_guia(self, guide: Guia) -> dict:
        caixa_nome = guide.caixa.caixa if guide.caixa_id else ""
        arquivo = self._arquivo_basename(guide.arquivo or "")
        return {
            "guia": guide.guia or "",
            "pag_ini": "",
            "pag_fim": "",
            "empresa": guide.empresa or "",
            "data_viagem": guide.data_guia,
            "linha": guide.linha or "",
            "carro": guide.carro or "",
            "placa": guide.placa or "",
            "matricula_motorista": guide.matricula_motorista or "",
            "nome_motorista": guide.nome_motorista or "",
            "matricula_cobrador": "",
            "nome_cobrador": "",
            "caixa": caixa_nome or "",
            "arquivo": arquivo,
            "ano": guide.data_guia.year if guide.data_guia else None,
        }

    def _enrich_from_local(self, *, dry_run: bool, limit: int | None) -> int:
        """UPDATE GuiaLegado com metadados de Guia (DB_REDGED), match por arquivo.

        Usa UPDATE JOIN no MariaDB (milhoes de Guia; lote ORM seria lento demais).
        """
        from django.db import connection

        self.stdout.write("Enrich: Guia -> GuiaLegado (DB_REDGED), match por arquivo (SQL).")
        limit_sql = " LIMIT %d" % int(limit) if limit else ""

        count_sql = (
            "SELECT COUNT(*) FROM core_guialegado gl "
            "INNER JOIN core_guia g ON g.arquivo = gl.arquivo "
            "WHERE gl.arquivo <> ''"
            + ((" AND gl.id IN (SELECT id FROM (SELECT id FROM core_guialegado ORDER BY id%s) t)" % limit_sql) if limit else "")
        )
        # Simpler count when limited: restrict gl by id range via subquery
        if limit:
            count_sql = (
                "SELECT COUNT(*) FROM ("
                " SELECT gl.id FROM core_guialegado gl "
                " INNER JOIN core_guia g ON g.arquivo = gl.arquivo "
                " WHERE gl.arquivo <> '' ORDER BY gl.id LIMIT %d"
                ") x" % int(limit)
            )
        else:
            count_sql = (
                "SELECT COUNT(*) FROM core_guialegado gl "
                "INNER JOIN core_guia g ON g.arquivo = gl.arquivo "
                "WHERE gl.arquivo <> ''"
            )

        with connection.cursor() as cursor:
            cursor.execute(count_sql)
            matched = int(cursor.fetchone()[0] or 0)
            self.stdout.write("Matches por arquivo: %s" % matched)
            if dry_run:
                return matched

            if limit:
                update_sql = """
                UPDATE core_guialegado gl
                INNER JOIN (
                    SELECT id FROM core_guialegado ORDER BY id LIMIT %s
                ) lim ON lim.id = gl.id
                INNER JOIN core_guia g ON g.arquivo = gl.arquivo
                LEFT JOIN core_caixa c ON c.id = g.caixa_id
                SET
                    gl.guia = COALESCE(NULLIF(g.guia, ''), gl.guia),
                    gl.empresa = COALESCE(g.empresa, ''),
                    gl.data_viagem = g.data_guia,
                    gl.linha = COALESCE(g.linha, ''),
                    gl.carro = COALESCE(g.carro, ''),
                    gl.placa = COALESCE(g.placa, ''),
                    gl.matricula_motorista = COALESCE(g.matricula_motorista, ''),
                    gl.nome_motorista = COALESCE(g.nome_motorista, ''),
                    gl.caixa = COALESCE(c.caixa, ''),
                    gl.ano = YEAR(g.data_guia),
                    gl.updated_at = NOW(6)
                WHERE gl.arquivo <> ''
                """
                cursor.execute(update_sql, [int(limit)])
            else:
                update_sql = """
                UPDATE core_guialegado gl
                INNER JOIN core_guia g ON g.arquivo = gl.arquivo
                LEFT JOIN core_caixa c ON c.id = g.caixa_id
                SET
                    gl.guia = COALESCE(NULLIF(g.guia, ''), gl.guia),
                    gl.empresa = COALESCE(g.empresa, ''),
                    gl.data_viagem = g.data_guia,
                    gl.linha = COALESCE(g.linha, ''),
                    gl.carro = COALESCE(g.carro, ''),
                    gl.placa = COALESCE(g.placa, ''),
                    gl.matricula_motorista = COALESCE(g.matricula_motorista, ''),
                    gl.nome_motorista = COALESCE(g.nome_motorista, ''),
                    gl.caixa = COALESCE(c.caixa, ''),
                    gl.ano = YEAR(g.data_guia),
                    gl.updated_at = NOW(6)
                WHERE gl.arquivo <> ''
                """
                cursor.execute(update_sql)
            updated = cursor.rowcount
            # Fallback: match por numero da guia quando arquivo nao bate
            if limit:
                fallback_sql = """
                UPDATE core_guialegado gl
                INNER JOIN (
                    SELECT id FROM core_guialegado ORDER BY id LIMIT %s
                ) lim ON lim.id = gl.id
                INNER JOIN core_guia g ON g.guia = gl.guia AND g.guia <> ''
                LEFT JOIN core_caixa c ON c.id = g.caixa_id
                SET
                    gl.empresa = COALESCE(g.empresa, ''),
                    gl.data_viagem = COALESCE(gl.data_viagem, g.data_guia),
                    gl.linha = IF(gl.linha = '', COALESCE(g.linha, ''), gl.linha),
                    gl.carro = IF(gl.carro = '', COALESCE(g.carro, ''), gl.carro),
                    gl.placa = IF(gl.placa = '', COALESCE(g.placa, ''), gl.placa),
                    gl.matricula_motorista = IF(gl.matricula_motorista = '', COALESCE(g.matricula_motorista, ''), gl.matricula_motorista),
                    gl.nome_motorista = IF(gl.nome_motorista = '', COALESCE(g.nome_motorista, ''), gl.nome_motorista),
                    gl.caixa = IF(gl.caixa = '', COALESCE(c.caixa, ''), gl.caixa),
                    gl.ano = COALESCE(gl.ano, YEAR(g.data_guia)),
                    gl.updated_at = NOW(6)
                WHERE gl.empresa = ''
                """
                cursor.execute(fallback_sql, [int(limit)])
            else:
                fallback_sql = """
                UPDATE core_guialegado gl
                INNER JOIN core_guia g ON g.guia = gl.guia AND g.guia <> ''
                LEFT JOIN core_caixa c ON c.id = g.caixa_id
                SET
                    gl.empresa = COALESCE(g.empresa, ''),
                    gl.data_viagem = COALESCE(gl.data_viagem, g.data_guia),
                    gl.linha = IF(gl.linha = '', COALESCE(g.linha, ''), gl.linha),
                    gl.carro = IF(gl.carro = '', COALESCE(g.carro, ''), gl.carro),
                    gl.placa = IF(gl.placa = '', COALESCE(g.placa, ''), gl.placa),
                    gl.matricula_motorista = IF(gl.matricula_motorista = '', COALESCE(g.matricula_motorista, ''), gl.matricula_motorista),
                    gl.nome_motorista = IF(gl.nome_motorista = '', COALESCE(g.nome_motorista, ''), gl.nome_motorista),
                    gl.caixa = IF(gl.caixa = '', COALESCE(c.caixa, ''), gl.caixa),
                    gl.ano = COALESCE(gl.ano, YEAR(g.data_guia)),
                    gl.updated_at = NOW(6)
                WHERE gl.empresa = ''
                """
                cursor.execute(fallback_sql)
            updated += max(cursor.rowcount, 0)
        self.stdout.write("SQL rowcount (arquivo+fallback guia): %s" % updated)
        return max(updated, matched)

    def _from_local(self, *, dry_run: bool, limit: int | None) -> int:
        qs = Guia.objects.select_related("caixa").order_by("id")
        if limit:
            qs = qs[:limit]
        batch = []
        imported = 0
        for guide in qs.iterator(chunk_size=BATCH):
            payload = self._payload_from_guia(guide)
            if dry_run:
                imported += 1
                continue
            batch.append(GuiaLegado(**payload))
            if len(batch) >= BATCH:
                GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
                imported += len(batch)
                batch = []
                self.stdout.write("… %s" % imported)
        if batch and not dry_run:
            GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
            imported += len(batch)
        elif dry_run:
            pass
        return imported

    def _payload_from_wasabi_name(self, filename: str) -> dict:
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        match = _WASABI_META.match(filename)
        caixa = ""
        ano = None
        data_viagem = None
        if match:
            caixa = match.group("caixa") or ""
            ymd = match.group("ymd") or ""
            if len(ymd) == 8 and ymd.isdigit():
                try:
                    data_viagem = date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
                    ano = data_viagem.year
                except ValueError:
                    data_viagem = None
        return {
            "guia": stem[:255],
            "pag_ini": "",
            "pag_fim": "",
            "empresa": "",
            "data_viagem": data_viagem,
            "linha": "",
            "carro": "",
            "placa": "",
            "matricula_motorista": "",
            "nome_motorista": "",
            "matricula_cobrador": "",
            "nome_cobrador": "",
            "caixa": caixa,
            "arquivo": filename,
            "ano": ano,
        }

    def _from_wasabi(self, *, dry_run: bool, limit: int | None) -> int:
        if not wasabi_storage.is_wasabi_configured():
            raise CommandError("Wasabi nao configurado.")
        settings = wasabi_storage.get_wasabi_settings()
        if settings is None:
            raise CommandError("Wasabi nao configurado.")
        folder = os.environ.get("REDGED_WASABI_LEGACY_PREFIX", "legado").strip().strip("/")
        prefix = "%s%s/" % (settings.key_prefix or "", folder) if folder else (settings.key_prefix or "")
        self.stdout.write("Origem Wasabi: s3://%s/%s" % (settings.bucket, prefix))

        existing = set(
            GuiaLegado.objects.exclude(arquivo="")
            .values_list("arquivo", flat=True)
            .iterator(chunk_size=BATCH)
        )
        client = wasabi_storage._s3_client(settings)
        imported = 0
        skipped = 0
        batch = []
        token = None
        while True:
            kwargs = {"Bucket": settings.bucket, "Prefix": prefix, "MaxKeys": 1000}
            if token:
                kwargs["ContinuationToken"] = token
            response = client.list_objects_v2(**kwargs)
            for obj in response.get("Contents") or []:
                key = (obj.get("Key") or "").strip()
                if not key or key.endswith("/"):
                    continue
                name = key.replace("\\", "/").rsplit("/", 1)[-1]
                if not name.lower().endswith(".pdf"):
                    continue
                if name in existing:
                    skipped += 1
                    continue
                if dry_run:
                    imported += 1
                    if limit and imported >= limit:
                        self.stdout.write("Pulados (ja no indice): %s" % skipped)
                        return imported
                    continue
                batch.append(GuiaLegado(**self._payload_from_wasabi_name(name)))
                existing.add(name)
                if len(batch) >= BATCH:
                    with transaction.atomic():
                        GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
                    imported += len(batch)
                    batch = []
                    self.stdout.write("… %s (pulados %s)" % (imported, skipped))
                if limit and imported + len(batch) >= limit:
                    break
            if limit and (imported >= limit or imported + len(batch) >= limit):
                break
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")

        if batch and not dry_run:
            if limit:
                batch = batch[: max(0, limit - imported)]
            if batch:
                with transaction.atomic():
                    GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
                imported += len(batch)
        self.stdout.write("Pulados (ja no indice): %s" % skipped)
        return imported

    def _from_mysql(self, *, dry_run: bool, limit: int | None, table: str) -> int:
        try:
            import pymysql
            from pymysql.cursors import SSDictCursor
        except ImportError as error:
            raise CommandError("pymysql nao instalado no ambiente.") from error

        try:
            cfg = mariadb_config_from_env()
        except GedDbImportError as error:
            raise CommandError(str(error)) from error

        host_override = os.environ.get("GED_SOURCE_HOST", "").strip()
        if not host_override and not os.environ.get("MARIADB_HOST", "").strip():
            # Fallback legado documentado no appconfig do GED antigo
            cfg.host = cfg.host or "10.1.5.29"

        conn = pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset="utf8mb4",
            cursorclass=SSDictCursor,
            connect_timeout=15,
            read_timeout=600,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW TABLES")
                tables = {list(row.values())[0] for row in cur.fetchall()}
            chosen = table or next((name for name in CANDIDATE_TABLES if name in tables), "")
            if not chosen:
                raise CommandError(
                    "Nenhuma tabela candidata (%s) em %s. Use --table."
                    % (", ".join(CANDIDATE_TABLES), cfg.database)
                )
            if chosen not in tables:
                raise CommandError("Tabela %s nao existe em %s." % (chosen, cfg.database))
            self.stdout.write("Origem: %s.%s @ %s" % (cfg.database, chosen, cfg.host))

            sql = "SELECT * FROM `%s`" % chosen
            if limit:
                sql += " LIMIT %d" % int(limit)

            imported = 0
            batch = []
            with conn.cursor() as cur:
                cur.execute(sql)
                while True:
                    rows = cur.fetchmany(BATCH)
                    if not rows:
                        break
                    for row in rows:
                        payload = _row_to_payload(row)
                        if dry_run:
                            imported += 1
                            continue
                        batch.append(GuiaLegado(**payload))
                        if len(batch) >= BATCH:
                            with transaction.atomic():
                                GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
                            imported += len(batch)
                            batch = []
                            self.stdout.write("… %s" % imported)
            if batch and not dry_run:
                with transaction.atomic():
                    GuiaLegado.objects.bulk_create(batch, batch_size=BATCH)
                imported += len(batch)
            return imported
        finally:
            conn.close()
