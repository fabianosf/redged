from django.db.models import Q
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .integration_secrets import SecretsConfigurationError
from .integration_service import (
    get_integration_config,
    integration_status_payload,
    is_oracle_configured,
    parse_test_guia_allowlist,
    save_ldap_config,
    save_oracle_config,
    save_scanner_config,
)
from .integrations.ldap_auth import (
    LdapConfigError,
    LdapUnavailable,
    is_ldap_configured,
    test_ldap_connection,
)
from .integrations.legacy_swift import swift_status_for_api
from .integrations.oracle_globus import (
    GUIA_SEARCH_MAX_DAYS,
    GUIA_SEARCH_MAX_ROWS,
    OracleUnavailable,
    fetch_funcionario_by_matricula,
    fetch_funcionario_prontuario,
    fetch_guia_by_codigo,
    fetch_guias_por_arrecadacao,
    fetch_guias_por_viagem,
    invalidate_pool,
    map_funcionario_row,
    map_funcionario_prontuario,
    map_guia_row,
    ping_oracle,
    search_guias,
)
from .integrations.wasabi_storage import (
    WasabiConfigurationError,
    WasabiKeyError,
    assert_key_under_prefix,
    build_object_key,
    build_recommended_iam_policy,
    check_wasabi_permissions_detail,
    delete_object,
    get_wasabi_settings,
    head_object_info,
    is_probable_wasabi_key,
    is_wasabi_configured,
    list_objects_page,
    ping_wasabi,
    ping_wasabi_detail,
)
from .guide_registration import (
    STATUS_CONCLUIDA,
    STATUS_DUPLICADA,
    STATUS_REGISTRADA,
    _status_record,
)
from .models import Department, Guia, LoteDeGuia, ScanDocument
from .departments import ensure_can, ensure_can_guia, scope_by_department
from .module_permissions import ensure_module
from .permissions import GEDAdminPermission, GEDGroupPermission


_LOCAL_GUIA_IN_CHUNK = 800
_MISSING_GUIDES_DEFAULT_PAGE_SIZE = 50
_MISSING_GUIDES_MAX_PAGE_SIZE = 200


def _local_guia_codes_among(codes) -> set[str]:
    """Quais dos `codes` (Oracle) ja existem em Guia — lookup indexado, sem full scan.

    Mesma regra do GED antigo (`SELECT ... FROM guia WHERE guia = ?`), em lote via IN.
    LoteDeGuia nao conta.
    """
    unique = [code for code in {str(c or "").strip() for c in codes} if code]
    if not unique:
        return set()
    found: set[str] = set()
    for start in range(0, len(unique), _LOCAL_GUIA_IN_CHUNK):
        chunk = unique[start : start + _LOCAL_GUIA_IN_CHUNK]
        found.update(
            Guia.objects.filter(guia__in=chunk).values_list("guia", flat=True)
        )
    return found


def _parse_missing_guides_page(query_params) -> tuple[int, int]:
    try:
        page = int(str(query_params.get("page", "1") or "1").strip())
    except ValueError as error:
        raise ValueError("page invalido.") from error
    try:
        page_size = int(
            str(
                query_params.get("page_size", str(_MISSING_GUIDES_DEFAULT_PAGE_SIZE))
                or str(_MISSING_GUIDES_DEFAULT_PAGE_SIZE)
            ).strip()
        )
    except ValueError as error:
        raise ValueError("page_size invalido.") from error
    if page < 1:
        raise ValueError("page deve ser >= 1.")
    if page_size < 1:
        raise ValueError("page_size deve ser >= 1.")
    page_size = min(page_size, _MISSING_GUIDES_MAX_PAGE_SIZE)
    return page, page_size


def _missing_guide_item(row: dict) -> dict:
    return {
        "guia": str(row.get("cod_guia") or ""),
        "dat_viagem_guia": row.get("dat_viagem_guia"),
        "nome_motorista": row.get("nomefunc"),
        "codfunc": row.get("codfunc"),
        "prefixoveic": row.get("prefixoveic"),
        "placaatualveic": row.get("placaatualveic"),
        "linha": str(row.get("codigolinha") or ""),
    }


def _paginate_missing_guides(oracle_rows: list, page: int, page_size: int) -> dict:
    codes = [str(row.get("cod_guia") or "") for row in oracle_rows]
    present = _local_guia_codes_among(codes)
    missing = [
        _missing_guide_item(row)
        for row in oracle_rows
        if str(row.get("cod_guia") or "") and str(row.get("cod_guia") or "") not in present
    ]
    total_ausentes = len(missing)
    pages = max(1, (total_ausentes + page_size - 1) // page_size) if total_ausentes else 1
    if page > pages:
        page = pages
    start = (page - 1) * page_size
    return {
        "nao_digitalizadas": missing[start : start + page_size],
        "total_oracle": len(oracle_rows),
        "total_ausentes": total_ausentes,
        "page": page,
        "pages": pages,
        "page_size": page_size,
    }


@api_view(["GET"])
@permission_classes([GEDAdminPermission])
def integration_status(request):
    payload = integration_status_payload()
    # Mostra o estado real ao abrir a tela (timeout curto via ORACLE_CONNECT_TIMEOUT).
    payload["oracle"]["connected"] = (
        ping_oracle() if payload["oracle"]["configured"] else None
    )
    wasabi = payload.get("wasabi") or {}
    if wasabi.get("enabled") and wasabi.get("configured"):
        payload["wasabi"]["reachable"] = ping_wasabi()
    else:
        payload["wasabi"]["reachable"] = None
    payload["swift_legado"] = swift_status_for_api()
    return Response(payload)


@api_view(["PUT"])
@permission_classes([GEDAdminPermission])
def integration_oracle_save(request):
    try:
        save_oracle_config(request.data)
    except SecretsConfigurationError as error:
        return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    invalidate_pool()
    payload = integration_status_payload()
    payload["oracle"]["connected"] = (
        ping_oracle() if payload["oracle"]["configured"] else False
    )
    return Response(payload)


@api_view(["PUT"])
@permission_classes([GEDAdminPermission])
def integration_ldap_save(request):
    try:
        save_ldap_config(request.data)
    except SecretsConfigurationError as error:
        return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    except LdapConfigError as error:
        return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    payload = integration_status_payload()
    return Response(payload)


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_ldap_test(request):
    if not is_ldap_configured():
        return Response(
            {"detail": "LDAP nao configurado. Informe host, BaseDN e bind (se ativo)."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        detail = test_ldap_connection()
    except LdapConfigError as error:
        return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    except LdapUnavailable as error:
        return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"detail": detail, "ok": True})


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_oracle_test(request):
    invalidate_pool()
    if not is_oracle_configured():
        return Response(
            {"detail": "Oracle nao configurado.", "connected": False},
            status=status.HTTP_400_BAD_REQUEST,
        )
    connected = ping_oracle()
    if not connected:
        return Response(
            {
                "detail": (
                    "Nao foi possivel conectar ao Oracle. Verifique VPN/rede interna, "
                    "host, porta, service name e credenciais."
                ),
                "connected": False,
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return Response({"connected": True, "detail": "Conexao Oracle estabelecida."})


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_wasabi_test(request):
    if not is_wasabi_configured():
        return Response(
            {
                "detail": "Wasabi nao configurado. Verifique REDGED_WASABI_* no backend/.env.",
                "ok": False,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    result = ping_wasabi_detail()
    if not result.get("ok"):
        return Response(
            {"ok": False, "detail": result.get("detail", "Falha ao acessar Wasabi.")},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    permissions = check_wasabi_permissions_detail()
    policy = None
    try:
        settings = get_wasabi_settings()
        if settings is not None:
            policy = build_recommended_iam_policy(settings)
    except WasabiConfigurationError:
        policy = None
    detail = result.get("detail", "Bucket Wasabi acessivel.")
    if not permissions.get("delete_object"):
        detail += (
            " ATENCAO: DeleteObject negado — apagar no app exige politica IAM "
            "(Integracao → Politica IAM recomendada)."
        )
    return Response(
        {
            "ok": True,
            "detail": detail,
            "bucket": result.get("bucket", ""),
            "permissions": permissions,
            "iam_policy": policy,
        }
    )


@api_view(["GET"])
@permission_classes([GEDAdminPermission])
def integration_wasabi_iam_policy(request):
    if not is_wasabi_configured():
        return Response(
            {"detail": "Wasabi nao configurado."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        settings = get_wasabi_settings()
    except WasabiConfigurationError as error:
        return Response({"detail": str(error)}, status=400)
    if settings is None:
        return Response({"detail": "Wasabi nao configurado."}, status=400)
    permissions = check_wasabi_permissions_detail(settings)
    policy = build_recommended_iam_policy(settings)
    return Response(
        {
            "bucket": settings.bucket,
            "key_prefix": settings.key_prefix,
            "region": settings.region,
            "endpoint_url": settings.endpoint_url,
            "permissions": permissions,
            "iam_policy": policy,
            "instrucoes": (
                "Wasabi Console → Access Keys → sub-usuario da REDGED_WASABI_ACCESS_KEY_ID "
                "→ Policies → anexe esta politica JSON (ou equivalente). "
                "Aguarde 1–2 min e clique Testar Wasabi de novo."
            ),
        }
    )


@api_view(["GET"])
@permission_classes([GEDAdminPermission])
def integration_wasabi_verify(request):
    guia_code = str(request.query_params.get("guia", "")).strip()
    if not guia_code:
        return Response({"detail": "Informe o parametro guia."}, status=400)
    if not is_wasabi_configured():
        return Response(
            {"detail": "Wasabi nao configurado.", "verified": False},
            status=status.HTTP_400_BAD_REQUEST,
        )
    record = Guia.objects.filter(guia=guia_code).order_by("-id").first()
    if record is None:
        return Response(
            {
                "detail": "Guia nao encontrada na base definitiva.",
                "guia": guia_code,
                "verified": False,
            },
            status=status.HTTP_404_NOT_FOUND,
        )
    wasabi_key = (record.arquivo or "").strip()
    if not wasabi_key:
        return Response(
            {
                "detail": "Guia sem chave Wasabi (campo arquivo vazio).",
                "guia": guia_code,
                "verified": False,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    if wasabi_key.replace("\\", "/").startswith("media/") or ":\\" in wasabi_key:
        return Response(
            {
                "detail": (
                    "Esta guia ainda referencia arquivo local, nao chave Wasabi. "
                    "Envie o lote com Wasabi ligado."
                ),
                "guia": guia_code,
                "wasabi_key": wasabi_key,
                "verified": False,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    info = head_object_info(wasabi_key)
    payload = {
        "guia": guia_code,
        "wasabi_key": info.get("wasabi_key") or wasabi_key,
        "bucket": info.get("bucket", ""),
        "verified": bool(info.get("verified")),
        "exists": bool(info.get("exists")),
        "content_length": info.get("content_length"),
        "last_modified": info.get("last_modified"),
        "detail": info.get("detail", ""),
    }
    if not info.get("exists"):
        return Response(payload, status=status.HTTP_404_NOT_FOUND)
    return Response(payload)


@api_view(["GET"])
@permission_classes([GEDAdminPermission])
def integration_wasabi_objects(request):
    if not is_wasabi_configured():
        return Response(
            {"detail": "Wasabi nao configurado.", "ok": False},
            status=status.HTTP_400_BAD_REQUEST,
        )
    prefix_suffix = str(request.query_params.get("prefix", "")).strip()
    try:
        max_keys = int(request.query_params.get("max_keys", "50"))
    except (TypeError, ValueError):
        max_keys = 50
    continuation_token = str(request.query_params.get("continuation_token", "")).strip()
    result = list_objects_page(
        prefix_suffix=prefix_suffix,
        max_keys=max_keys,
        continuation_token=continuation_token,
    )
    if not result.get("ok"):
        return Response(result, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(result)


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_wasabi_delete_object(request):
    if not is_wasabi_configured():
        return Response(
            {"detail": "Wasabi nao configurado.", "ok": False},
            status=status.HTTP_400_BAD_REQUEST,
        )
    raw_key = str(request.data.get("key", "")).strip()
    if not raw_key:
        return Response({"detail": "Informe a chave (key) do objeto."}, status=400)
    try:
        key = assert_key_under_prefix(raw_key)
    except WasabiConfigurationError as error:
        return Response({"detail": str(error), "ok": False}, status=400)
    except WasabiKeyError as error:
        return Response({"detail": str(error), "ok": False}, status=403)

    result = delete_object(key)
    guia_updated = Guia.objects.filter(arquivo=key).update(arquivo="")
    detail = result.get("detail") or ""
    if guia_updated and result.get("removed"):
        detail = (
            "%s Referencia Wasabi limpa em %s guia(s) na base definitiva."
            % (detail, guia_updated)
        ).strip()

    removed = bool(result.get("removed"))
    already_gone = "ausente" in (detail or "").lower()
    access_denied = bool(result.get("access_denied"))
    if access_denied:
        detail = (
            "Sem permissao DeleteObject no Wasabi. Inclua s3:DeleteObject na politica IAM "
            "desta chave de acesso."
        )
    ok = removed or already_gone
    status_code = status.HTTP_200_OK if ok else status.HTTP_502_BAD_GATEWAY
    if access_denied:
        status_code = status.HTTP_403_FORBIDDEN
    return Response(
        {
            "ok": ok,
            "removed": removed,
            "access_denied": access_denied,
            "key": key,
            "guia_referencias_limpas": guia_updated if removed else 0,
            "detail": detail,
        },
        status=status_code,
    )


def _request_flag(value, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _delete_scan_document_row(document: ScanDocument) -> None:
    if document.arquivo:
        document.arquivo.delete(save=False)
    document.delete()


def _wasabi_key_matches_guia(object_key: str, guia_code: str) -> bool:
    key = (object_key or "").strip()
    if not key:
        return False
    if guia_code in key:
        return True
    name = key.rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return stem == guia_code or name.startswith(guia_code)


def _wasabi_keys_for_test_guia(guia_code: str, lote_id: int | None) -> list[str]:
    """Chaves provaveis para esta guia (evita nomes genericos tipo Guia_2.pdf)."""
    keys: list[str] = []
    definitive = Guia.objects.filter(guia=guia_code).order_by("-id").first()
    if definitive:
        arquivo = (definitive.arquivo or "").strip()
        if is_probable_wasabi_key(arquivo) and _wasabi_key_matches_guia(arquivo, guia_code):
            keys.append(arquivo)
    if lote_id is not None:
        for row in LoteDeGuia.objects.filter(guia=guia_code, lote_id=lote_id).only(
            "arquivo"
        ):
            arquivo = (row.arquivo or "").strip()
            if is_probable_wasabi_key(arquivo) and _wasabi_key_matches_guia(
                arquivo, guia_code
            ):
                keys.append(arquivo)
    if not keys and lote_id is not None and is_wasabi_configured():
        try:
            settings = get_wasabi_settings()
        except WasabiConfigurationError:
            settings = None
        if settings is not None:
            try:
                keys.append(
                    build_object_key(
                        lote_id=lote_id,
                        filename="%s.pdf" % guia_code,
                        settings=settings,
                    )
                )
            except Exception:  # noqa: BLE001
                pass
    seen = set()
    ordered: list[str] = []
    for key in keys:
        normalized = key.strip().lstrip("/")
        if normalized and normalized not in seen:
            seen.add(normalized)
            ordered.append(normalized)
    return ordered


def _try_delete_wasabi_keys(keys: list[str]) -> dict:
    """Tenta apagar uma chave por vez; para em sucesso ou AccessDenied."""
    result = {
        "removed": False,
        "access_denied": False,
        "tried_keys": [],
        "wasabi_key": "",
        "detail": "",
    }
    if not keys:
        result["detail"] = "Nenhuma chave Wasabi identificada para esta guia."
        return result
    for key in keys:
        result["tried_keys"].append(key)
        attempt = delete_object(key)
        if attempt.get("removed"):
            result["removed"] = True
            result["wasabi_key"] = key
            result["detail"] = "PDF removido do Wasabi (%s)." % key
            return result
        if attempt.get("access_denied"):
            result["access_denied"] = True
            result["wasabi_key"] = key
            result["detail"] = attempt.get("detail") or "Sem permissao DeleteObject."
            return result
        if "ausente" in (attempt.get("detail") or "").lower():
            continue
    result["detail"] = (
        "Nenhum PDF correspondente encontrado no Wasabi (ou ja removido)."
    )
    return result


LIBERAR_REENVIO_LOTE_MAX = 100


def _liberar_guia_reenvio_payload(
    guia_code: str,
    lote_id: int | None,
    remover_do_lote: bool,
) -> dict:
    wasabi_keys = _wasabi_keys_for_test_guia(guia_code, lote_id)
    wasabi_attempt = _try_delete_wasabi_keys(wasabi_keys)
    wasabi_removed = bool(wasabi_attempt.get("removed"))

    removed_count, _ = Guia.objects.filter(guia=guia_code).delete()

    documentos_removidos = 0
    lote_guias_removidas = 0
    reverted = 0
    if remover_do_lote:
        guide_qs = LoteDeGuia.objects.filter(guia=guia_code)
        if lote_id is not None:
            guide_qs = guide_qs.filter(lote_id=lote_id)
        for guide in guide_qs:
            for document in ScanDocument.objects.filter(guia_vinculada=guide):
                _delete_scan_document_row(document)
                documentos_removidos += 1
            guide.delete()
            lote_guias_removidas += 1
    else:
        registrada = _status_record(STATUS_REGISTRADA, "#10b981")
        lote_qs = LoteDeGuia.objects.filter(guia=guia_code).filter(
            Q(status__name=STATUS_DUPLICADA) | Q(status__name=STATUS_CONCLUIDA)
        )
        if lote_id is not None:
            lote_qs = lote_qs.filter(lote_id=lote_id)
        reverted = lote_qs.update(status=registrada)

    not_found = (
        removed_count == 0
        and reverted == 0
        and documentos_removidos == 0
        and lote_guias_removidas == 0
        and not wasabi_removed
    )

    detail_parts = []
    if removed_count:
        detail_parts.append(
            f"Removida(s) {removed_count} linha(s) na base definitiva (Guia)."
        )
    if remover_do_lote:
        if documentos_removidos:
            detail_parts.append(
                f"{documentos_removidos} documento(s) removido(s) deste lote."
            )
        if lote_guias_removidas:
            detail_parts.append(
                f"{lote_guias_removidas} guia(s) do lote apagada(s) da lista."
            )
    elif reverted:
        detail_parts.append(
            f"{reverted} guia(s) do lote voltaram para Registrada (podem ser reenviadas)."
        )
    if wasabi_removed:
        detail_parts.append(wasabi_attempt.get("detail") or "PDF removido do Wasabi.")
    elif wasabi_attempt.get("access_denied"):
        detail_parts.append(
            "No Wasabi: a chave de acesso nao tem permissao DeleteObject. "
            "O PDF pode continuar no bucket — inclua s3:DeleteObject na politica IAM "
            "ou apague pelo painel Wasabi / Integracao → Objetos no bucket."
        )
    elif wasabi_keys and not wasabi_removed:
        detail_parts.append(wasabi_attempt.get("detail") or "Wasabi nao alterado.")

    local_ok = (
        removed_count > 0
        or reverted > 0
        or documentos_removidos > 0
        or lote_guias_removidas > 0
    )
    if not_found:
        detail = (
            "Nada alterado: guia ausente na base definitiva, Wasabi "
            "sem objeto removido e nenhum documento/guia do lote encontrado."
        )
    else:
        detail = " ".join(detail_parts) if detail_parts else "Nada alterado."

    return {
        "ok": local_ok and not not_found,
        "not_found": not_found,
        "guia": guia_code,
        "lote_id": lote_id,
        "remover_do_lote": remover_do_lote,
        "guia_definitiva_removida": removed_count > 0,
        "guia_definitiva_removidas": removed_count,
        "lote_guias_revertidas": reverted,
        "documentos_removidos": documentos_removidos,
        "lote_guias_removidas": lote_guias_removidas,
        "wasabi_removido": wasabi_removed,
        "wasabi_access_denied": bool(wasabi_attempt.get("access_denied")),
        "wasabi_key": wasabi_attempt.get("wasabi_key")
        or (wasabi_keys[0] if wasabi_keys else ""),
        "detail": detail,
    }


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_guia_liberar_reenvio(request):
    """Remove envio de guia de teste (allowlist): Guia, Wasabi e opcionalmente o card do lote."""
    allowlist = parse_test_guia_allowlist()
    if not allowlist:
        return Response(
            {
                "detail": (
                    "Desfazer envio de teste desligado: configure "
                    "REDGED_TEST_GUIA_NUMEROS no .env (lista separada por virgula)."
                ),
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    guia_code = str(request.data.get("guia", "")).strip()
    if not guia_code:
        return Response({"detail": "Informe o numero da guia."}, status=status.HTTP_400_BAD_REQUEST)
    if guia_code not in allowlist:
        return Response(
            {
                "detail": (
                    "Este numero nao esta na lista de guias de teste "
                    "(REDGED_TEST_GUIA_NUMEROS)."
                ),
                "guia": guia_code,
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    lote_id_raw = request.data.get("lote_id")
    lote_id = None
    if lote_id_raw not in (None, ""):
        try:
            lote_id = int(lote_id_raw)
        except (TypeError, ValueError):
            return Response({"detail": "lote_id invalido."}, status=status.HTTP_400_BAD_REQUEST)

    remover_do_lote = _request_flag(request.data.get("remover_do_lote"), default=True)
    if remover_do_lote and lote_id is None:
        return Response(
            {"detail": "Informe lote_id para remover a guia deste lote."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    payload = _liberar_guia_reenvio_payload(guia_code, lote_id, remover_do_lote)
    if payload["not_found"]:
        payload["ok"] = False
        payload["guia_definitiva_removida"] = False
        return Response(payload, status=status.HTTP_404_NOT_FOUND)

    payload.pop("not_found", None)
    return Response(payload)


@api_view(["POST"])
@permission_classes([GEDAdminPermission])
def integration_guia_liberar_reenvio_lote(request):
    """Remove em lote guias de teste (allowlist) do lote e da base definitiva."""
    allowlist = parse_test_guia_allowlist()
    if not allowlist:
        return Response(
            {
                "detail": (
                    "Desfazer envio de teste desligado: configure "
                    "REDGED_TEST_GUIA_NUMEROS no .env (lista separada por virgula)."
                ),
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    lote_id_raw = request.data.get("lote_id")
    try:
        lote_id = int(lote_id_raw)
    except (TypeError, ValueError):
        return Response({"detail": "Informe lote_id valido."}, status=status.HTTP_400_BAD_REQUEST)

    raw_guias = request.data.get("guias")
    if not isinstance(raw_guias, list) or not raw_guias:
        return Response(
            {"detail": "Informe a lista guias (numeros de guia)."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    guia_codes: list[str] = []
    seen = set()
    for raw in raw_guias:
        code = str(raw or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        guia_codes.append(code)
    if not guia_codes:
        return Response({"detail": "Nenhum numero de guia valido."}, status=status.HTTP_400_BAD_REQUEST)
    if len(guia_codes) > LIBERAR_REENVIO_LOTE_MAX:
        return Response(
            {
                "detail": "Maximo de %d guias por requisicao." % LIBERAR_REENVIO_LOTE_MAX,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    remover_do_lote = _request_flag(request.data.get("remover_do_lote"), default=True)

    results = []
    ok_count = 0
    failed_count = 0
    for guia_code in guia_codes:
        if guia_code not in allowlist:
            results.append(
                {
                    "guia": guia_code,
                    "ok": False,
                    "status": "forbidden",
                    "detail": (
                        "Numero fora da lista de guias de teste "
                        "(REDGED_TEST_GUIA_NUMEROS)."
                    ),
                }
            )
            failed_count += 1
            continue
        payload = _liberar_guia_reenvio_payload(guia_code, lote_id, remover_do_lote)
        not_found = payload.pop("not_found", False)
        if not_found:
            results.append(
                {
                    "guia": guia_code,
                    "ok": False,
                    "status": "not_found",
                    "detail": payload.get("detail"),
                }
            )
            failed_count += 1
        elif payload.get("ok"):
            results.append(
                {
                    "guia": guia_code,
                    "ok": True,
                    "status": "ok",
                    "detail": payload.get("detail"),
                    "documentos_removidos": payload.get("documentos_removidos", 0),
                    "lote_guias_removidas": payload.get("lote_guias_removidas", 0),
                }
            )
            ok_count += 1
        else:
            results.append(
                {
                    "guia": guia_code,
                    "ok": False,
                    "status": "failed",
                    "detail": payload.get("detail"),
                }
            )
            failed_count += 1

    return Response(
        {
            "lote_id": lote_id,
            "remover_do_lote": remover_do_lote,
            "summary": {
                "total": len(guia_codes),
                "ok": ok_count,
                "failed": failed_count,
                "skipped": 0,
            },
            "results": results,
        }
    )


@api_view(["GET", "PUT"])
@permission_classes([GEDAdminPermission])
def integration_scanner_config(request):
    if request.method == "GET":
        config = get_integration_config()
        return Response(
            {
                "default_scanner_device": config.default_scanner_device,
                "scanimage_bin": config.scanimage_bin,
            }
        )
    save_scanner_config(request.data)
    config = get_integration_config()
    return Response(
        {
            "default_scanner_device": config.default_scanner_device,
            "scanimage_bin": config.scanimage_bin,
        }
    )


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def oracle_guia_lookup(request):
    ensure_can_guia(request.user, "ler")
    guia = str(request.query_params.get("guia", "")).strip()
    if not guia:
        return Response({"detail": "Informe o parametro guia."}, status=400)
    try:
        rows = fetch_guia_by_codigo(guia)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)
    return Response({"results": [map_guia_row(row) for row in rows]})


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def oracle_funcionario_lookup(request):
    ensure_can_guia(request.user, "ler")
    matricula = str(request.query_params.get("matricula", "")).strip()
    empresa = str(request.query_params.get("empresa", "")).strip()
    if not matricula:
        return Response({"detail": "Informe o parametro matricula."}, status=400)
    try:
        rows = fetch_funcionario_by_matricula(matricula, empresa or None)
        if not rows and empresa:
            # A empresa digitada na guia legada nem sempre bate com o codigo do Globus.
            rows = fetch_funcionario_by_matricula(matricula)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)
    return Response({"results": [map_funcionario_row(row) for row in rows]})


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def oracle_funcionario_prontuario_lookup(request):
    department = str(request.query_params.get("department", "")).strip()
    if not department.isdigit() or len(department) > 10 or not Department.objects.filter(pk=int(department)).exists():
        return Response({"detail": "Informe um departamento válido."}, status=400)
    department_id = int(department)
    ensure_module(request.user, "acervo", "write", department_id=department_id)
    ensure_can(request.user, "criar", department_id)
    matricula = str(request.query_params.get("matricula", "")).strip()
    try:
        rows = fetch_funcionario_prontuario(matricula)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)
    if len(rows) > 20:
        return Response({"detail": "Há mais de 20 funcionários com essa matrícula. Solicite a verificação no Globus."}, status=409)
    response = Response({"results": [map_funcionario_prontuario(row) for row in rows]})
    response["Cache-Control"] = "no-store"
    return response


def _guia_search_period(query_params):
    raw_start = str(query_params.get("data_inicial", "")).strip()
    raw_end = str(query_params.get("data_final", "")).strip()
    start = parse_date(raw_start) if raw_start else None
    end = parse_date(raw_end) if raw_end else None
    if raw_start and start is None:
        raise ValueError("Data inicial invalida. Use o formato YYYY-MM-DD.")
    if raw_end and end is None:
        raise ValueError("Data final invalida. Use o formato YYYY-MM-DD.")
    # Uma data so vira um unico dia.
    start = start or end
    end = end or start
    if start is None:
        return None, None
    if end < start:
        raise ValueError("A data final deve ser igual ou posterior a data inicial.")
    if (end - start).days + 1 > GUIA_SEARCH_MAX_DAYS:
        raise ValueError(
            "Periodo maximo de %d dias por busca no Oracle." % GUIA_SEARCH_MAX_DAYS
        )
    return start, end


def _redged_guide_situation(user, codes):
    """Indica, por numero de guia, se ela ja foi digitalizada no RedGED."""
    definitive = {}
    for guide in (
        Guia.objects.filter(guia__in=codes).select_related("caixa").order_by("-id")
    ):
        definitive.setdefault(guide.guia, guide)
    in_conference = {}
    lot_guides = scope_by_department(
        LoteDeGuia.objects.filter(guia__in=codes).select_related("lote", "status"),
        user,
        "lote__department",
    ).order_by("-id")
    for guide in lot_guides:
        in_conference.setdefault(guide.guia, guide)
    return definitive, in_conference


def _local_guide_search_row(guide):
    """Linha da tela Guias vinda só do MariaDB, quando o Oracle não devolve o número."""
    arquivo = (guide.arquivo or "").strip()
    return {
        "id": "local-%s" % guide.id,
        "guia": guide.guia,
        "empresa": guide.empresa or "",
        "data_guia": guide.data_guia.isoformat() if guide.data_guia else "",
        "linha": guide.linha or "",
        "carro": guide.carro or "",
        "placa": guide.placa or "",
        "matricula_motorista": guide.matricula_motorista or "",
        "nome_motorista": guide.nome_motorista or "",
        "situacao": "digitalizada" if arquivo else "nao_digitalizada",
        "guia_id": guide.id,
        "arquivo": arquivo,
        "caixa_nome": guide.caixa.caixa if guide.caixa_id else "",
    }


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def oracle_guia_search(request):
    """Busca guias no Oracle Globus com os filtros da tela Guias."""
    ensure_can_guia(request.user, "ler")
    params = request.query_params
    guia = str(params.get("guia", "")).strip()
    if len(guia) > 25:
        return Response({"detail": "Numero de guia invalido."}, status=400)
    text_filters = {}
    for name in ("linha", "matricula", "motorista", "carro"):
        value = str(params.get(name, "")).strip()
        if len(value) > 60:
            return Response({"detail": "Filtro %s muito longo." % name}, status=400)
        if value:
            text_filters[name] = value
    try:
        start, end = _guia_search_period(params)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    if not guia and start is None:
        return Response(
            {
                "detail": "Informe o numero da guia ou um periodo (data inicial/final) "
                "para consultar o Oracle."
            },
            status=400,
        )
    try:
        oracle_rows = search_guias(
            guia=guia,
            data_inicial=start,
            data_final=end,
            text_filters=text_filters,
            max_rows=GUIA_SEARCH_MAX_ROWS + 1,
        )
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)

    truncated = len(oracle_rows) > GUIA_SEARCH_MAX_ROWS
    oracle_rows = oracle_rows[:GUIA_SEARCH_MAX_ROWS]
    codes = {str(row.get("cod_guia") or "") for row in oracle_rows} - {""}
    definitive, in_conference = _redged_guide_situation(request.user, codes)

    results = []
    for index, row in enumerate(oracle_rows):
        item = map_guia_row(row)
        travel_date = item.get("data_guia")
        item["data_guia"] = travel_date.date().isoformat() if hasattr(travel_date, "date") else travel_date
        item["id"] = "%s-%d" % (item["guia"], index)
        local = definitive.get(item["guia"])
        lot_guide = in_conference.get(item["guia"])
        if local is not None:
            item["situacao"] = "digitalizada"
            item["guia_id"] = local.id
            item["arquivo"] = local.arquivo
            item["caixa_nome"] = local.caixa.caixa if local.caixa_id else ""
        elif lot_guide is not None:
            item["situacao"] = "em_conferencia"
            item["lote_id"] = lot_guide.lote_id
            item["lote_nome"] = lot_guide.lote.nome_do_lote if lot_guide.lote_id else ""
            item["status_nome"] = lot_guide.status.name if lot_guide.status_id else ""
        else:
            item["situacao"] = "nao_digitalizada"
        results.append(item)

    if guia and guia not in {item["guia"] for item in results}:
        local = (
            Guia.objects.filter(guia=guia).select_related("caixa").order_by("-id").first()
        )
        if local is not None:
            results.append(_local_guide_search_row(local))

    return Response(
        {
            "results": results,
            "total": len(results),
            "truncated": truncated,
            "limit": GUIA_SEARCH_MAX_ROWS,
            "digitalizadas": sum(1 for item in results if item["situacao"] == "digitalizada"),
        }
    )


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def missing_guides_by_travel(request):
    ensure_module(request.user, "guias_nao_digitalizadas", "read")
    ensure_can_guia(request.user, "ler")
    travel_date = parse_date(str(request.query_params.get("data_inicial", "")))
    empresa = str(request.query_params.get("empresa", "")).strip()
    if travel_date is None or not empresa:
        return Response(
            {"detail": "Informe data_inicial (YYYY-MM-DD) e empresa."},
            status=400,
        )
    try:
        page, page_size = _parse_missing_guides_page(request.query_params)
        oracle_rows = fetch_guias_por_viagem(travel_date, empresa)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)

    payload = _paginate_missing_guides(oracle_rows, page, page_size)
    payload["data_inicial"] = travel_date.isoformat()
    payload["empresa"] = empresa
    return Response(payload)


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def missing_guides_by_collection(request):
    ensure_module(request.user, "guias_nao_digitalizadas", "read")
    ensure_can_guia(request.user, "ler")
    collection_date = parse_date(str(request.query_params.get("data", "")))
    local_arrec = str(request.query_params.get("local", "")).strip()
    if collection_date is None or not local_arrec:
        return Response(
            {"detail": "Informe data (YYYY-MM-DD) e local."},
            status=400,
        )
    try:
        page, page_size = _parse_missing_guides_page(request.query_params)
        oracle_rows = fetch_guias_por_arrecadacao(collection_date, local_arrec)
    except ValueError as error:
        return Response({"detail": str(error)}, status=400)
    except OracleUnavailable as error:
        return Response({"detail": str(error)}, status=503)

    payload = _paginate_missing_guides(oracle_rows, page, page_size)
    payload["data"] = collection_date.isoformat()
    payload["local"] = local_arrec
    return Response(payload)
