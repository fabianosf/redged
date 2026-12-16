"""
Consultas read-only ao Oracle Globus (schema globus.*).

Este modulo expoe apenas SELECT parametrizados; credenciais ficam em
IntegrationConfig / variaveis ORACLE_* — nao substituem login do app (MariaDB).
"""

import os
import re
from datetime import date
from typing import Any

from ..integration_service import OracleSettings, get_oracle_settings
from .oracle_client import ensure_oracle_client_initialized

_pool = None
_cached_pool_signature = None


class OracleUnavailable(RuntimeError):
    pass


_GUIA_JOIN = """
FROM (
    SELECT cod_seq_guia, cod_empresa, cod_guia, dat_viagem_guia, dat_prest_contas, cod_local_arr
    FROM globus.t_arr_guia
) a
INNER JOIN (
    SELECT cod_seq_guia, cod_veiculo, cod_intlinha, qtd_hora_ini, qtd_hora_final,
           num_total_passag_filipeta
    FROM globus.t_arr_viagens_guia
) b ON (a.cod_seq_guia = b.cod_seq_guia)
INNER JOIN (
    SELECT cod_seq_guia, codintfunc FROM globus.t_arr_trocas_func
) c ON (a.cod_seq_guia = c.cod_seq_guia)
INNER JOIN (
    SELECT codigoempresa, codintfunc, codfunc, nomefunc FROM globus.flp_funcionarios
) d ON (c.codintfunc = d.codintfunc)
INNER JOIN (
    SELECT codigoveic, prefixoveic, placaatualveic FROM globus.frt_cadveiculos
) e ON (b.cod_veiculo = e.codigoveic)
INNER JOIN (
    SELECT codintlinha, codigolinha, nomelinha FROM globus.bgm_cadlinhas
) f ON (b.cod_intlinha = f.codintlinha)
"""

SQL_GUIA_BY_CODIGO = (
    """
SELECT cod_guia, cod_empresa, dat_viagem_guia, dat_prest_contas, qtd_hora_ini,
       qtd_hora_final, prefixoveic, placaatualveic, codfunc, nomefunc, codigolinha
"""
    + _GUIA_JOIN
    + """
WHERE a.cod_guia = :cod_guia
"""
)

SQL_GUIAS_POR_VIAGEM = (
    """
SELECT cod_guia, cod_empresa, dat_viagem_guia, prefixoveic, placaatualveic,
       codfunc, nomefunc, codigolinha
"""
    + _GUIA_JOIN
    + """
WHERE TRUNC(a.dat_viagem_guia) = TO_DATE(:data_viagem, 'YYYY-MM-DD')
  AND a.cod_empresa = :empresa
"""
)

SQL_GUIAS_POR_ARRECADACAO = (
    """
SELECT cod_guia, cod_empresa, dat_viagem_guia, prefixoveic, placaatualveic,
       codfunc, nomefunc, codigolinha, dat_prest_contas, cod_local_arr
"""
    + _GUIA_JOIN
    + """
WHERE TRUNC(a.dat_prest_contas) = TO_DATE(:data_arrec, 'YYYY-MM-DD')
  AND a.cod_local_arr = :local_arrec
"""
)


GUIA_SEARCH_MAX_ROWS = 500
GUIA_SEARCH_MAX_DAYS = 31

# Filtros de texto da tela Guias: busca "contem" (como o GED legado), sem diferenciar maiusculas.
_GUIA_SEARCH_TEXT_COLUMNS = {
    "linha": "f.codigolinha",
    "matricula": "d.codfunc",
    "motorista": "d.nomefunc",
    "carro": "e.prefixoveic",
}


def _like_contains(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped.upper() + "%"


def build_guia_search_sql(
    *,
    guia: str = "",
    data_inicial: date | None = None,
    data_final: date | None = None,
    text_filters: dict[str, str] | None = None,
    max_rows: int = GUIA_SEARCH_MAX_ROWS,
) -> tuple[str, dict[str, Any]]:
    """Monta o SELECT da busca de guias com binds (nunca concatena valores do usuario)."""
    conditions: list[str] = []
    params: dict[str, Any] = {}
    has_period = data_inicial is not None and data_final is not None
    if has_period:
        conditions.append("a.dat_viagem_guia >= TO_DATE(:data_inicial, 'YYYY-MM-DD')")
        conditions.append("a.dat_viagem_guia < TO_DATE(:data_final, 'YYYY-MM-DD') + 1")
        params["data_inicial"] = data_inicial.strftime("%Y-%m-%d")
        params["data_final"] = data_final.strftime("%Y-%m-%d")
    if guia:
        if has_period:
            conditions.append("UPPER(a.cod_guia) LIKE :cod_guia ESCAPE '\\'")
            params["cod_guia"] = _like_contains(guia)
        else:
            # Sem periodo, so a busca exata usa o indice de cod_guia.
            conditions.append("a.cod_guia = :cod_guia")
            params["cod_guia"] = guia
    for name, value in (text_filters or {}).items():
        column = _GUIA_SEARCH_TEXT_COLUMNS[name]
        conditions.append("UPPER(%s) LIKE :%s ESCAPE '\\'" % (column, name))
        params[name] = _like_contains(value)
    if not conditions:
        raise ValueError("Informe ao menos um filtro.")
    params["max_rows"] = max_rows
    sql = (
        "SELECT * FROM (\n"
        "SELECT DISTINCT cod_guia, cod_empresa, dat_viagem_guia, prefixoveic, placaatualveic,\n"
        "       codfunc, nomefunc, codigolinha\n"
        + _GUIA_JOIN
        + "WHERE "
        + "\n  AND ".join(conditions)
        + "\nORDER BY dat_viagem_guia DESC, cod_guia DESC\n"
        ") WHERE ROWNUM <= :max_rows"
    )
    return sql, params


def search_guias(
    *,
    guia: str = "",
    data_inicial: date | None = None,
    data_final: date | None = None,
    text_filters: dict[str, str] | None = None,
    max_rows: int = GUIA_SEARCH_MAX_ROWS,
) -> list[dict]:
    sql, params = build_guia_search_sql(
        guia=guia,
        data_inicial=data_inicial,
        data_final=data_final,
        text_filters=text_filters,
        max_rows=max_rows,
    )
    return _execute(sql, params)


def _compute_pool_signature(settings: OracleSettings) -> tuple:
    return (
        settings.host,
        settings.port,
        settings.service,
        settings.user,
        settings.use_tcps,
        settings.wallet_dir,
        settings.config_dir,
    )


def _mask_error(message: str) -> str:
    return re.sub(r"(?i)(password|senha)\s*[:=]\s*\S+", r"\1=***", message or "")


def _connect_timeout() -> float:
    try:
        return float(os.environ.get("ORACLE_CONNECT_TIMEOUT", "10"))
    except ValueError:
        return 10.0


def _connect_params(settings: OracleSettings) -> dict[str, Any]:
    params: dict[str, Any] = {
        "user": settings.user,
        "password": settings.password,
    }
    if settings.use_tcps:
        params["dsn"] = settings.service
        if settings.config_dir:
            params["config_dir"] = settings.config_dir
        if settings.wallet_dir:
            params["wallet_location"] = settings.wallet_dir
            params["wallet_password"] = settings.password
    else:
        params["dsn"] = "%s:%s/%s" % (settings.host, settings.port, settings.service)
    return params


def _get_pool():
    global _pool, _cached_pool_signature
    settings = get_oracle_settings()
    if settings is None:
        raise OracleUnavailable(
            "Oracle nao configurado. Um administrador deve informar host, servico, "
            "usuario e senha criptografada."
        )
    signature = _compute_pool_signature(settings)
    if _pool is not None and _cached_pool_signature == signature:
        return _pool, settings

    try:
        import oracledb
    except ImportError as error:
        raise OracleUnavailable(
            "Dependencia oracledb nao instalada no backend."
        ) from error

    ensure_oracle_client_initialized()

    if _pool is not None:
        try:
            _pool.close(force=True)
        except Exception:
            pass
        _pool = None

    try:
        _pool = oracledb.create_pool(
            min=1,
            max=4,
            increment=1,
            tcp_connect_timeout=_connect_timeout(),
            **_connect_params(settings),
        )
    except Exception as error:
        raise OracleUnavailable(
            "Falha ao conectar ao Oracle: %s" % _mask_error(str(error))
        ) from error
    _cached_pool_signature = signature
    return _pool, settings


def invalidate_pool():
    global _pool, _cached_pool_signature
    if _pool is not None:
        try:
            _pool.close(force=True)
        except Exception:
            pass
    _pool = None
    _cached_pool_signature = None


def ping_oracle() -> bool:
    try:
        pool, _ = _get_pool()
        with pool.acquire() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM DUAL")
                cursor.fetchone()
        return True
    except OracleUnavailable:
        return False
    except Exception:
        invalidate_pool()
        return False


def _rows_to_dicts(cursor, rows):
    columns = [column[0].lower() for column in cursor.description]
    return [dict(zip(columns, row)) for row in rows]


def _execute(sql: str, params: dict):
    pool, _ = _get_pool()
    try:
        with pool.acquire() as connection:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                rows = cursor.fetchall()
                return _rows_to_dicts(cursor, rows)
    except OracleUnavailable:
        raise
    except Exception as error:
        raise OracleUnavailable(
            "Erro ao consultar o Oracle: %s" % _mask_error(str(error))
        ) from error


def fetch_guia_by_codigo(cod_guia: str) -> list[dict]:
    code = str(cod_guia or "").strip()
    if not code or len(code) > 255:
        raise ValueError("Numero de guia invalido.")
    return _execute(SQL_GUIA_BY_CODIGO, {"cod_guia": code})


def fetch_guias_por_viagem(travel_date: date, empresa: str) -> list[dict]:
    company = str(empresa or "").strip()
    if not company or len(company) > 32:
        raise ValueError("Empresa invalida.")
    return _execute(
        SQL_GUIAS_POR_VIAGEM,
        {
            "data_viagem": travel_date.strftime("%Y-%m-%d"),
            "empresa": company,
        },
    )


def fetch_guias_por_arrecadacao(collection_date: date, local_arrec: str) -> list[dict]:
    local = str(local_arrec or "").strip()
    if not local or len(local) > 32:
        raise ValueError("Local de arrecadacao invalido.")
    return _execute(
        SQL_GUIAS_POR_ARRECADACAO,
        {
            "data_arrec": collection_date.strftime("%Y-%m-%d"),
            "local_arrec": local,
        },
    )


FUNCIONARIO_MAX_ROWS = 20

# Matricula pode vir com ou sem zeros a esquerda (ex.: "001234" x "1234").
_SQL_FUNC_BY_MATRICULA = """
SELECT * FROM (
SELECT codigoempresa, codfunc, nomefunc
FROM globus.flp_funcionarios
WHERE (TO_CHAR(codfunc) = :matricula
       OR LTRIM(TO_CHAR(codfunc), '0') = LTRIM(:matricula, '0'))
{empresa_filter}
ORDER BY codigoempresa
) WHERE ROWNUM <= :max_rows
"""


def fetch_funcionario_by_matricula(matricula: str, empresa: str | None = None) -> list[dict]:
    code = str(matricula or "").strip()
    if not code or len(code) > 20 or not code.isalnum():
        raise ValueError("Matricula invalida.")
    params: dict[str, Any] = {"matricula": code, "max_rows": FUNCIONARIO_MAX_ROWS}
    empresa_filter = ""
    company = str(empresa or "").strip()
    if company:
        if len(company) > 32:
            raise ValueError("Empresa invalida.")
        empresa_filter = "AND TO_CHAR(codigoempresa) = :empresa"
        params["empresa"] = company
    return _execute(_SQL_FUNC_BY_MATRICULA.format(empresa_filter=empresa_filter), params)


_SQL_FUNC_PRONTUARIO = """
SELECT * FROM (
SELECT codigoempresa, codfunc, nomefunc, localnastofunc, dtnasctofunc,
       endruafunc, endnrfunc, endbairrofunc, endcidadefunc, endcepfunc
FROM globus.flp_funcionarios
WHERE (TO_CHAR(codfunc) = :matricula
       OR LTRIM(TO_CHAR(codfunc), '0') = LTRIM(:matricula, '0'))
ORDER BY codigoempresa, codfunc, nomefunc
) WHERE ROWNUM <= :max_rows
"""


def fetch_funcionario_prontuario(matricula: str) -> list[dict]:
    code = str(matricula or "").strip()
    if not code or len(code) > 20 or not code.isalnum():
        raise ValueError("Matricula invalida.")
    return _execute(_SQL_FUNC_PRONTUARIO, {"matricula": code, "max_rows": FUNCIONARIO_MAX_ROWS + 1})


def map_funcionario_prontuario(row: dict) -> dict:
    def text(key):
        value = row.get(key)
        return str(value).strip() if value is not None else ""

    birth_date = row.get("dtnasctofunc")
    cep = text("endcepfunc")
    if cep.isdigit() and len(cep) <= 8 and int(cep) > 0:
        cep = cep.zfill(8)
        cep = "%s-%s" % (cep[:5], cep[5:])
    else:
        cep = ""
    if birth_date and hasattr(birth_date, "date"):
        birth_date = birth_date.date()
    return {
        **map_funcionario_row(row),
        "local_nascimento": text("localnastofunc"),
        "data_nascimento": birth_date.isoformat() if birth_date else "",
        "endereco": text("endruafunc"),
        "numero_endereco": text("endnrfunc"),
        "bairro": text("endbairrofunc"),
        "cidade": text("endcidadefunc"),
        "cep": cep,
    }


def map_funcionario_row(row: dict) -> dict:
    return {
        "matricula": str(row.get("codfunc") or ""),
        "nome": str(row.get("nomefunc") or "").strip(),
        "empresa": str(row.get("codigoempresa") or ""),
    }


def map_guia_row(row: dict) -> dict:
    return {
        "guia": str(row.get("cod_guia") or ""),
        "empresa": str(row.get("cod_empresa") or ""),
        "data_guia": row.get("dat_viagem_guia"),
        "linha": str(row.get("codigolinha") or ""),
        "carro": str(row.get("prefixoveic") or ""),
        "placa": str(row.get("placaatualveic") or ""),
        "matricula_motorista": str(row.get("codfunc") or ""),
        "nome_motorista": str(row.get("nomefunc") or ""),
    }
