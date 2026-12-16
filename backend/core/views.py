import json
import csv
import logging
import mimetypes
import os
import re
import tempfile
from datetime import date, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import (
    Case,
    CharField,
    Count,
    DateField,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce, Replace, TruncDate, TruncWeek
from django.db.models.deletion import ProtectedError
from django.http import FileResponse, HttpResponse, JsonResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .digitalization import (
    extract_document_data,
    list_scanners,
    scan_batch_split_pdf,
    scan_pdf,
    scanner_capabilities,
)
from .scanner_backends.composite import canonical_device_id, is_well_formed_scanner_device
from .barcode_pyzbar import get_barcode_status
from .ocr_tesseract import get_ocr_status
from .integration_service import (
    append_escl_network_hosts,
    get_default_scanner_device,
    is_oracle_configured,
)
from .integrations.wasabi_storage import (
    WasabiConfigurationError,
    WasabiObjectNotFound,
    WasabiUploadError,
    wasabi_status_for_api,
)
from .driver_pdf_jobs import get_job, job_pdf_file, start_driver_pdf_job
from .guide_files import (
    MAX_MERGE_GUIDES,
    MAX_PDF_DOWNLOAD_GUIDES,
    MAX_ZIP_GUIDES,
    GuideFileError,
    load_guide_file,
    load_guia_legado_file,
    merge_guide_files,
)
from .station_views import scanner_agent_info
from .department_archive import (
    attach_document_to_folder,
    is_department_document_lote,
    is_pending_document,
    ler_dados_documento,
    reclassify_department_document,
    send_department_documents_lote,
    verify_department_document,
)
from .guide_registration import (
    apply_reading_correction,
    link_document_to_guia,
    preview_registration,
    register_document_guide,
    iter_send_lot_to_database,
    send_lot_to_database,
)
from .integrations.document_classifier import apply_classification_to_scan
from .integrations.document_fields import (
    DOCUMENT_SCHEMAS,
    normalizar_busca_campo,
    schema_para_tipo,
    validar_valores,
)
from .integrations.oracle_globus import (
    OracleUnavailable,
    fetch_guia_by_codigo,
    map_guia_row,
    ping_oracle,
)
from .departments import (
    MSG_GUIA,
    deny_message,
    departments_payload,
    ensure_can,
    ensure_can_guia,
    ensure_can_lote,
    is_app_admin,
    is_guia_tipo,
    log_access,
    operacional_department,
    resolve_report_department_id,
    scope_by_department,
    scope_by_department_for_report,
    user_can,
    user_can_guia,
    user_can_use_app,
    writable_department_choices,
)
from .activity import (
    filter_created_at_range,
    format_activity_line,
    label_for_instance,
    log_activity,
    log_session_event,
)
from .module_permissions import (
    MODULES,
    MODULE_LABELS,
    UI_HIDDEN_MODULES,
    clear_department_group_matrix,
    ensure_module,
    matrix_for_department_group,
    matrix_for_group,
    permissions_payload,
    set_department_group_matrix,
    user_can_module,
)
from .models import (
    AccessLog,
    ActivityLog,
    AppErrorLog,
    Caixa,
    Department,
    DepartmentDocument,
    DepartmentMembership,
    DocumentType,
    Guia,
    GuiaLegado,
    Lote,
    LoteDeGuia,
    ScanDocument,
    Status,
    SubjectFolder,
)
from .permissions import GEDAdminPermission, GEDGroupPermission
from .serializers import (
    AccessLogSerializer,
    ActivityLogSerializer,
    AppErrorLogSerializer,
    CaixaSerializer,
    DepartmentDocumentSerializer,
    DepartmentMembershipSerializer,
    DepartmentSerializer,
    DocumentTypeSerializer,
    GroupSerializer,
    GuiaLegadoSerializer,
    GuiaSerializer,
    LoteDeGuiaSerializer,
    LoteSerializer,
    ManagedUserSerializer,
    ScanDocumentSerializer,
    StatusSerializer,
    SubjectFolderSerializer,
    UserSerializer,
)


MAX_UPLOAD_SIZE = 50 * 1024 * 1024
ALLOWED_UPLOADS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def _safe_upload_name(uploaded_file):
    name = Path(uploaded_file.name.replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if not name or len(name) > 255:
        raise ValidationError({"arquivo": "Nome de arquivo invalido."})
    return name


def _validate_upload(uploaded_file):
    if not uploaded_file:
        raise ValidationError({"arquivo": "Selecione um arquivo para enviar."})
    if uploaded_file.size > MAX_UPLOAD_SIZE:
        raise ValidationError({"arquivo": "O limite por arquivo e de 50 MB."})
    name = _safe_upload_name(uploaded_file)
    extension = Path(name).suffix.lower()
    if extension not in ALLOWED_UPLOADS:
        raise ValidationError(
            {"arquivo": "Envie um PDF ou imagem PNG, JPG ou TIFF."}
        )
    signature = uploaded_file.read(16)
    uploaded_file.seek(0)
    valid_signature = (
        (extension == ".pdf" and signature.startswith(b"%PDF-"))
        or (extension == ".png" and signature.startswith(b"\x89PNG\r\n\x1a\n"))
        or (extension in {".jpg", ".jpeg"} and signature.startswith(b"\xff\xd8\xff"))
        or (
            extension in {".tif", ".tiff"}
            and signature[:4] in {b"II*\x00", b"MM\x00*"}
        )
    )
    if not valid_signature:
        raise ValidationError(
            {"arquivo": "O conteudo do arquivo nao corresponde a extensao."}
        )
    return name


def _read_upload_bytes(uploaded_file) -> bytes:
    """Le o upload inteiro para memoria — evita depender de arquivo temporario do gunicorn."""
    try:
        uploaded_file.seek(0)
    except Exception:  # noqa: BLE001
        pass
    data = uploaded_file.read()
    try:
        uploaded_file.seek(0)
    except Exception:  # noqa: BLE001
        pass
    return data


def _create_scan_document(lote, uploaded_file, user, filename=None):
    name = _validate_upload(uploaded_file)
    data = _read_upload_bytes(uploaded_file)
    if not data:
        raise ValidationError({"arquivo": "Arquivo vazio; envie o PDF novamente."})
    document = ScanDocument(lote=lote, nome_original=filename or name, created_by=user)
    # ContentFile grava direto no MEDIA_ROOT (nao move TemporaryUploadedFile).
    document.arquivo.save(name, ContentFile(data, name=name), save=False)
    document.save()
    try:
        stored = Path(document.arquivo.path)
    except (ValueError, OSError) as error:
        document.delete()
        raise ValidationError(
            {"arquivo": "Falha ao gravar o arquivo no servidor. Tente novamente."}
        ) from error
    if not stored.is_file() or stored.stat().st_size < 5:
        document.delete()
        raise ValidationError(
            {"arquivo": "Falha ao gravar o arquivo no servidor. Tente novamente."}
        )
    return document


def _document_file_missing(document) -> bool:
    if not document.arquivo:
        return True
    try:
        return not Path(document.arquivo.path).is_file()
    except (ValueError, OSError):
        return True


def _auto_register_on_read() -> bool:
    value = os.environ.get("REDGED_AUTO_REGISTER_ON_READ", "true").strip().lower()
    return value not in ("0", "false", "no", "off")


def _registration_payload(registration):
    if not registration:
        return None
    return {
        key: registration[key]
        for key in (
            "ok",
            "status",
            "missing_fields",
            "oracle_found",
            "oracle_status",
            "guia_id",
        )
    }


def _registration_failure_message(error) -> str:
    """Texto curto para o operador. O detalhe tecnico do Django nao vai para a faixa verde."""
    text = str(error or "").strip()
    if "returned more than one" in text or error.__class__.__name__ == "MultipleObjectsReturned":
        return (
            "Nao foi possivel registrar porque a situacao da guia esta duplicada no cadastro. "
            "Avise o administrador."
        )
    if text and len(text) < 180 and "Traceback" not in text and "<" not in text:
        return "Nao foi possivel registrar a guia: %s" % text
    return "Nao foi possivel registrar a guia. Use Registrar guia ou Corrigir manualmente."


def _process_document_reading(
    document,
    user,
    *,
    auto_register=None,
    force_llm=False,
    replace_type=False,
):
    if auto_register is None:
        auto_register = _auto_register_on_read()
    if not document.arquivo or _document_file_missing(document):
        message = (
            "Arquivo do documento ausente no servidor. "
            "Reenvie o PDF ou digitalize a guia novamente."
        )
        document.mark_processing_result(error=message)
        return {"ok": False, "error": message, "registration": None, "classification": None}
    try:
        text, guide_code, warning = extract_document_data(document.arquivo.path)
    except (RuntimeError, ValueError, OSError) as error:
        message = str(error) or "Falha ao ler o documento."
        document.mark_processing_result(error=message)
        return {"ok": False, "error": message, "registration": None, "classification": None}
    document.mark_processing_result(
        text=text, guide_code=guide_code, warning=warning
    )

    lote = getattr(document, "lote", None)
    if lote is None and document.lote_id:
        lote = (
            Lote.objects.select_related("department", "default_subject_folder")
            .filter(pk=document.lote_id)
            .first()
        )
    if lote is not None and is_department_document_lote(lote) and lote.department_id:
        classification = apply_classification_to_scan(
            document,
            lote.department_id,
            force_llm=force_llm,
            replace_type=replace_type,
        )
        document.refresh_from_db()
        applied_folder = classification.applied_folder
        # Colaborador padrao do lote (se o OCR/LLM nao preencheu pasta).
        default_folder = lote.default_subject_folder
        if (
            not document.subject_folder_id
            and default_folder is not None
            and default_folder.department_id == lote.department_id
        ):
            document.subject_folder = default_folder
            document.save(update_fields=["subject_folder"])
            applied_folder = True
            if not document.suggested_folder_name:
                document.suggested_folder_name = default_folder.nome
                document.save(update_fields=["suggested_folder_name"])
        raw = classification.raw or {}
        engine = raw.get("engine") or "rules"
        rich = raw.get("classificacao") or {}
        revisao_humana = bool(
            rich.get("revisao_humana")
            if "revisao_humana" in rich
            else raw.get("revisao_humana")
        )
        qualidade_leitura = rich.get("qualidade_leitura") or raw.get("qualidade_leitura")
        return {
            "ok": True,
            "error": "",
            "registration": None,
            "classification": {
                "document_type_codigo": classification.document_type_codigo,
                "folder_name_hint": document.suggested_folder_name
                or classification.folder_name_hint,
                "folder_id": document.subject_folder_id or classification.folder_id,
                "confidence": classification.confidence,
                "type_confidence": classification.type_confidence,
                "folder_match": classification.folder_match,
                "applied_type": classification.applied_type,
                "applied_folder": applied_folder,
                "engine": engine,
                "default_folder_applied": applied_folder
                and not classification.applied_folder
                and bool(default_folder),
                "force_llm": bool(force_llm),
                "revisao_humana": revisao_humana,
                "qualidade_leitura": qualidade_leitura or "",
                "evidencias": list(rich.get("evidencias") or [])[:5],
                "segunda_hipotese": rich.get("segunda_hipotese"),
                "tipos_secundarios": list(rich.get("tipos_secundarios") or [])[:5],
                "observacao": str(rich.get("observacao") or "")[:300],
                "tipo": rich.get("tipo") or classification.document_type_codigo,
                "confianca": rich.get("confianca", classification.type_confidence),
            },
        }

    registration = None
    code = (document.codigo_detectado or "").strip()
    if auto_register and code and not document.guia_vinculada_id:
        try:
            registration = register_document_guide(
                document, code, user, mode="auto"
            )
        except Exception as error:  # noqa: BLE001 - nunca derrubar o lote por uma guia
            return {
                "ok": False,
                "error": _registration_failure_message(error),
                "registration": None,
                "classification": None,
            }
        document.refresh_from_db()
    return {"ok": True, "error": "", "registration": registration, "classification": None}


def _default_scan_source() -> str:
    value = os.environ.get("REDGED_SCAN_DEFAULT_SOURCE", "feeder").strip().lower()
    return value if value in ("feeder", "glass", "duplex") else "feeder"


def _default_scan_dpi() -> int:
    try:
        dpi = int(os.environ.get("REDGED_SCAN_DEFAULT_DPI", "200"))
    except (TypeError, ValueError):
        return 200
    return max(75, min(dpi, 1200))


def _resolve_scanner_device(request):
    device = str(request.data.get("device", "") or "").strip()
    if not device:
        device = get_default_scanner_device()
    if not device:
        raise ValidationError(
            {"device": "Informe um scanner ou configure um dispositivo padrao."}
        )
    if is_well_formed_scanner_device(device):
        return device
    try:
        scanners = list_scanners(local_only=True).devices
    except RuntimeError as error:
        raise RuntimeError(str(error)) from error
    canonical = canonical_device_id(device, [scanner["device"] for scanner in scanners])
    if canonical is None:
        raise ValidationError(
            {
                "device": "Scanner nao encontrado. Use Buscar scanners e selecione um dispositivo valido."
            }
        )
    return canonical


def _get_lote_for(request, lote_id, acao):
    """Busca o lote respeitando o escopo de departamentos e o papel do usuario."""
    lote = get_object_or_404(Lote.objects.select_related("department"), pk=lote_id)
    ensure_can_lote(request.user, acao, lote)
    return lote


def _require_editor(request):
    # Porta geral: precisa de papel de escrita em algum departamento (ou ser
    # admin). A checagem por departamento fica em ``ensure_can*``.
    if not user_can_use_app(request.user, write=True):
        raise PermissionDenied("Apenas digitalizadores podem alterar documentos.")


_MAGIC_CONTENT_TYPES = (
    (b"%PDF", "application/pdf"),
    (b"\x89PNG", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)


def _document_content_type(document) -> str:
    """Content-Type pela extensao do arquivo salvo; fallback pelo nome e pelo conteudo."""
    for name in (document.arquivo.name, document.nome_original):
        guessed, _ = mimetypes.guess_type(name or "")
        if guessed:
            return guessed
    try:
        with document.arquivo.open("rb") as handle:
            header = handle.read(8)
    except (OSError, ValueError):
        return "application/octet-stream"
    for magic, content_type in _MAGIC_CONTENT_TYPES:
        if header.startswith(magic):
            return content_type
    return "application/octet-stream"


def _safe_filename(value) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[:60] or "arquivo"


def _inline_file_response(data: bytes, content_type: str, filename: str) -> HttpResponse:
    response = HttpResponse(data, content_type=content_type)
    response["Content-Disposition"] = 'inline; filename="%s"' % filename
    response["Cache-Control"] = "private, max-age=300"
    # Exibido no iframe do visualizador (mesma origem).
    response["X-Frame-Options"] = "SAMEORIGIN"
    return response


def _inline_filename(document, content_type: str) -> str:
    name = document.nome_original or Path(document.arquivo.name).name
    if mimetypes.guess_type(name)[0]:
        return name
    extension = mimetypes.guess_extension(content_type) or ""
    return "%s%s" % (name, extension)


def _guide_status_blocks_deletion(guide):
    if not guide or not guide.status_id:
        return False
    name = (guide.status.name or "").strip().lower()
    if not name:
        return False
    blocked_fragments = ("conferida", "conclu", "fechad", "enviad")
    return any(fragment in name for fragment in blocked_fragments)


def _delete_scan_document_instance(document):
    if document.arquivo:
        document.arquivo.delete(save=False)
    document.delete()


@ensure_csrf_cookie
def csrf_cookie(request):
    return JsonResponse({"csrfToken": get_token(request)})


@require_POST
def session_login(request):
    try:
        credentials = json.loads(request.body or "{}")
    except (TypeError, ValueError):
        return JsonResponse({"detail": "Corpo JSON invalido."}, status=400)
    if not isinstance(credentials, dict):
        return JsonResponse({"detail": "Informe usuario e senha."}, status=400)

    from .auth_backends import (
        get_web2py_hmac_key,
        legacy_auth_enabled,
        mariadb_configured,
    )

    login_id = (
        credentials.get("username")
        or credentials.get("email")
        or ""
    ).strip()
    if (
        legacy_auth_enabled()
        and mariadb_configured()
        and not get_web2py_hmac_key()
    ):
        return JsonResponse(
            {
                "detail": (
                    "Login legado indisponivel: configure WEB2PY_AUTH_KEY "
                    "(auth.key do servidor GED web2py)."
                )
            },
            status=503,
        )
    password = credentials.get("password") or ""
    user = authenticate(request, username=login_id, password=password)
    if user is None and login_id:
        User = get_user_model()
        by_email = User.objects.filter(email__iexact=login_id).first()
        if by_email and by_email.username != login_id:
            user = authenticate(
                request, username=by_email.username, password=password
            )
    if user is None:
        from core.app_logging import log_app_error

        ldap_issue = getattr(request, "redged_ldap_error", "") or ""
        reason = "ldap_unavailable" if ldap_issue else "invalid_credentials"
        fail_detail = (
            "ldap indisponivel"
            if reason == "ldap_unavailable"
            else "senha invalida"
        )
        if ldap_issue and reason == "ldap_unavailable":
            fail_detail = "ldap indisponivel"
        log_session_event(
            request,
            ActivityLog.Action.LOGIN_FAIL,
            login_id,
            detail=fail_detail,
        )
        log_app_error(
            source="login",
            message="Falha de login (%s)" % reason,
            level="warning",
            username=login_id[:150],
            path=request.path,
            status_code=400,
            detail=ldap_issue or "Credenciais rejeitadas por todos os backends.",
        )
        return JsonResponse({"detail": "Usuario ou senha invalidos."}, status=400)

    login(request, user)
    log_session_event(
        request,
        ActivityLog.Action.LOGIN,
        user.username,
        actor=user,
        detail="login ok",
    )
    return JsonResponse(UserSerializer(user).data)


@require_POST
def session_logout(request):
    username = ""
    actor = None
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        username = request.user.username
        actor = request.user
    log_session_event(
        request,
        ActivityLog.Action.LOGOUT,
        username,
        actor=actor,
        detail="logout",
    )
    logout(request)
    return JsonResponse({"detail": "Sessao encerrada."})


@api_view(["GET"])
@permission_classes([AllowAny])
def current_user(request):
    if not request.user.is_authenticated:
        return Response({"authenticated": False})
    return Response(UserSerializer(request.user).data)


class OwnedModelViewSet(viewsets.ModelViewSet):
    permission_classes = [GEDGroupPermission]
    search_fields = ()
    activity_entity = ""

    def get_queryset(self):
        queryset = super().get_queryset()
        term = self.request.query_params.get("q", "").strip()
        if term and self.search_fields:
            search_query = Q()
            for field in self.search_fields:
                search_query |= Q(**{"%s__icontains" % field: term})
            queryset = queryset.filter(search_query)
        return queryset

    def _log_activity(self, action, instance, detail=""):
        entity = getattr(self, "activity_entity", "") or ""
        if not entity or instance is None:
            return
        log_activity(
            self.request.user,
            action,
            entity,
            entity_id=getattr(instance, "pk", ""),
            entity_label=label_for_instance(instance),
            detail=detail,
        )

    def perform_create(self, serializer):
        if hasattr(serializer.Meta.model, "created_by"):
            instance = serializer.save(created_by=self.request.user)
        else:
            instance = serializer.save()
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, instance)

    def perform_destroy(self, instance):
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


LIST_MAX_PAGE_SIZE = 2000


class CaixaPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = LIST_MAX_PAGE_SIZE


class CaixaViewSet(OwnedModelViewSet):
    queryset = Caixa.objects.select_related("department").all()
    serializer_class = CaixaSerializer
    pagination_class = CaixaPagination
    search_fields = ("caixa", "localidade", "prateleira")
    activity_entity = "caixa"
    module_code = "caixas"

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return Caixa.objects.none()
        queryset = scope_by_department(
            super().get_queryset(),
            self.request.user,
            "department",
            apply_guia_filter=False,
        )
        department = self.request.query_params.get("department", "").strip()
        if department:
            if not department.isdigit():
                raise ValidationError({"department": "Informe um identificador numerico."})
            queryset = queryset.filter(department_id=int(department))
        # Registros sem numero de caixa vao para o fim da lista.
        return queryset.annotate(
            _sem_numero=Case(
                When(caixa="", then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            )
        ).order_by("_sem_numero", "caixa", "id")

    def _default_department(self):
        user = self.request.user
        choices = writable_department_choices(user)
        if len(choices) == 1:
            return choices[0]
        if not choices:
            raise PermissionDenied(deny_message("criar"))
        raise ValidationError({"department": "Informe o departamento da caixa."})

    def paginate_queryset(self, queryset):
        # Os seletores de outras telas pedem a lista completa (sem ?page=).
        if "page" not in self.request.query_params:
            return None
        return super().paginate_queryset(queryset)

    @action(detail=False, methods=["post"], url_path="marcar")
    def marcar(self, request):
        """Grava legado/obsoleto de varias caixas de uma vez (botao Salvar da tela)."""
        ensure_module(request.user, self.module_code, "write")
        items = request.data.get("itens")
        if not isinstance(items, list) or not items:
            raise ValidationError({"itens": "Informe ao menos uma caixa."})
        if len(items) > 500:
            raise ValidationError({"itens": "Envie no maximo 500 caixas por vez."})
        marks = {}
        for item in items:
            caixa_id = item.get("id") if isinstance(item, dict) else None
            if not isinstance(caixa_id, int) or isinstance(caixa_id, bool):
                raise ValidationError({"itens": "Caixa invalida."})
            legado = bool(item.get("legado"))
            obsoleto = bool(item.get("obsoleto"))
            if legado and obsoleto:
                raise ValidationError(
                    {"itens": "Caixa %s: escolha legado ou obsoleto, nao os dois." % caixa_id}
                )
            marks[caixa_id] = (legado, obsoleto)
        scoped_ids = set(self.get_queryset().filter(id__in=marks).values_list("id", flat=True))
        if scoped_ids != set(marks):
            raise ValidationError({"itens": "Caixa fora do seu departamento."})
        with transaction.atomic():
            caixas = list(Caixa.objects.filter(id__in=marks))
            if len(caixas) != len(marks):
                raise ValidationError({"itens": "Caixa nao encontrada."})
            now = timezone.now()
            for caixa in caixas:
                caixa.legado, caixa.obsoleto = marks[caixa.id]
                caixa.updated_at = now
            Caixa.objects.bulk_update(caixas, ["legado", "obsoleto", "updated_at"])
        log_activity(
            request.user,
            ActivityLog.Action.UPDATE,
            "caixa",
            entity_label="%d caixa(s)" % len(caixas),
            detail="marcacao legado/obsoleto ids=%s" % ",".join(str(c.id) for c in caixas[:50]),
        )
        return Response({"atualizadas": len(caixas)})

    @action(detail=False, methods=["post"], url_path="excluir")
    def excluir(self, request):
        """Exclui as caixas marcadas na pagina atual."""
        ensure_module(request.user, self.module_code, "write")
        raw_ids = request.data.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValidationError({"ids": "Informe ao menos uma caixa."})
        if len(raw_ids) > 500:
            raise ValidationError({"ids": "Envie no maximo 500 caixas por vez."})
        ids = []
        seen = set()
        for caixa_id in raw_ids:
            if not isinstance(caixa_id, int) or isinstance(caixa_id, bool):
                raise ValidationError({"ids": "Caixa invalida."})
            if caixa_id not in seen:
                seen.add(caixa_id)
                ids.append(caixa_id)
        scoped_ids = set(self.get_queryset().filter(id__in=ids).values_list("id", flat=True))
        if scoped_ids != set(ids):
            raise ValidationError({"ids": "Caixa fora do seu departamento."})
        try:
            with transaction.atomic():
                caixas = list(Caixa.objects.filter(id__in=ids))
                if len(caixas) != len(ids):
                    raise ValidationError({"ids": "Caixa nao encontrada."})
                labels = [caixa.caixa or str(caixa.pk) for caixa in caixas]
                Caixa.objects.filter(id__in=ids).delete()
        except ProtectedError:
            raise ValidationError(
                {"ids": "Alguma caixa esta vinculada e nao pode ser excluida."}
            )
        log_activity(
            request.user,
            ActivityLog.Action.DELETE,
            "caixa",
            entity_label="%d caixa(s)" % len(ids),
            detail="exclusao em lote ids=%s caixas=%s"
            % (",".join(str(item) for item in ids[:50]), ",".join(labels[:50])),
        )
        return Response({"excluidas": len(ids)})

    def perform_create(self, serializer):
        department = serializer.validated_data.get("department")
        if department is None:
            department = self._default_department()
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=department.id,
        )
        ensure_can(self.request.user, "criar", department)
        instance = serializer.save(created_by=self.request.user, department=department)
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        instance = serializer.instance
        department = serializer.validated_data.get("department", instance.department)
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=(department or instance.department_id),
        )
        ensure_can(self.request.user, "editar", instance.department_id)
        if department and department.id != instance.department_id:
            ensure_can(self.request.user, "criar", department)
        saved = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, saved)

    def perform_destroy(self, instance):
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=instance.department_id,
        )
        ensure_can(self.request.user, "apagar", instance.department_id)
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


class LotePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = LIST_MAX_PAGE_SIZE


class LoteViewSet(OwnedModelViewSet):
    queryset = Lote.objects.select_related(
        "caixa", "department", "default_subject_folder"
    ).all()
    serializer_class = LoteSerializer
    pagination_class = LotePagination
    search_fields = ("nome_do_lote", "tipo_de_lote", "caixa__caixa")
    activity_entity = "lote"
    module_code = "lotes"

    def paginate_queryset(self, queryset):
        if "page" not in self.request.query_params:
            return None
        return super().paginate_queryset(queryset)

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return Lote.objects.none()
        queryset = super().get_queryset()
        queryset = scope_by_department(queryset, self.request.user, "department")
        queryset = queryset.annotate(
            documentos_count=Count("documentos_digitalizados", distinct=True),
        )
        department = self.request.query_params.get("department", "").strip()
        if department:
            if not department.isdigit():
                raise ValidationError({"department": "Informe um identificador numerico."})
            queryset = queryset.filter(department_id=int(department))
        return queryset

    @action(detail=True, methods=["get"], url_path="arquivos-digitados")
    def arquivos_digitados(self, request, pk=None):
        """PDFs/imagens anexados ou digitalizados neste lote (tela Lotes)."""
        ensure_module(request.user, self.module_code, "read")
        lote = self.get_object()
        ensure_can_lote(request.user, "ler", lote)
        documentos = (
            ScanDocument.objects.filter(lote=lote)
            .select_related(
                "lote",
                "lote__department",
                "guia_vinculada",
                "guia_vinculada__status",
                "subject_folder",
                "document_type",
                "department_document",
                "created_by",
            )
            .order_by("-id")
        )
        payload = ScanDocumentSerializer(
            documentos, many=True, context=self.get_serializer_context()
        ).data
        return Response(payload)

    def _default_department(self, tipo):
        user = self.request.user
        choices = writable_department_choices(user, tipo)
        if len(choices) == 1:
            return choices[0]
        if not choices:
            if is_guia_tipo(tipo):
                raise PermissionDenied(MSG_GUIA)
            raise PermissionDenied(deny_message("criar"))
        raise ValidationError({"department": "Informe o departamento do lote."})

    def perform_create(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        tipo = serializer.validated_data.get("tipo_de_lote")
        department = serializer.validated_data.get("department")
        if department is None:
            department = self._default_department(tipo)
        ensure_can(self.request.user, "criar", department, tipo)
        instance = serializer.save(created_by=self.request.user, department=department)
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        user = self.request.user
        instance = serializer.instance
        ensure_can_lote(user, "editar", instance)
        data = serializer.validated_data
        department = data.get("department", instance.department)
        tipo = data.get("tipo_de_lote", instance.tipo_de_lote)
        if department != instance.department or tipo != instance.tipo_de_lote:
            # Mudar de setor/tipo exige poder criar no destino.
            ensure_can(user, "criar", department, tipo)
        saved = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, saved)

    def perform_destroy(self, instance):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can_lote(self.request.user, "apagar", instance)
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


class GuiaPagination(PageNumberPagination):
    # A tabela guia tem milhoes de linhas: nunca devolver tudo de uma vez.
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = LIST_MAX_PAGE_SIZE


class GuiaViewSet(OwnedModelViewSet):
    queryset = Guia.objects.select_related("caixa").all()
    serializer_class = GuiaSerializer
    pagination_class = GuiaPagination
    activity_entity = "guia"
    module_code = "guias"

    def get_queryset(self):
        queryset = super().get_queryset()
        if not user_can_module(self.request.user, self.module_code, "read"):
            return queryset.none()
        if not user_can_guia(self.request.user, "ler"):
            return queryset.none()
        return self._filtered(queryset)

    def perform_create(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can_guia(self.request.user, "criar")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can_guia(self.request.user, "editar")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can_guia(self.request.user, "apagar")
        super().perform_destroy(instance)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """PDF (ou imagem) da guia: local, Wasabi ou Swift legado."""
        ensure_module(request.user, self.module_code, "read")
        guide = self.get_object()
        try:
            loaded = load_guide_file(guide)
        except GuideFileError as error:
            return Response({"detail": str(error)}, status=error.status_code)
        extension = "pdf" if loaded.content_type == "application/pdf" else "bin"
        response = _inline_file_response(
            loaded.data, loaded.content_type, "guia-%s.%s" % (_safe_filename(guide.guia), extension)
        )
        response["X-RedGED-Origem"] = loaded.source
        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "guia",
            entity_id=guide.pk,
            entity_label=label_for_instance(guide),
            detail="visualizacao/download pdf | origem=%s" % loaded.source,
        )
        return response

    @action(detail=False, methods=["get"], url_path="buscar")
    def buscar(self, request):
        """Busca unificada no DB_REDGED: Guia + GuiaLegado (sem Oracle). PDF no Wasabi."""
        ensure_module(request.user, self.module_code, "read")
        ensure_can_guia(request.user, "ler")
        params = request.query_params
        guia = str(params.get("guia", "")).strip()
        if len(guia) > 25:
            return Response({"detail": "Numero de guia invalido."}, status=400)

        text_filters = {}
        for name, field in (
            ("linha", "linha"),
            ("matricula", "matricula_motorista"),
            ("motorista", "nome_motorista"),
            ("carro", "carro"),
            ("empresa", "empresa"),
            ("placa", "placa"),
            ("arquivo", "arquivo"),
        ):
            value = str(params.get(name, "")).strip()
            if len(value) > 100:
                return Response({"detail": "Filtro %s muito longo." % name}, status=400)
            if value:
                text_filters[name] = (field, value)

        caixa = str(params.get("caixa", "")).strip()
        if len(caixa) > 64:
            return Response({"detail": "Filtro caixa muito longo."}, status=400)
        free_text = str(params.get("q", "")).strip()
        if len(free_text) > 100:
            return Response({"detail": "Busca livre muito longa."}, status=400)
        raw_page = str(params.get("page", "1")).strip() or "1"
        raw_size = str(params.get("page_size", "50")).strip() or "50"
        if not (raw_page.isdigit() and raw_size.isdigit() and int(raw_page) >= 1):
            return Response({"detail": "Pagina invalida."}, status=400)
        page_number = int(raw_page)
        page_size = max(1, min(int(raw_size), LIST_MAX_PAGE_SIZE))
        raw_year = str(params.get("ano", "")).strip()
        year = None
        if raw_year:
            if not (raw_year.isdigit() and len(raw_year) == 4):
                return Response({"detail": "Ano invalido. Use 4 digitos."}, status=400)
            year = int(raw_year)
        ordem = str(params.get("ordem", "recentes")).strip().lower() or "recentes"
        if ordem not in ("recentes", "antigas"):
            return Response({"detail": "Ordem invalida. Use recentes ou antigas."}, status=400)
        newest_first = ordem == "recentes"

        raw_start = str(params.get("data_inicial", "")).strip()
        raw_end = str(params.get("data_final", "")).strip()
        start = parse_date(raw_start) if raw_start else None
        end = parse_date(raw_end) if raw_end else None
        if raw_start and start is None:
            return Response({"detail": "Data inicial invalida. Use YYYY-MM-DD."}, status=400)
        if raw_end and end is None:
            return Response({"detail": "Data final invalida. Use YYYY-MM-DD."}, status=400)
        start = start or end
        end = end or start
        if start and end and end < start:
            return Response(
                {"detail": "A data final deve ser igual ou posterior a data inicial."},
                status=400,
            )
        # Sem um desses filtros a consulta varreria toda a tabela guia (milhoes de linhas).
        # A busca livre sozinha vale: no legado procura em tudo e na guia so por campos indexados.
        guia_anchored = bool(
            guia
            or start is not None
            or year is not None
            or caixa
            or "matricula" in text_filters
            or "carro" in text_filters
        )
        if not (guia_anchored or free_text):
            return Response(
                {
                    "detail": (
                        "Informe o numero da guia, um periodo, o ano, a caixa, "
                        "a matricula, o carro ou a busca livre."
                    )
                },
                status=400,
            )
        partial_free_text = bool(free_text) and not guia_anchored

        # Limite de registros lidos por base; a lista e paginada em memoria.
        max_rows = 5000

        def caixa_variants(value):
            # Caixas aparecem com 5 ou 6 digitos e zero a esquerda (04281 / 4281).
            bare = value.lstrip("0")
            if not value.isdigit() or not bare:
                return {value}
            return {value, bare, bare.zfill(5), bare.zfill(6)}

        caixa_values = caixa_variants(caixa) if caixa else None
        if caixa_values and not (
            Caixa.objects.filter(caixa__in=caixa_values).exists()
            or GuiaLegado.objects.filter(caixa__in=caixa_values).exists()
        ):
            return Response(
                {
                    "results": [],
                    "total": 0,
                    "truncated": False,
                    "limit": max_rows,
                    "digitalizadas": 0,
                    "page": 1,
                    "page_size": page_size,
                    "pages": 0,
                    "aviso": "A caixa %s nao existe." % caixa,
                }
            )

        def matricula_variants(value):
            # Matriculas aparecem com e sem zero a esquerda (76068 / 076068).
            bare = value.lstrip("0") or value
            return {value, bare, "0" + bare}

        def apply_filters(qs, date_field, caixa_lookup, legado):
            if guia:
                if legado:
                    qs = qs.filter(guia__icontains=guia)
                else:
                    qs = qs.filter(guia__istartswith=guia)
            if start is not None:
                qs = qs.filter(**{"%s__gte" % date_field: start, "%s__lte" % date_field: end})
            if year is not None:
                if legado:
                    qs = qs.filter(ano=year)
                else:
                    qs = qs.filter(
                        **{
                            "%s__gte" % date_field: date(year, 1, 1),
                            "%s__lte" % date_field: date(year, 12, 31),
                        }
                    )
            if caixa_values:
                qs = qs.filter(**{caixa_lookup: caixa_values})
            for name, (field, value) in text_filters.items():
                if not legado and name == "matricula":
                    condition = Q()
                    for variant in matricula_variants(value):
                        condition |= Q(**{"%s__istartswith" % field: variant})
                    qs = qs.filter(condition)
                elif not legado and name == "carro":
                    qs = qs.filter(**{"%s__istartswith" % field: value})
                else:
                    qs = qs.filter(**{"%s__icontains" % field: value})
            if free_text:
                condition = Q()
                if legado:
                    for field in GuiaLegadoViewSet.search_fields:
                        condition |= Q(**{"%s__icontains" % field: free_text})
                elif guia_anchored:
                    for field in GuiaViewSet.search_fields + ("arquivo",):
                        condition |= Q(**{"%s__icontains" % field: free_text})
                else:
                    condition = Q(guia=free_text) | Q(carro__istartswith=free_text)
                    for variant in matricula_variants(free_text):
                        condition |= Q(matricula_motorista__istartswith=variant)
                qs = qs.filter(condition)
            return qs

        results = []
        by_code = {}

        def order_by_date(field):
            # Sem data sempre por ultimo, nas duas direcoes.
            if newest_first:
                return (F(field).desc(nulls_last=True), "-id")
            return (F(field).asc(nulls_last=True), "id")

        guia_qs = apply_filters(
            Guia.objects.select_related("caixa")
            .exclude(guia__isnull=True)
            .exclude(guia=""),
            "data_guia",
            "caixa__caixa__in",
            False,
        ).order_by(*order_by_date("data_guia"))[: max_rows + 1]
        guia_rows = list(guia_qs)
        truncated = len(guia_rows) > max_rows
        for guide in guia_rows[:max_rows]:
            code = (guide.guia or "").strip()
            if not code:
                continue
            if code in by_code:
                continue
            arquivo = (guide.arquivo or "").strip()
            item = {
                "id": "g-%s" % guide.id,
                "guia": code,
                "empresa": guide.empresa or "",
                "data_guia": guide.data_guia.isoformat() if guide.data_guia else "",
                "linha": guide.linha or "",
                "carro": guide.carro or "",
                "placa": guide.placa or "",
                "matricula_motorista": guide.matricula_motorista or "",
                "nome_motorista": guide.nome_motorista or "",
                "situacao": "digitalizada" if arquivo else "nao_digitalizada",
                "guia_id": guide.id,
                "legado_id": None,
                "arquivo": arquivo,
                "caixa_nome": guide.caixa.caixa if guide.caixa_id else "",
            }
            results.append(item)
            if code:
                by_code[code] = item

        legado_qs = apply_filters(
            GuiaLegado.objects.all(), "data_viagem", "caixa__in", True
        ).order_by(*order_by_date("data_viagem"))[: max_rows + 1]
        legado_rows = list(legado_qs)
        if len(legado_rows) > max_rows:
            truncated = True
        for leg in legado_rows[:max_rows]:
            code = (leg.guia or "").strip()
            if not code:
                continue
            existing = by_code.get(code)
            arquivo = (leg.arquivo or "").strip()
            if existing is not None:
                existing["legado_id"] = leg.id
                if not existing.get("arquivo") and arquivo:
                    existing["arquivo"] = arquivo
                    if existing.get("situacao") == "nao_digitalizada":
                        existing["situacao"] = "legado"
                continue
            item = {
                "id": "l-%s" % leg.id,
                "guia": code,
                "empresa": leg.empresa or "",
                "data_guia": leg.data_viagem.isoformat() if leg.data_viagem else "",
                "linha": leg.linha or "",
                "carro": leg.carro or "",
                "placa": leg.placa or "",
                "matricula_motorista": leg.matricula_motorista or "",
                "nome_motorista": leg.nome_motorista or "",
                "situacao": "legado",
                "guia_id": None,
                "legado_id": leg.id,
                "arquivo": arquivo,
                "caixa_nome": leg.caixa or "",
            }
            results.append(item)
            if code:
                by_code[code] = item

        # Sort estavel preserva a ordem dentro da mesma data; guias sem data ficam no fim.
        dated = [item for item in results if item["data_guia"]]
        undated = [item for item in results if not item["data_guia"]]
        dated.sort(key=lambda item: item["data_guia"], reverse=newest_first)
        results = dated + undated
        total = len(results)
        pages = max(1, -(-total // page_size))
        offset = (page_number - 1) * page_size
        page_items = results[offset : offset + page_size]

        # Marcacoes da caixa (legado/obsoleta) vem do cadastro em Caixas, ligado pelo numero.
        wanted = set()
        for item in page_items:
            if item["caixa_nome"]:
                wanted |= caixa_variants(item["caixa_nome"])
        flags = {}
        if wanted:
            for number, is_legado, is_obsoleto in Caixa.objects.filter(
                caixa__in=wanted
            ).values_list("caixa", "legado", "obsoleto"):
                key = number.lstrip("0") or number
                current = flags.get(key, (False, False))
                flags[key] = (current[0] or is_legado, current[1] or is_obsoleto)
        for item in page_items:
            number = item["caixa_nome"]
            legado_flag, obsoleta_flag = flags.get(number.lstrip("0") or number, (False, False))
            item["caixa_legado"] = legado_flag
            item["caixa_obsoleta"] = obsoleta_flag

        return Response(
            {
                "results": page_items,
                "total": total,
                "page": page_number,
                "page_size": page_size,
                "pages": pages,
                "truncated": truncated,
                "limit": max_rows,
                "parcial": partial_free_text,
                "digitalizadas": sum(
                    1 for item in results if item["situacao"] == "digitalizada"
                ),
            }
        )

    @action(detail=False, methods=["post"], url_path="alterar-caixa")
    def alterar_caixa(self, request):
        """Altera a caixa de varias guias (RedGED) e/ou guias legado de uma vez."""
        ensure_module(request.user, self.module_code, "write")
        ensure_can_guia(request.user, "editar")

        def parse_id_list(key):
            raw = request.data.get(key, [])
            if raw is None:
                return []
            if not isinstance(raw, list):
                raise ValidationError({key: "Informe uma lista de ids."})
            out = []
            seen = set()
            for item in raw:
                if isinstance(item, bool) or not isinstance(item, int):
                    text = str(item).strip()
                    if text.isdigit():
                        item = int(text)
                    else:
                        raise ValidationError({key: "Id invalido."})
                if item in seen:
                    continue
                seen.add(item)
                out.append(item)
            return out

        guia_ids = parse_id_list("guia_ids")
        legado_ids = parse_id_list("legado_ids")
        if not guia_ids and not legado_ids:
            raise ValidationError({"detail": "Selecione ao menos uma guia."})
        if len(guia_ids) + len(legado_ids) > 500:
            raise ValidationError({"detail": "Envie no maximo 500 registros por vez."})

        if "caixa_id" not in request.data:
            raise ValidationError({"caixa_id": "Informe a caixa destino."})
        raw_caixa = request.data.get("caixa_id")
        dest_caixa = None
        dest_label = ""
        if raw_caixa is not None and raw_caixa != "":
            if isinstance(raw_caixa, bool) or not isinstance(raw_caixa, int):
                text = str(raw_caixa).strip()
                if not text.isdigit():
                    raise ValidationError({"caixa_id": "Caixa invalida."})
                raw_caixa = int(text)
            dest_caixa = Caixa.objects.filter(pk=raw_caixa).first()
            if dest_caixa is None:
                raise ValidationError({"caixa_id": "Caixa nao encontrada."})
            dest_label = (dest_caixa.caixa or "").strip() or str(dest_caixa.pk)

        avisos = []

        with transaction.atomic():
            guias = list(self.get_queryset().filter(id__in=guia_ids))
            guia_found = {guide.pk for guide in guias}
            now = timezone.now()
            for guide in guias:
                guide.caixa = dest_caixa
                guide.updated_at = now
            if guias:
                Guia.objects.bulk_update(guias, ["caixa", "updated_at"])

            legados = list(GuiaLegado.objects.filter(id__in=legado_ids))
            legado_found = {row.pk for row in legados}
            ignoradas = (len(guia_ids) - len(guia_found)) + (len(legado_ids) - len(legado_found))
            legado_now = timezone.now()
            for row in legados:
                row.caixa = dest_label
                row.updated_at = legado_now
            if legados:
                GuiaLegado.objects.bulk_update(legados, ["caixa", "updated_at"])

        if ignoradas:
            avisos.append("%d registro(s) ignorado(s) (sem permissao ou inexistente)." % ignoradas)

        log_activity(
            request.user,
            ActivityLog.Action.UPDATE,
            "guia",
            entity_label="%d guia(s) + %d legado(s)" % (len(guias), len(legados)),
            detail="alterar-caixa caixa=%s guia_ids=%s legado_ids=%s"
            % (
                dest_label or "-",
                ",".join(str(item) for item in guia_found)[:500],
                ",".join(str(item) for item in legado_found)[:500],
            ),
        )
        return Response(
            {
                "atualizadas_guia": len(guias),
                "atualizadas_legado": len(legados),
                "ignoradas": max(0, ignoradas),
                "caixa_id": dest_caixa.pk if dest_caixa else None,
                "caixa_nome": dest_label,
                "avisos": avisos,
            }
        )

    @action(detail=False, methods=["get"], url_path="juntar-pdf")
    def juntar_pdf(self, request):
        """Junta os PDFs das guias marcadas (botao Enviar do ged-openrio)."""
        ensure_module(request.user, self.module_code, "execute")
        raw_ids = [item.strip() for item in request.query_params.get("ids", "").split(",")]
        ids = []
        for item in raw_ids:
            if not item:
                continue
            if not item.isdigit():
                raise ValidationError({"ids": "Use ids numericos separados por virgula."})
            if int(item) not in ids:
                ids.append(int(item))
        if not ids:
            raise ValidationError({"ids": "Selecione ao menos uma guia."})
        if len(ids) > MAX_MERGE_GUIDES:
            raise ValidationError(
                {"ids": "Selecione no maximo %d guias por vez." % MAX_MERGE_GUIDES}
            )
        found = {guide.id: guide for guide in self.get_queryset().filter(id__in=ids)}
        guides = [found[item] for item in ids if item in found]
        if not guides:
            return Response({"detail": "Guias nao encontradas."}, status=404)
        try:
            data, skipped = merge_guide_files(guides)
        except GuideFileError as error:
            return Response({"detail": str(error)}, status=error.status_code)
        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "guia",
            entity_label="%d guia(s)" % len(guides),
            detail="juntar-pdf ids=%s skipped=%d" % (
                ",".join(str(g.pk) for g in guides),
                len(skipped),
            ),
        )
        response = _inline_file_response(
            data, "application/pdf", "guias-%d.pdf" % (len(guides) - len(skipped))
        )
        response["X-RedGED-Ignoradas"] = str(len(skipped))
        return response

    search_fields = (
        "guia",
        "empresa",
        "linha",
        "carro",
        "placa",
        "matricula_motorista",
        "nome_motorista",
    )

    @staticmethod
    def _driver_guide_candidates(matricula, motorista, limit=None):
        """Guias (RedGED + legado) de uma matricula exata e/ou nome, sem repetir numero de guia.

        Devolve (lista ordenada da mais recente para a mais antiga, truncado).
        """
        limit = MAX_PDF_DOWNLOAD_GUIDES if limit is None else max(1, int(limit))
        guia_qs = (
            Guia.objects.exclude(guia__isnull=True).exclude(guia="").exclude(arquivo="")
        )
        legado_qs = GuiaLegado.objects.exclude(guia="").exclude(arquivo="")
        if matricula:
            bare = matricula.lstrip("0") or matricula
            variants = {matricula, bare, "0" + bare}  # 76068 / 076068
            guia_qs = guia_qs.filter(matricula_motorista__in=variants)
            legado_qs = legado_qs.filter(matricula_motorista__in=variants)
        if motorista:
            guia_qs = guia_qs.filter(nome_motorista__icontains=motorista)
            legado_qs = legado_qs.filter(nome_motorista__icontains=motorista)

        guides = list(guia_qs.order_by(F("data_guia").desc(nulls_last=True), "-id")[: limit + 1])
        known = {guide.guia.strip() for guide in guides}
        legados = [
            leg
            for leg in legado_qs.order_by(F("data_viagem").desc(nulls_last=True), "-id")[: limit + 1]
            if leg.guia.strip() not in known
        ]
        # Mantem as mais recentes quando passa do limite.
        tagged = [(guide.data_guia or date.min, 0, guide) for guide in guides]
        tagged += [(leg.data_viagem or date.min, 1, leg) for leg in legados]
        tagged.sort(key=lambda item: item[0], reverse=True)
        truncated = len(tagged) > limit
        ordered = [item[2] for item in tagged[:limit]]
        return ordered, truncated

    @action(detail=False, methods=["get"], url_path="baixar-matricula")
    def baixar_matricula(self, request):
        """PDF unico das guias de uma matricula/motorista (job em background).

        Fluxo:
        - contar=1 → resumo sincronizado
        - iniciar=1 → cria job e devolve job_id (HTTP 202)
        - job=<id> → status do job
        - job=<id>&download=1 → baixa o PDF quando status=ready
        """
        ensure_module(request.user, self.module_code, "execute")
        ensure_can_guia(request.user, "ler")

        job_id = str(request.query_params.get("job", "")).strip()
        if job_id:
            meta = get_job(job_id, request.user.id)
            if not meta:
                return Response({"detail": "Job nao encontrado."}, status=404)
            if request.query_params.get("download"):
                meta, path = job_pdf_file(job_id, request.user.id)
                if not path:
                    return Response(
                        {"detail": meta.get("error") or "PDF ainda nao esta pronto."},
                        status=409,
                    )
                handle = open(path, "rb")
                response = FileResponse(
                    handle,
                    as_attachment=True,
                    filename="guias-%s.pdf" % (meta.get("label") or "motorista"),
                    content_type="application/pdf",
                )
                response["Cache-Control"] = "private, max-age=60"
                response["X-RedGED-Incluidas"] = str(meta.get("included") or 0)
                response["X-RedGED-Ignoradas"] = str(meta.get("skipped") or 0)
                response["X-RedGED-Truncado"] = "1" if meta.get("truncated") else "0"
                return response
            return Response(
                {
                    "job_id": meta.get("id"),
                    "status": meta.get("status"),
                    "total": meta.get("total") or 0,
                    "included": meta.get("included") or 0,
                    "skipped": meta.get("skipped") or 0,
                    "truncado": bool(meta.get("truncated")),
                    "error": meta.get("error") or "",
                    "limite": MAX_PDF_DOWNLOAD_GUIDES,
                }
            )

        matricula = str(request.query_params.get("matricula", "")).strip()
        motorista = str(request.query_params.get("motorista", "")).strip()
        if len(matricula) > 30 or len(motorista) > 100:
            raise ValidationError({"matricula": "Filtro muito longo."})
        if not matricula and len(motorista) < 3:
            raise ValidationError(
                {"matricula": "Informe a matricula ou ao menos 3 letras do nome do motorista."}
            )
        ordered, truncated = self._driver_guide_candidates(
            matricula, motorista, limit=MAX_PDF_DOWNLOAD_GUIDES
        )
        total = len(ordered)

        if request.query_params.get("contar"):
            matriculas = {
                (item.matricula_motorista or "").strip().lstrip("0")
                for item in ordered
            }
            matriculas.discard("")
            return Response(
                {
                    "total": total,
                    "limite": MAX_PDF_DOWNLOAD_GUIDES,
                    "truncado": truncated,
                    "matriculas": len(matriculas),
                }
            )
        if not total:
            return Response({"detail": "Nenhuma guia com arquivo para esta busca."}, status=404)

        if not request.query_params.get("iniciar"):
            raise ValidationError(
                {"detail": "Use iniciar=1 para gerar o PDF ou job=<id> para consultar/baixar."}
            )

        label = _safe_filename(matricula or motorista)
        meta = start_driver_pdf_job(
            user_id=request.user.id,
            matricula=matricula,
            motorista=motorista,
            label=label,
        )
        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "guia",
            entity_label="%d guia(s) de %s" % (total, matricula or "motorista"),
            detail="baixar-matricula job=%s matricula=%s motorista=%s total=%d truncado=%s"
            % (meta.get("id"), matricula, bool(motorista), total, truncated),
        )
        return Response(
            {
                "job_id": meta.get("id"),
                "status": meta.get("status") or "pending",
                "total": total,
                "limite": MAX_PDF_DOWNLOAD_GUIDES,
                "truncado": truncated,
            },
            status=202,
        )

    def _filtered(self, queryset):
        for parameter, lookup in (
            ("guia", "guia__istartswith"),
            ("matricula", "matricula_motorista__istartswith"),
            ("linha", "linha__icontains"),
            ("motorista", "nome_motorista__icontains"),
            ("carro", "carro__istartswith"),
        ):
            value = self.request.query_params.get(parameter, "").strip()
            if value:
                queryset = queryset.filter(**{lookup: value})

        for parameter, lookup in (
            ("data_inicial", "data_guia__gte"),
            ("data_final", "data_guia__lte"),
        ):
            value = self.request.query_params.get(parameter, "").strip()
            if value:
                parsed = parse_date(value)
                if parsed is None:
                    raise ValidationError({parameter: "Use o formato YYYY-MM-DD."})
                queryset = queryset.filter(**{lookup: parsed})
        return queryset


class GuiaLegadoViewSet(OwnedModelViewSet):
    """Consulta LEGADO > GUIAS; PDF somente Wasabi (redged/legado/)."""

    queryset = GuiaLegado.objects.all()
    serializer_class = GuiaLegadoSerializer
    pagination_class = GuiaPagination
    http_method_names = ["get", "head", "options"]
    activity_entity = "guia_legado"
    module_code = "guias_legado"
    search_fields = (
        "guia",
        "empresa",
        "linha",
        "carro",
        "placa",
        "matricula_motorista",
        "nome_motorista",
        "matricula_cobrador",
        "nome_cobrador",
        "caixa",
        "arquivo",
    )

    def get_queryset(self):
        queryset = super().get_queryset()
        # A tela Guias (busca unificada) tambem abre o PDF legado.
        if not (
            user_can_module(self.request.user, self.module_code, "read")
            or user_can_module(self.request.user, "guias", "read")
        ):
            return queryset.none()
        # Linhas com metadado (data) primeiro; orfaos sem Guia no fim
        queryset = queryset.order_by("-data_viagem", "-id")
        ano = self.request.query_params.get("ano", "").strip()
        if ano.isdigit():
            queryset = queryset.filter(ano=int(ano))
        caixa = self.request.query_params.get("caixa", "").strip()
        if caixa:
            queryset = queryset.filter(caixa__icontains=caixa)
        # Busca avancada: cada campo preenchido refina o resultado (AND).
        for parameter, lookup in (
            ("guia", "guia__icontains"),
            ("arquivo", "arquivo__icontains"),
            ("empresa", "empresa__icontains"),
            ("linha", "linha__icontains"),
            ("carro", "carro__icontains"),
            ("motorista", "nome_motorista__icontains"),
            ("matricula", "matricula_motorista__icontains"),
        ):
            value = self.request.query_params.get(parameter, "").strip()
            if len(value) > 100:
                raise ValidationError({parameter: "Valor muito longo."})
            if value:
                queryset = queryset.filter(**{lookup: value})
        for parameter, lookup in (
            ("data_inicial", "data_viagem__gte"),
            ("data_final", "data_viagem__lte"),
        ):
            value = self.request.query_params.get(parameter, "").strip()
            if value:
                parsed = parse_date(value)
                if parsed is None:
                    raise ValidationError({parameter: "Use o formato YYYY-MM-DD."})
                queryset = queryset.filter(**{lookup: parsed})
        return queryset

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        # Busca unificada em Guias: quem le guias tambem pode abrir PDF legado
        if not (
            user_can_module(request.user, self.module_code, "read")
            or user_can_module(request.user, "guias", "read")
        ):
            ensure_module(request.user, self.module_code, "read")
        guide = self.get_object()
        try:
            loaded = load_guia_legado_file(guide)
        except GuideFileError as error:
            return Response({"detail": str(error)}, status=error.status_code)
        extension = "pdf" if loaded.content_type == "application/pdf" else "bin"
        response = _inline_file_response(
            loaded.data,
            loaded.content_type,
            "guia-legado-%s.%s" % (_safe_filename(guide.guia), extension),
        )
        response["X-RedGED-Origem"] = loaded.source
        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "guia_legado",
            entity_id=guide.pk,
            entity_label=label_for_instance(guide),
            detail="visualizacao pdf legado | origem=%s" % loaded.source,
        )
        return response


class LoteDeGuiaViewSet(OwnedModelViewSet):
    queryset = LoteDeGuia.objects.select_related("caixa", "lote", "status").all()
    serializer_class = LoteDeGuiaSerializer
    activity_entity = "guia_lote"
    module_code = "guias_lote"
    search_fields = (
        "guia",
        "empresa",
        "linha",
        "carro",
        "placa",
        "matricula_motorista",
        "nome_motorista",
        "lote__nome_do_lote",
    )

    _filtered = GuiaViewSet._filtered

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return LoteDeGuia.objects.none()
        queryset = super().get_queryset()
        queryset = scope_by_department(queryset, self.request.user, "lote__department")
        queryset = self._filtered(queryset)
        lote_id = self.request.query_params.get("lote_id", "").strip()
        if lote_id:
            if not lote_id.isdigit():
                raise ValidationError({"lote_id": "Informe um identificador numerico."})
            queryset = queryset.filter(lote_id=int(lote_id))
        status_id = self.request.query_params.get("status_id", "").strip()
        if status_id:
            if not status_id.isdigit():
                raise ValidationError({"status_id": "Informe um identificador numerico."})
            queryset = queryset.filter(status_id=int(status_id))
        return queryset

    @staticmethod
    def _ensure_guia_lote(user, acao, lote):
        # Guia sempre exige departamento com pode_guia (Operacional).
        ensure_can(
            user,
            acao,
            lote.department_id if lote is not None else None,
            Lote.Tipo.GUIA_1,
        )

    def perform_create(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        self._ensure_guia_lote(
            self.request.user, "criar", serializer.validated_data.get("lote")
        )
        super().perform_create(serializer)

    def perform_update(self, serializer):
        # Alterar status/dados = write; conferencia operacional tambem exige modulo conferencia no front.
        ensure_module(self.request.user, self.module_code, "write")
        user = self.request.user
        self._ensure_guia_lote(user, "editar", serializer.instance.lote)
        new_lote = serializer.validated_data.get("lote", serializer.instance.lote)
        if new_lote != serializer.instance.lote:
            self._ensure_guia_lote(user, "criar", new_lote)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        ensure_module(self.request.user, self.module_code, "write")
        _require_editor(self.request)
        self._ensure_guia_lote(self.request.user, "apagar", instance.lote)
        if _guide_status_blocks_deletion(instance):
            raise ValidationError(
                {
                    "detail": (
                        "Guia ja conferida; use Conferencia de lotes ou "
                        "contate administrador."
                    )
                }
            )
        for document in list(instance.documentos.all()):
            _delete_scan_document_instance(document)
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


class ScanDocumentViewSet(OwnedModelViewSet):
    queryset = ScanDocument.objects.select_related(
        "lote",
        "lote__department",
        "guia_vinculada",
        "guia_vinculada__status",
        "subject_folder",
        "document_type",
        "created_by",
    ).all()
    serializer_class = ScanDocumentSerializer
    search_fields = ("nome_original", "codigo_detectado", "lote__nome_do_lote")
    activity_entity = "documento"
    module_code = "digitalizacao"

    def get_queryset(self):
        user = self.request.user
        can_digital = user_can_module(user, self.module_code, "read")
        can_lotes = user_can_module(user, "lotes", "read")
        lote_id = self.request.query_params.get("lote_id", "").strip()
        if not can_digital and not can_lotes:
            return ScanDocument.objects.none()
        if not can_digital and self.action == "list" and not lote_id:
            return ScanDocument.objects.none()
        queryset = super().get_queryset()
        queryset = scope_by_department(queryset, user, "lote__department")
        if lote_id:
            if not lote_id.isdigit():
                raise ValidationError({"lote_id": "Informe um identificador numerico."})
            queryset = queryset.filter(lote_id=int(lote_id))
        return queryset

    _READ_ACTIONS = ("retrieve", "arquivo", "pre_visualizar_registro")
    # substituir_arquivo / processar_ocr usam acao editar via get_object

    def get_object(self):
        document = super().get_object()
        if self.action in self._READ_ACTIONS:
            acao = "ler"  # inclui a entrega do PDF para impressao
        elif self.action == "destroy":
            acao = "apagar"
        else:
            acao = "editar"
        ensure_can_lote(self.request.user, acao, document.lote)
        return document

    def create(self, request, *args, **kwargs):
        ensure_module(request.user, self.module_code, "write")
        _require_editor(request)
        lote_id = request.data.get("lote")
        if not str(lote_id or "").isdigit():
            raise ValidationError({"lote": "Selecione um lote valido."})
        lote = get_object_or_404(Lote.objects.select_related("department"), pk=int(lote_id))
        ensure_can_lote(request.user, "criar", lote)
        document = _create_scan_document(
            lote, request.FILES.get("arquivo"), request.user
        )
        reading = _process_document_reading(document, request.user)
        document.refresh_from_db()
        payload = self.get_serializer(document).data
        registration = _registration_payload(reading.get("registration"))
        if registration:
            payload["registro_guia"] = registration
        classification = reading.get("classification")
        if classification:
            payload["classificacao"] = classification
        if not reading.get("ok"):
            payload["leitura_erro"] = reading.get("error")
        return Response(payload, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def arquivo(self, request, pk=None):
        document = self.get_object()
        if not document.arquivo or _document_file_missing(document):
            return Response(
                {
                    "detail": (
                        "Arquivo do documento ausente no servidor. "
                        "Reenvie o PDF ou digitalize a guia novamente."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        content_type = _document_content_type(document)
        try:
            file_handle = document.arquivo.open("rb")
        except FileNotFoundError:
            return Response(
                {
                    "detail": (
                        "Arquivo do documento ausente no servidor. "
                        "Reenvie o PDF ou digitalize a guia novamente."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        response = FileResponse(
            file_handle,
            as_attachment=False,
            filename=_inline_filename(document, content_type),
            content_type=content_type,
        )
        # Permite exibir o arquivo no iframe do modal (mesma origem); o restante
        # do sistema continua com X-Frame-Options: DENY.
        response["X-Frame-Options"] = "SAMEORIGIN"
        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "documento",
            entity_id=document.pk,
            entity_label=label_for_instance(document),
            detail="visualizacao arquivo digitalizado",
        )
        return response

    @action(detail=True, methods=["post"], url_path="substituir-arquivo")
    def substituir_arquivo(self, request, pk=None):
        """Reenvia o PDF de um documento cujo arquivo sumiu ou corrompeu."""
        ensure_module(request.user, self.module_code, "execute")
        _require_editor(request)
        document = self.get_object()
        uploaded = request.FILES.get("arquivo")
        name = _validate_upload(uploaded)
        data = _read_upload_bytes(uploaded)
        if not data:
            raise ValidationError({"arquivo": "Arquivo vazio; envie o PDF novamente."})
        if document.arquivo:
            try:
                document.arquivo.delete(save=False)
            except Exception:  # noqa: BLE001
                pass
        document.nome_original = name
        document.arquivo.save(name, ContentFile(data, name=name), save=False)
        document.erro_processamento = ""
        document.alerta_processamento = ""
        document.status_processamento = ScanDocument.ProcessingStatus.PENDING
        document.save(
            update_fields=[
                "arquivo",
                "nome_original",
                "erro_processamento",
                "alerta_processamento",
                "status_processamento",
            ]
        )
        if _document_file_missing(document):
            raise ValidationError(
                {"arquivo": "Falha ao gravar o arquivo no servidor. Tente novamente."}
            )
        reading = _process_document_reading(document, request.user)
        document.refresh_from_db()
        payload = self.get_serializer(document).data
        registration = _registration_payload(reading.get("registration"))
        if registration:
            payload["registro_guia"] = registration
        if not reading.get("ok"):
            payload["leitura_erro"] = reading.get("error")
        return Response(payload)

    @action(detail=True, methods=["patch"], url_path="classificacao")
    def classificacao(self, request, pk=None):
        """Confirma pasta e tipo de documento (lotes Documento / acervo)."""
        ensure_module(request.user, self.module_code, "write")
        _require_editor(request)
        document = self.get_object()
        lote = document.lote
        if not is_department_document_lote(lote):
            raise ValidationError(
                {"detail": "Classificacao de acervo so se aplica a lotes Documento."}
            )
        if document.department_document_id:
            raise ValidationError({"detail": "Documento ja enviado ao acervo."})
        folder_id = request.data.get("subject_folder")
        type_id = request.data.get("document_type")
        nome_original = request.data.get("nome_original")
        aceitar_sugestao = str(
            request.data.get("aceitar_sugestao") or ""
        ).strip().lower() in ("1", "true", "yes", "on")
        updates = []
        tipo_aprendido = False
        if nome_original is not None:
            name = str(nome_original).strip()
            if not name:
                raise ValidationError({"nome_original": "Informe o nome do documento."})
            if len(name) > 255:
                raise ValidationError(
                    {"nome_original": "Nome do documento muito longo (max. 255)."}
                )
            document.nome_original = name
            updates.append("nome_original")
        if folder_id is not None:
            if folder_id in ("", None):
                document.subject_folder = None
                updates.append("subject_folder")
            else:
                folder = get_object_or_404(
                    SubjectFolder.objects.select_related("department"), pk=int(folder_id)
                )
                if folder.department_id != lote.department_id:
                    raise ValidationError(
                        {"subject_folder": "Pasta de outro departamento."}
                    )
                ensure_can(request.user, "editar", folder.department_id)
                document.subject_folder = folder
                updates.append("subject_folder")
        if aceitar_sugestao and type_id is None:
            # Promove suggested_document_type_codigo → DocumentType (cria se faltar).
            from core.integrations.document_types_catalog import (
                NON_LEARNABLE_TYPES,
                catalog_meta,
                ensure_document_type,
            )

            codigo = (document.suggested_document_type_codigo or "").strip().lower()
            if not codigo:
                raise ValidationError(
                    {"aceitar_sugestao": "Documento sem tipo sugerido pelo OCR."}
                )
            if codigo in NON_LEARNABLE_TYPES or not catalog_meta(codigo):
                raise ValidationError(
                    {
                        "aceitar_sugestao": (
                            f'Tipo "{codigo}" nao pode ser cadastrado automaticamente. '
                            "Escolha um tipo manualmente."
                        )
                    }
                )
            ensure_can(request.user, "editar", lote.department_id)
            doc_type, created = ensure_document_type(lote.department_id, codigo)
            if doc_type is None:
                raise ValidationError(
                    {"aceitar_sugestao": f'Nao foi possivel criar o tipo "{codigo}".'}
                )
            document.document_type = doc_type
            updates.append("document_type")
            tipo_aprendido = created
            type_id = None  # ja aplicado
        if type_id is not None:
            if type_id in ("", None):
                document.document_type = None
                updates.append("document_type")
            else:
                doc_type = get_object_or_404(
                    DocumentType.objects.select_related("department"), pk=int(type_id)
                )
                if doc_type.department_id != lote.department_id:
                    raise ValidationError(
                        {"document_type": "Tipo de outro departamento."}
                    )
                document.document_type = doc_type
                updates.append("document_type")
        if updates:
            document.save(update_fields=updates)
        payload = self.get_serializer(document).data
        if tipo_aprendido:
            payload["tipo_aprendido"] = True
            payload["tipo_aprendido_codigo"] = document.document_type.codigo
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="processar-ocr")
    def processar_ocr(self, request, pk=None):
        ensure_module(request.user, self.module_code, "execute")
        _require_editor(request)
        document = self.get_object()
        if _document_file_missing(document):
            message = (
                "Arquivo do documento ausente no servidor. "
                "Reenvie o PDF ou digitalize a guia novamente."
            )
            document.mark_processing_result(error=message)
            return Response(
                {
                    "detail": message,
                    "arquivo_ausente": True,
                    "documento": self.get_serializer(document).data,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        preciso = str(
            request.data.get("preciso")
            or request.query_params.get("preciso")
            or ""
        ).strip().lower() in ("1", "true", "yes", "on")
        reading = _process_document_reading(
            document,
            request.user,
            force_llm=preciso,
            replace_type=preciso,
        )
        document.refresh_from_db()
        if not reading.get("ok"):
            # 422: falha do documento (PDF), nao indisponibilidade do servico.
            return Response(
                {
                    "detail": reading.get("error"),
                    "arquivo_ausente": "ausente" in str(reading.get("error") or "").lower(),
                    "documento": self.get_serializer(document).data,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        payload = self.get_serializer(document).data
        registration = _registration_payload(reading.get("registration"))
        if registration:
            payload["registro_guia"] = registration
        classification = reading.get("classification")
        if classification:
            payload["classificacao"] = classification
        return Response(payload)

    @action(detail=True, methods=["get"], url_path="pre-visualizar-registro")
    def pre_visualizar_registro(self, request, pk=None):
        document = self.get_object()
        guide_code = str(request.query_params.get("guia", "")).strip()
        preview = preview_registration(document, guide_code)
        preview["documento_id"] = document.id
        preview["arquivo_url"] = self.get_serializer(document).data.get("arquivo_url")
        return Response(preview)

    @action(detail=True, methods=["patch"], url_path="corrigir-leitura")
    def corrigir_leitura(self, request, pk=None):
        _require_editor(request)
        document = self.get_object()
        guide_code = str(request.data.get("guia", "")).strip()
        if not guide_code or len(guide_code) > 255:
            raise ValidationError({"guia": "Informe um numero de guia valido."})
        apply_reading_correction(document, guide_code)
        if document.guia_vinculada_id and document.guia_vinculada.guia != guide_code:
            guide = document.guia_vinculada
            guide.guia = guide_code
            guide.save(update_fields=["guia"])
        document.refresh_from_db()
        return Response(self.get_serializer(document).data)

    @action(detail=True, methods=["post"], url_path="registrar-guia")
    def registrar_guia(self, request, pk=None):
        _require_editor(request)
        document = self.get_object()
        guide_code = str(request.data.get("guia", "")).strip()
        manual = bool(request.data.get("manual", True))
        overrides = {}
        for field in (
            "data_guia",
            "empresa",
            "linha",
            "carro",
            "placa",
            "matricula_motorista",
            "nome_motorista",
        ):
            if field in request.data:
                overrides[field] = request.data.get(field)
        result = register_document_guide(
            document,
            guide_code,
            request.user,
            mode="manual" if manual else "auto",
            manual=manual,
            overrides=overrides or None,
            prefer_existing=True,
        )
        document.refresh_from_db()
        return Response(
            {
                "ok": result["ok"],
                "status": result["status"],
                "missing_fields": result["missing_fields"],
                "oracle_found": result["oracle_found"],
                "oracle_status": result["oracle_status"],
                "guia_id": result["guia_id"],
                "documento": self.get_serializer(document).data,
            },
            status=status.HTTP_200_OK if result["ok"] else status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"], url_path="vincular-guia")
    def vincular_guia(self, request, pk=None):
        _require_editor(request)
        document = self.get_object()
        if document.guia_vinculada_id:
            return Response(self.get_serializer(document).data)

        guide_code = str(request.data.get("guia", "")).strip()
        if not guide_code or len(guide_code) > 255:
            raise ValidationError({"guia": "Informe um numero de guia valido."})
        if not link_document_to_guia(
            document, guide_code, request.user, prefer_existing=True
        ):
            raise ValidationError(
                {"guia": "Nao foi possivel vincular esta guia ao documento."}
            )
        document.refresh_from_db()
        return Response(self.get_serializer(document).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        _require_editor(self.request)
        guide = instance.guia_vinculada
        guide_id = instance.guia_vinculada_id
        if guide and _guide_status_blocks_deletion(guide):
            raise ValidationError(
                {
                    "detail": (
                        "Guia ja conferida; use Conferencia de lotes ou "
                        "contate administrador."
                    )
                }
            )
        self._log_activity(ActivityLog.Action.DELETE, instance)
        _delete_scan_document_instance(instance)
        if guide_id and not ScanDocument.objects.filter(
            guia_vinculada_id=guide_id
        ).exists():
            LoteDeGuia.objects.filter(pk=guide_id).delete()


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def scanner_devices(request):
    try:
        capabilities = scanner_capabilities()
        # O aplicativo usa somente o scanner local da impressora (USB/TWAIN/WIA).
        scan_result = list_scanners(local_only=True)
        devices = [
            item
            for item in scan_result.devices
            if item.get("source") != "network"
            and item.get("location") != "network"
            and (item.get("driver") or item.get("interface") or "").lower() != "escl"
        ]
        return Response(
            {
                "devices": devices,
                "device_count": len(devices),
                "network_device_count": 0,
                "discovery": scan_result.discovery,
                "warnings": scan_result.warnings,
                "discovery_summary": scan_result.discovery_summary,
                "deep_scan": False,
                "mdns_scan": False,
                "auto_discovery": False,
                "network_refresh": False,
                "local_only": True,
                "refreshed_at": timezone.now().isoformat(),
                "default_device": get_default_scanner_device(),
                "backend": capabilities["backend"],
                "capabilities": capabilities,
                "agent": scanner_agent_info(request),
                "wasabi": wasabi_status_for_api(),
            }
        )
    except RuntimeError as error:
        return Response({"detail": str(error)}, status=503)


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def ocr_status(request):
    payload = get_ocr_status()
    payload.update(get_barcode_status())
    payload["refreshed_at"] = timezone.now().isoformat()
    return Response(payload)


@api_view(["POST"])
@permission_classes([GEDGroupPermission])
def append_escl_network_host(request):
    _require_editor(request)
    raw = str(request.data.get("hosts") or request.data.get("host") or "").strip()
    if not raw:
        raise ValidationError({"hosts": "Informe um IP ou hostname do multifuncional."})
    merged = append_escl_network_hosts(raw)
    return Response(
        {
            "hosts": merged,
            "escl_network_hosts": "\n".join(merged),
        }
    )


@api_view(["POST"])
@permission_classes([GEDGroupPermission])
def scan_into_lot(request, lote_id):
    ensure_module(request.user, "digitalizacao", "execute")
    _require_editor(request)
    lote = _get_lote_for(request, lote_id, "criar")
    try:
        device = _resolve_scanner_device(request)
    except RuntimeError as error:
        return Response({"detail": str(error)}, status=503)

    try:
        with tempfile.TemporaryDirectory(prefix="redged-scan-") as directory:
            output_path = Path(directory) / "digitalizacao.pdf"
            scan_pdf(device, str(output_path))
            upload = ContentFile(output_path.read_bytes(), name="digitalizacao.pdf")
            document = _create_scan_document(
                lote,
                upload,
                request.user,
                filename="Digitalizacao do scanner",
            )
            _process_document_reading(document, request.user)
            document.refresh_from_db()
    except (RuntimeError, OSError, ValidationError) as error:
        detail = error.detail if isinstance(error, ValidationError) else str(error)
        return Response({"detail": detail}, status=503)
    return Response(
        ScanDocumentSerializer(document, context={"request": request}).data,
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([GEDGroupPermission])
def scan_batch_into_lot(request, lote_id):
    ensure_module(request.user, "digitalizacao", "execute")
    _require_editor(request)
    lote = _get_lote_for(request, lote_id, "criar")
    try:
        device = _resolve_scanner_device(request)
    except RuntimeError as error:
        return Response({"detail": str(error)}, status=503)

    source = str(request.data.get("source") or _default_scan_source()).strip().lower()
    try:
        dpi = int(request.data.get("dpi") or _default_scan_dpi())
    except (TypeError, ValueError):
        dpi = _default_scan_dpi()

    try:
        with tempfile.TemporaryDirectory(prefix="redged-batch-scan-") as directory:
            pdf_paths = scan_batch_split_pdf(
                device, directory, source=source, dpi=dpi
            )
            documents = []
            for index, pdf_path in enumerate(pdf_paths, start=1):
                pdf_file = Path(pdf_path)
                upload = ContentFile(
                    pdf_file.read_bytes(),
                    name=pdf_file.name,
                )
                documents.append(
                    _create_scan_document(
                        lote,
                        upload,
                        request.user,
                        filename="Guia %s" % index,
                    )
                )
    except ValidationError:
        raise
    except (RuntimeError, OSError, ValueError) as error:
        return Response({"detail": str(error)}, status=503)

    serializer = ScanDocumentSerializer(
        documents, many=True, context={"request": request}
    )
    return Response(
        {"pages_scanned": len(documents), "documentos": serializer.data},
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([GEDGroupPermission])
def process_lote(request, lote_id):
    _require_editor(request)
    lote = _get_lote_for(request, lote_id, "editar")
    ensure_module(
        request.user,
        "digitalizacao",
        "execute",
        department_id=lote.department_id,
    )
    is_archive = is_department_document_lote(lote)
    documents = ScanDocument.objects.filter(lote=lote).order_by("id")
    if is_archive:
        documents = documents.filter(department_document__isnull=True)
    else:
        documents = documents.filter(guia_vinculada__isnull=True)
    summary = {
        "processados": 0,
        "vinculados": 0,
        "registrados": 0,
        "classificados": 0,
        "revisao": 0,
        "oracle_erro": 0,
        "erros": [],
        "modo": "documento" if is_archive else "guia",
    }

    if (
        not is_archive
        and str(request.query_params.get("reprocessar", "")).strip().lower()
        in (
            "1",
            "true",
            "yes",
        )
    ):
        summary["reprocessados"] = 0
        pending_documents = ScanDocument.objects.filter(
            lote=lote,
            guia_vinculada__isnull=False,
            guia_vinculada__status__name="Aguardando conferencia",
        ).exclude(codigo_detectado="").order_by("id")
        for document in pending_documents:
            summary["reprocessados"] += 1
            try:
                result = register_document_guide(
                    document,
                    document.codigo_detectado,
                    request.user,
                    mode="auto",
                    prefer_existing=True,
                )
            except Exception as error:  # noqa: BLE001
                summary["erros"].append(
                    {
                        "documento_id": document.id,
                        "detail": _registration_failure_message(error),
                    }
                )
                continue
            if result.get("ok"):
                summary["registrados"] += 1
            else:
                summary["revisao"] += 1
                if result.get("oracle_status") == "unavailable":
                    summary["oracle_erro"] += 1

    for document in documents:
        summary["processados"] += 1
        reading = _process_document_reading(document, request.user)
        document.refresh_from_db()
        if not reading.get("ok"):
            summary["erros"].append(
                {
                    "documento_id": document.id,
                    "detail": reading.get("error") or "Falha no OCR.",
                }
            )
            continue
        if document.status_processamento == ScanDocument.ProcessingStatus.FAILED:
            summary["erros"].append(
                {
                    "documento_id": document.id,
                    "detail": document.erro_processamento or "Falha no OCR.",
                }
            )
            continue

        if is_archive:
            if document.document_type_id or document.suggested_document_type_codigo:
                summary["classificados"] += 1
            if not document.subject_folder_id:
                summary["revisao"] += 1
            continue

        registration = reading.get("registration")
        code = (document.codigo_detectado or "").strip()
        if not code:
            summary["revisao"] += 1
            continue
        if registration:
            if registration.get("guia_id"):
                summary["vinculados"] += 1
            if registration.get("ok"):
                summary["registrados"] += 1
            else:
                summary["revisao"] += 1
                if registration.get("oracle_status") == "unavailable":
                    summary["oracle_erro"] += 1
            continue
        result = register_document_guide(
            document, code, request.user, mode="auto", prefer_existing=True
        )
        if result.get("guia_id"):
            summary["vinculados"] += 1
        if result.get("ok"):
            summary["registrados"] += 1
        else:
            summary["revisao"] += 1
            if result.get("oracle_status") == "unavailable":
                summary["oracle_erro"] += 1

    return Response(summary)


@api_view(["POST"])
@permission_classes([GEDGroupPermission])
def send_lote(request, lote_id):
    """Passo 4: guias -> Guia/Wasabi; Documento -> acervo do departamento/Wasabi."""
    _require_editor(request)
    lote = _get_lote_for(request, lote_id, "editar")
    ensure_module(
        request.user,
        "digitalizacao",
        "execute",
        department_id=lote.department_id,
    )
    log_activity(
        request.user,
        ActivityLog.Action.EXPORT,
        "lote",
        entity_id=lote.pk,
        entity_label=label_for_instance(lote),
        detail=(
            "envio lote documento para acervo"
            if is_department_document_lote(lote)
            else "envio lote para base definitiva"
        ),
    )
    if is_department_document_lote(lote):
        return Response(send_department_documents_lote(lote, request.user))
    if request.query_params.get("stream") == "1":

        def event_stream():
            for event in iter_send_lot_to_database(lote, request.user):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingHttpResponse(event_stream(), content_type="application/x-ndjson")
    return Response(send_lot_to_database(lote, request.user))


REPORT_MAX_CUSTOM_DAYS = 731
REPORT_WEEKLY_SERIE_DIAS = 90
REPORT_CACHE_TTL_SECONDS = 45
_REPORT_RESPONSE_CACHE = {}


def _operational_report_window(request):
    hoje = timezone.localdate()
    data_inicial = parse_date(request.query_params.get("data_inicial") or "")
    data_final = parse_date(request.query_params.get("data_final") or "")
    if data_inicial and data_final and data_inicial <= data_final:
        dias = (data_final - data_inicial).days + 1
        return data_inicial, data_final, dias
    try:
        dias = int(request.query_params.get("periodo_dias") or 14)
    except (TypeError, ValueError):
        dias = 14
    if dias not in (7, 14, 30, 90):
        dias = 14
    fim = hoje
    inicio = hoje - timedelta(days=dias - 1)
    return inicio, fim, dias


def _q_created_at_period(inicio, fim):
    return Q(created_at__date__gte=inicio, created_at__date__lte=fim)


def _q_data_guia_period(inicio, fim):
    """Filtra por data_guia; sem data na guia, usa created_at (operacao x legado)."""
    return Q(data_guia__gte=inicio, data_guia__lte=fim) | Q(
        data_guia__isnull=True,
        created_at__date__gte=inicio,
        created_at__date__lte=fim,
    )


def _period_filter_created_at(queryset, inicio, fim):
    return queryset.filter(_q_created_at_period(inicio, fim))


def _period_filter_data_guia(queryset, inicio, fim):
    return queryset.filter(_q_data_guia_period(inicio, fim))


def _report_filtro_dict(
    inicio, fim, dias, *, department_id=None, department=None, user=None
):
    filtro = {
        "de": str(inicio),
        "ate": str(fim),
        "dias": dias,
        "criterio": "data_guia",
        "criterio_digitalizacao": "data_guia_vinculada_ou_created_at",
        "serie_resolucao": "semanal" if dias > REPORT_WEEKLY_SERIE_DIAS else "diaria",
        "department_id": department_id,
        "department_nome": "",
        "department_slug": "",
    }
    if department_id and department is not None:
        filtro["department_nome"] = department.nome or ""
        filtro["department_slug"] = department.slug or ""
    elif department_id:
        row = Department.objects.filter(pk=department_id).only("nome", "slug").first()
        if row:
            filtro["department_nome"] = row.nome or ""
            filtro["department_slug"] = row.slug or ""
    elif user is not None and is_app_admin(user):
        filtro["department_nome"] = "Todos os setores"
    return filtro


def _report_department_meta(department_id):
    if not department_id:
        return None
    return Department.objects.filter(pk=department_id).only("id", "nome", "slug", "pode_guia").first()


def _report_allows_cadastro_enrichment(department_id, department=None):
    """Guia definitiva e serie de cadastro so fazem sentido no Operacional."""
    if department_id is None:
        return True
    dept = department or _report_department_meta(department_id)
    return bool(dept and dept.pode_guia)


def _q_scan_document_period(inicio, fim):
    return Q(
        guia_vinculada__data_guia__gte=inicio,
        guia_vinculada__data_guia__lte=fim,
    ) | Q(
        Q(guia_vinculada__isnull=True) | Q(guia_vinculada__data_guia__isnull=True),
        created_at__date__gte=inicio,
        created_at__date__lte=fim,
    )


def _period_filter_scans(queryset, inicio, fim):
    return queryset.filter(_q_scan_document_period(inicio, fim))


def _report_enriquecer_cadastro(request):
    raw = request.query_params.get("enriquecer_cadastro")
    if raw is None:
        return True
    return str(raw).lower() not in ("0", "false", "no")


def _report_cache_key(
    user_id, inicio, fim, escopo, enriquecer_cadastro=None, department_id=None
):
    return (
        int(user_id or 0),
        str(inicio),
        str(fim),
        escopo or "",
        enriquecer_cadastro,
        department_id,
    )


def _report_cache_get(key):
    row = _REPORT_RESPONSE_CACHE.get(key)
    if not row:
        return None
    payload, expires = row
    if timezone.now() > expires:
        _REPORT_RESPONSE_CACHE.pop(key, None)
        return None
    return payload


def _report_cache_set(key, payload):
    _REPORT_RESPONSE_CACHE[key] = (
        payload,
        timezone.now() + timedelta(seconds=REPORT_CACHE_TTL_SECONDS),
    )


def _status_breakdowns_periodo(scoped_guias, scoped_docs, inicio, fim):
    guias_periodo = _period_filter_data_guia(scoped_guias, inicio, fim)
    docs_periodo = _period_filter_created_at(scoped_docs, inicio, fim)
    guias_por_status = list(
        guias_periodo.values("status__name")
        .annotate(total=Count("id"))
        .order_by("status__name")
    )
    documentos_por_status = list(
        docs_periodo.values("status_processamento")
        .annotate(total=Count("id"))
        .order_by("status_processamento")
    )
    return guias_por_status, documentos_por_status


def _daily_count_map(queryset, inicio, fim):
    rows = (
        _period_filter_created_at(queryset, inicio, fim)
        .annotate(dia=TruncDate("created_at"))
        .values("dia")
        .annotate(total=Count("id"))
    )
    return {str(row["dia"]): int(row["total"] or 0) for row in rows if row["dia"]}


def _daily_count_map_scans(queryset, inicio, fim):
    rows = (
        _period_filter_scans(queryset, inicio, fim)
        .annotate(
            dia=Coalesce(
                "guia_vinculada__data_guia",
                TruncDate("created_at"),
                output_field=DateField(),
            )
        )
        .values("dia")
        .annotate(total=Count("id"))
    )
    return {str(row["dia"]): int(row["total"] or 0) for row in rows if row["dia"]}


def _weekly_map_from_queryset(queryset, inicio, fim, *, ref_builder):
    rows = (
        ref_builder(queryset, inicio, fim)
        .annotate(semana=TruncWeek("ref"))
        .values("semana")
        .annotate(total=Count("id"))
    )
    return {str(row["semana"]): int(row["total"] or 0) for row in rows if row["semana"]}


def _annotate_ref_data_guia(queryset, inicio, fim):
    return _period_filter_data_guia(queryset, inicio, fim).annotate(
        ref=Coalesce("data_guia", TruncDate("created_at"), output_field=DateField())
    )


def _annotate_ref_scans(queryset, inicio, fim):
    return _period_filter_scans(queryset, inicio, fim).annotate(
        ref=Coalesce(
            "guia_vinculada__data_guia",
            TruncDate("created_at"),
            output_field=DateField(),
        )
    )


def _annotate_ref_scan_created_at(queryset, inicio, fim):
    return _period_filter_created_at(queryset, inicio, fim).annotate(
        ref=TruncDate("created_at")
    )


def _serie_maps_for_window(scoped_guias, scoped_docs, inicio, fim, dias):
    if dias > REPORT_WEEKLY_SERIE_DIAS:
        guias_map = _weekly_map_from_queryset(
            scoped_guias, inicio, fim, ref_builder=_annotate_ref_data_guia
        )
        docs_epoca_map = _weekly_map_from_queryset(
            scoped_docs, inicio, fim, ref_builder=_annotate_ref_scans
        )
        docs_scan_map = _weekly_map_from_queryset(
            scoped_docs,
            inicio,
            fim,
            ref_builder=_annotate_ref_scan_created_at,
        )
        return guias_map, docs_epoca_map, docs_scan_map, _iter_bucket_series
    guias_map = _daily_count_map_data_guia(scoped_guias, inicio, fim)
    docs_epoca_map = _daily_count_map_scans(scoped_docs, inicio, fim)
    docs_scan_map = _daily_count_map(scoped_docs, inicio, fim)
    return guias_map, docs_epoca_map, docs_scan_map, _iter_daily_series


def _daily_count_map_data_guia(queryset, inicio, fim):
    rows = (
        _period_filter_data_guia(queryset, inicio, fim)
        .annotate(
            dia=Coalesce("data_guia", TruncDate("created_at"), output_field=DateField())
        )
        .values("dia")
        .annotate(total=Count("id"))
    )
    return {str(row["dia"]): int(row["total"] or 0) for row in rows if row["dia"]}


def _iter_daily_series(inicio, fim, field_map):
    """field_map: { response_key: {date_str: count} }."""
    out = []
    cursor = inicio
    while cursor <= fim:
        key = str(cursor)
        point = {"data": key}
        for response_key, data_map in field_map.items():
            point[response_key] = int(data_map.get(key) or 0)
        out.append(point)
        cursor += timedelta(days=1)
    return out


def _monday_on_or_before(d):
    return d - timedelta(days=(d.weekday()) % 7)


def _iter_bucket_series(inicio, fim, field_map):
    """Serie semanal: chaves de segunda-feira (TruncWeek)."""
    out = []
    cursor = _monday_on_or_before(inicio)
    end = fim
    while cursor <= end:
        key = str(cursor)
        point = {"data": key}
        for response_key, data_map in field_map.items():
            point[response_key] = int(data_map.get(key) or 0)
        out.append(point)
        cursor += timedelta(days=7)
    return out


def _comparativo_par_data_guia(queryset, inicio, fim):
    duracao = (fim - inicio).days + 1
    prev_fim = inicio - timedelta(days=1)
    prev_inicio = prev_fim - timedelta(days=duracao - 1)
    agg = queryset.aggregate(
        atual_dg=Count("id", filter=Q(data_guia__gte=inicio, data_guia__lte=fim)),
        atual_cr=Count(
            "id",
            filter=Q(
                data_guia__isnull=True,
                created_at__date__gte=inicio,
                created_at__date__lte=fim,
            ),
        ),
        ant_dg=Count(
            "id", filter=Q(data_guia__gte=prev_inicio, data_guia__lte=prev_fim)
        ),
        ant_cr=Count(
            "id",
            filter=Q(
                data_guia__isnull=True,
                created_at__date__gte=prev_inicio,
                created_at__date__lte=prev_fim,
            ),
        ),
    )
    return {
        "atual": int(agg["atual_dg"] or 0) + int(agg["atual_cr"] or 0),
        "anterior": int(agg["ant_dg"] or 0) + int(agg["ant_cr"] or 0),
        "de": str(inicio),
        "ate": str(fim),
    }


def _comparativo_par_scans(queryset, inicio, fim):
    duracao = (fim - inicio).days + 1
    prev_fim = inicio - timedelta(days=1)
    prev_inicio = prev_fim - timedelta(days=duracao - 1)
    vinculada = Q(
        guia_vinculada__data_guia__gte=inicio,
        guia_vinculada__data_guia__lte=fim,
    )
    vinculada_ant = Q(
        guia_vinculada__data_guia__gte=prev_inicio,
        guia_vinculada__data_guia__lte=prev_fim,
    )
    fallback = Q(
        Q(guia_vinculada__isnull=True) | Q(guia_vinculada__data_guia__isnull=True),
        created_at__date__gte=inicio,
        created_at__date__lte=fim,
    )
    fallback_ant = Q(
        Q(guia_vinculada__isnull=True) | Q(guia_vinculada__data_guia__isnull=True),
        created_at__date__gte=prev_inicio,
        created_at__date__lte=prev_fim,
    )
    agg = queryset.aggregate(
        atual_v=Count("id", filter=vinculada),
        atual_c=Count("id", filter=fallback),
        ant_v=Count("id", filter=vinculada_ant),
        ant_c=Count("id", filter=fallback_ant),
    )
    return {
        "atual": int(agg["atual_v"] or 0) + int(agg["atual_c"] or 0),
        "anterior": int(agg["ant_v"] or 0) + int(agg["ant_c"] or 0),
        "de": str(inicio),
        "ate": str(fim),
    }


def _comparativo_par(queryset, inicio, fim, *, by_data_guia=False, scans=False):
    if by_data_guia:
        return _comparativo_par_data_guia(queryset, inicio, fim)
    if scans:
        return _comparativo_par_scans(queryset, inicio, fim)
    duracao = (fim - inicio).days + 1
    prev_fim = inicio - timedelta(days=1)
    prev_inicio = prev_fim - timedelta(days=duracao - 1)
    period_q = _q_created_at_period
    agg = queryset.aggregate(
        atual=Count("id", filter=period_q(inicio, fim)),
        anterior=Count("id", filter=period_q(prev_inicio, prev_fim)),
    )
    return {
        "atual": int(agg["atual"] or 0),
        "anterior": int(agg["anterior"] or 0),
        "de": str(inicio),
        "ate": str(fim),
    }


_ORACLE_PING_CACHE = {"checked_at": None, "integrado": False}


def _oracle_integrado_cached():
    configured = is_oracle_configured()
    if not configured:
        _ORACLE_PING_CACHE["checked_at"] = timezone.now()
        _ORACLE_PING_CACHE["integrado"] = False
        return False
    checked_at = _ORACLE_PING_CACHE.get("checked_at")
    if checked_at and (timezone.now() - checked_at).total_seconds() < 120:
        return bool(_ORACLE_PING_CACHE["integrado"])
    integrado = ping_oracle()
    _ORACLE_PING_CACHE["checked_at"] = timezone.now()
    _ORACLE_PING_CACHE["integrado"] = integrado
    return integrado


def _nome_operador_usuario(user_row):
    first = (user_row.get("first_name") or "").strip()
    last = (user_row.get("last_name") or "").strip()
    nome = ("%s %s" % (first, last)).strip()
    return nome or user_row.get("username") or ""


def _build_operadores_resumo():
    """Agrega Guia por created_by (mais rapido que annotate em todos os usuarios)."""
    User = get_user_model()
    hoje = timezone.localdate()
    totais_por_user = {
        int(row["created_by"]): int(row["total"] or 0)
        for row in Guia.objects.values("created_by")
        .annotate(total=Count("id"))
        .iterator()
        if row["created_by"]
    }
    hoje_por_user = {
        int(row["created_by"]): int(row["total"] or 0)
        for row in Guia.objects.filter(created_at__date=hoje)
        .values("created_by")
        .annotate(total=Count("id"))
        .iterator()
        if row["created_by"]
    }
    usuarios = list(
        User.objects.filter(is_active=True).values(
            "id", "username", "first_name", "last_name"
        )
    )
    payload = []
    for row in usuarios:
        uid = row["id"]
        payload.append(
            {
                "username": row["username"],
                "nome": _nome_operador_usuario(row),
                "total_guias": totais_por_user.get(uid, 0),
                "guias_hoje": hoje_por_user.get(uid, 0),
            }
        )
    payload.sort(
        key=lambda item: (-item["total_guias"], item["username"] or ""),
    )
    return {
        "top_operadores": payload[:8],
        "usuarios_resumo": payload[:200],
    }


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def operational_report_operadores(request):
    ensure_module(request.user, "relatorios", "read")
    if not is_app_admin(request.user):
        raise PermissionDenied("Somente administradores podem listar operadores.")
    return Response(_build_operadores_resumo())


def _operational_report_period_payload(
    user,
    inicio,
    fim,
    *,
    enriquecer_cadastro=True,
    department_id=None,
    department=None,
):
    scoped_guias = scope_by_department_for_report(
        LoteDeGuia.objects.all(),
        user,
        "lote__department",
        department_id=department_id,
    )
    scoped_docs = scope_by_department_for_report(
        ScanDocument.objects.all(),
        user,
        "lote__department",
        department_id=department_id,
    )
    dias = (fim - inicio).days + 1
    guias_por_dia, docs_epoca_por_dia, docs_scan_por_dia, series_fn = (
        _serie_maps_for_window(scoped_guias, scoped_docs, inicio, fim, dias)
    )
    serie_field_map = {
        "guias_em_lotes": guias_por_dia,
        "arquivos_digitalizados": docs_epoca_por_dia,
        "arquivos_digitalizados_scan": docs_scan_por_dia,
    }
    comparativo = {
        "guias_em_lotes": _comparativo_par(
            scoped_guias, inicio, fim, by_data_guia=True
        ),
        "arquivos_digitalizados": _comparativo_par(
            scoped_docs, inicio, fim, scans=True
        ),
        "arquivos_digitalizados_scan": _comparativo_par(scoped_docs, inicio, fim),
    }
    guias_por_status, documentos_por_status = _status_breakdowns_periodo(
        scoped_guias, scoped_docs, inicio, fim
    )
    totais_periodo = {
        "guias_em_lotes": comparativo["guias_em_lotes"]["atual"],
        "arquivos_digitalizados": comparativo["arquivos_digitalizados"]["atual"],
        "arquivos_digitalizados_scan": comparativo[
            "arquivos_digitalizados_scan"
        ]["atual"],
        "guias_cadastradas": None,
    }
    if enriquecer_cadastro and not _report_allows_cadastro_enrichment(
        department_id, department
    ):
        enriquecer_cadastro = False
    payload = {
        "escopo": "periodo",
        "filtro": _report_filtro_dict(
            inicio,
            fim,
            dias,
            department_id=department_id,
            department=department,
            user=user,
        ),
        "serie_diaria": series_fn(inicio, fim, serie_field_map),
        "comparativo": comparativo,
        "guias_por_status": guias_por_status,
        "documentos_por_status": documentos_por_status,
        "totais": {"periodo": totais_periodo},
    }
    if is_app_admin(user) and enriquecer_cadastro:
        guia_qs = Guia.objects.all()
        guias_com_arquivo_q = ~Q(arquivo="")
        if dias > REPORT_WEEKLY_SERIE_DIAS:
            guias_cadastro_por_dia = _weekly_map_from_queryset(
                guia_qs, inicio, fim, ref_builder=_annotate_ref_data_guia
            )
        else:
            guias_cadastro_por_dia = _daily_count_map_data_guia(guia_qs, inicio, fim)
        guias_arquivo_novas_por_dia = {
            str(row["dia"]): int(row["total"] or 0)
            for row in _period_filter_data_guia(guia_qs, inicio, fim)
            .annotate(
                dia=Coalesce(
                    "data_guia", TruncDate("created_at"), output_field=DateField()
                )
            )
            .values("dia")
            .annotate(total=Count("id", filter=guias_com_arquivo_q))
            if row["dia"]
        }
        for index, day_point in enumerate(payload["serie_diaria"]):
            day_point["guias_cadastradas"] = int(
                guias_cadastro_por_dia.get(day_point["data"]) or 0
            )
            day_point["guias_com_arquivo_novas"] = int(
                guias_arquivo_novas_por_dia.get(day_point["data"]) or 0
            )
        comparativo["guias_cadastradas"] = _comparativo_par(
            guia_qs, inicio, fim, by_data_guia=True
        )
        payload["totais"]["periodo"]["guias_cadastradas"] = comparativo[
            "guias_cadastradas"
        ]["atual"]
    return payload


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def operational_report(request):
    ensure_module(request.user, "relatorios", "read")
    user = request.user
    department_id = resolve_report_department_id(
        user, request.query_params.get("department_id")
    )
    department = _report_department_meta(department_id)
    inicio, fim, dias = _operational_report_window(request)
    custom_start = parse_date(request.query_params.get("data_inicial") or "")
    if custom_start and dias > REPORT_MAX_CUSTOM_DAYS:
        return Response(
            {
                "detail": (
                    f"O intervalo maximo permitido e {REPORT_MAX_CUSTOM_DAYS} dias."
                )
            },
            status=400,
        )
    escopo = request.query_params.get("escopo") or ""
    enriquecer_cadastro = (
        _report_enriquecer_cadastro(request) if escopo == "periodo" else None
    )
    cache_key = _report_cache_key(
        user.pk, inicio, fim, escopo, enriquecer_cadastro, department_id
    )
    cached = _report_cache_get(cache_key)
    if cached is not None:
        return Response(cached)
    if escopo == "periodo":
        payload = _operational_report_period_payload(
            user,
            inicio,
            fim,
            enriquecer_cadastro=enriquecer_cadastro,
            department_id=department_id,
            department=department,
        )
        _report_cache_set(cache_key, payload)
        return Response(payload)

    detail_dept = department.nome if department else "todos"
    log_activity(
        request.user,
        ActivityLog.Action.EXPORT,
        "relatorio",
        entity_label="operacional",
        detail=f"consulta relatorio operacional ({detail_dept})",
    )
    scoped_lotes = scope_by_department_for_report(
        Lote.objects.all(), user, "department", department_id=department_id
    )
    scoped_guias = scope_by_department_for_report(
        LoteDeGuia.objects.all(), user, "lote__department", department_id=department_id
    )
    scoped_docs = scope_by_department_for_report(
        ScanDocument.objects.all(), user, "lote__department", department_id=department_id
    )
    lots = list(
        scoped_lotes.annotate(
            guias_count=Count("guias", distinct=True),
            documentos_count=Count("documentos_digitalizados", distinct=True),
        ).values("id", "nome_do_lote", "tipo_de_lote", "guias_count", "documentos_count")
    )
    guia_agg = scoped_guias.aggregate(
        total=Count("id"),
        com_arquivo=Count("id", filter=~Q(arquivo="")),
        sem_arquivo=Count("id", filter=Q(arquivo="")),
    )
    doc_agg = scoped_docs.aggregate(
        total=Count("id"),
        ocr_revisao=Count(
            "id",
            filter=Q(status_processamento=ScanDocument.ProcessingStatus.REVIEW),
        ),
        ocr_pendente=Count(
            "id",
            filter=Q(status_processamento=ScanDocument.ProcessingStatus.PENDING),
        ),
    )
    guias_em_lotes = int(guia_agg["total"] or 0)
    arquivos_digitalizados = int(doc_agg["total"] or 0)
    guias_lote_com_arquivo = int(guia_agg["com_arquivo"] or 0)
    cobertura_total = guias_em_lotes or 0
    cobertura_percent = (
        round(100.0 * guias_lote_com_arquivo / cobertura_total, 1)
        if cobertura_total
        else 0.0
    )

    lot_ids_pendencia = set()
    for lot in lots:
        if (int(lot.get("guias_count") or 0) > int(lot.get("documentos_count") or 0)):
            lot_ids_pendencia.add(lot["id"])
    for lote_id in (
        scoped_guias.exclude(status__name="Concluida")
        .values_list("lote_id", flat=True)
        .distinct()
    ):
        if lote_id:
            lot_ids_pendencia.add(lote_id)

    pendencias = {
        "ocr_revisao": int(doc_agg["ocr_revisao"] or 0),
        "ocr_pendente": int(doc_agg["ocr_pendente"] or 0),
        "guias_lote_sem_arquivo": int(guia_agg["sem_arquivo"] or 0),
        "lotes_com_pendencia": len(lot_ids_pendencia),
        "cobertura_pdf_percent": cobertura_percent,
        "cobertura_pdf_com_arquivo": guias_lote_com_arquivo,
        "cobertura_pdf_total": cobertura_total,
        "guias_definitivas_sem_arquivo": None,
    }

    guias_por_dia, docs_epoca_por_dia, docs_scan_por_dia, series_fn = (
        _serie_maps_for_window(scoped_guias, scoped_docs, inicio, fim, dias)
    )
    serie_field_map = {
        "guias_em_lotes": guias_por_dia,
        "arquivos_digitalizados": docs_epoca_por_dia,
        "arquivos_digitalizados_scan": docs_scan_por_dia,
    }

    comparativo = {
        "guias_em_lotes": _comparativo_par(
            scoped_guias, inicio, fim, by_data_guia=True
        ),
        "arquivos_digitalizados": _comparativo_par(
            scoped_docs, inicio, fim, scans=True
        ),
        "arquivos_digitalizados_scan": _comparativo_par(scoped_docs, inicio, fim),
    }
    guias_por_status, documentos_por_status = _status_breakdowns_periodo(
        scoped_guias, scoped_docs, inicio, fim
    )
    totais_periodo = {
        "guias_em_lotes": comparativo["guias_em_lotes"]["atual"],
        "arquivos_digitalizados": comparativo["arquivos_digitalizados"]["atual"],
        "arquivos_digitalizados_scan": comparativo[
            "arquivos_digitalizados_scan"
        ]["atual"],
        "guias_cadastradas": None,
    }

    oracle_ready = _oracle_integrado_cached()
    report = {
        "oracle_integrado": oracle_ready,
        "observacao": (
            "Relatorio combina registros locais do RedGED com consultas ao Oracle "
            "Globus quando a integracao esta ativa."
            if oracle_ready
            else (
                "Relatorio baseado apenas nos registros locais do RedGED; configure "
                "a integracao Oracle para incluir guias esperadas do Globus."
            )
        ),
        "filtro": _report_filtro_dict(
            inicio,
            fim,
            dias,
            department_id=department_id,
            department=department,
            user=user,
        ),
        "totais": {
            "lotes": scoped_lotes.count(),
            "guias_em_lotes": guias_em_lotes,
            "guias_registradas": guias_em_lotes,
            "arquivos_digitalizados": arquivos_digitalizados,
            "documentos": arquivos_digitalizados,
            "periodo": totais_periodo,
        },
        "serie_diaria": series_fn(inicio, fim, serie_field_map),
        "pendencias": pendencias,
        "comparativo": comparativo,
        "documentos_por_status": documentos_por_status,
        "guias_por_status": guias_por_status,
        "lotes": lots,
    }
    if is_app_admin(user) and _report_allows_cadastro_enrichment(
        department_id, department
    ):
        User = get_user_model()
        hoje = timezone.localdate()
        guia_qs = Guia.objects.all()
        guias_com_arquivo_q = ~Q(arquivo="")
        if dias > REPORT_WEEKLY_SERIE_DIAS:
            guias_cadastro_por_dia = _weekly_map_from_queryset(
                guia_qs, inicio, fim, ref_builder=_annotate_ref_data_guia
            )
            cadastro_series_fn = _iter_bucket_series
        else:
            guias_cadastro_por_dia = _daily_count_map_data_guia(guia_qs, inicio, fim)
            cadastro_series_fn = _iter_daily_series
        guias_arquivo_novas_por_dia = {
            str(row["dia"]): int(row["total"] or 0)
            for row in _period_filter_data_guia(guia_qs, inicio, fim)
            .annotate(
                dia=Coalesce(
                    "data_guia", TruncDate("created_at"), output_field=DateField()
                )
            )
            .values("dia")
            .annotate(total=Count("id", filter=guias_com_arquivo_q))
            if row["dia"]
        }
        cadastro_series = cadastro_series_fn(
            inicio,
            fim,
            {
                "guias_cadastradas": guias_cadastro_por_dia,
                "guias_com_arquivo_novas": guias_arquivo_novas_por_dia,
            },
        )
        for index, day_point in enumerate(report["serie_diaria"]):
            extra = cadastro_series[index]
            day_point["guias_cadastradas"] = extra["guias_cadastradas"]
            day_point["guias_com_arquivo_novas"] = extra["guias_com_arquivo_novas"]

        guia_stats = guia_qs.aggregate(
            total=Count("id"),
            com_arquivo=Count("id", filter=guias_com_arquivo_q),
            sem_arquivo=Count("id", filter=Q(arquivo="")),
            data_hoje=Count("id", filter=Q(data_guia=hoje)),
            cadastradas_hoje=Count("id", filter=Q(created_at__date=hoje)),
            media_7=Count(
                "id",
                filter=Q(
                    created_at__date__gte=hoje - timedelta(days=6),
                    created_at__date__lte=hoje,
                ),
            ),
        )
        pendencias["guias_definitivas_sem_arquivo"] = int(guia_stats["sem_arquivo"] or 0)
        comparativo["guias_cadastradas"] = _comparativo_par(
            guia_qs, inicio, fim, by_data_guia=True
        )
        report["totais"]["periodo"]["guias_cadastradas"] = comparativo[
            "guias_cadastradas"
        ]["atual"]

        report["resumo_admin"] = {
            "usuarios_ativos": User.objects.filter(is_active=True).count(),
            "caixas": Caixa.objects.count(),
            "guias_definitivas": int(guia_stats["total"] or 0),
            "guias_com_arquivo": int(guia_stats["com_arquivo"] or 0),
            "guias_data_hoje": int(guia_stats["data_hoje"] or 0),
            "guias_cadastradas_hoje": int(guia_stats["cadastradas_hoje"] or 0),
            "caixas_criadas_hoje": Caixa.objects.filter(created_at__date=hoje).count(),
            "media_cadastro_7_dias": round(
                int(guia_stats["media_7"] or 0) / 7.0, 1
            ),
            "serie_ultimos_14_dias": cadastro_series,
            "top_operadores": None,
            "usuarios_resumo": None,
        }
    else:
        report["resumo_admin"] = None
    _report_cache_set(cache_key, report)
    return Response(report)


@api_view(["GET"])
@permission_classes([GEDGroupPermission])
def guides_csv_report(request):
    department_id = None
    if user_can_module(request.user, "relatorios", "read"):
        department_id = resolve_report_department_id(
            request.user, request.query_params.get("department_id")
        )
    else:
        ensure_can_guia(request.user, "ler")
        raw_dept = request.query_params.get("department_id")
        if raw_dept:
            department_id = resolve_report_department_id(request.user, raw_dept)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="redged-guias-locais.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(
        [
            "guia",
            "lote",
            "status",
            "data_guia",
            "empresa",
            "linha",
            "carro",
            "placa",
            "matricula_motorista",
            "nome_motorista",
            "arquivo",
        ]
    )

    def safe_cell(value):
        value = str(value or "")
        if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'%s" % value
        return value

    guides = scope_by_department_for_report(
        LoteDeGuia.objects.select_related("lote", "status"),
        request.user,
        "lote__department",
        department_id=department_id,
    )
    for guide in guides.iterator():
        writer.writerow(
            [safe_cell(value) for value in [
                guide.guia,
                guide.lote.nome_do_lote if guide.lote else "",
                guide.status.name if guide.status else "",
                guide.data_guia or "",
                guide.empresa,
                guide.linha,
                guide.carro,
                guide.placa,
                guide.matricula_motorista,
                guide.nome_motorista,
                guide.arquivo,
            ]]
        )
    return response


class StatusViewSet(OwnedModelViewSet):
    queryset = Status.objects.all()
    serializer_class = StatusSerializer
    search_fields = ("name",)
    permission_classes = [GEDAdminPermission]
    activity_entity = "status"

    def get_queryset(self):
        queryset = super().get_queryset()
        # Subquery correlacionada evita JOIN grande (Count em prod MariaDB).
        usage = (
            LoteDeGuia.objects.filter(status_id=OuterRef("pk"))
            .values("status_id")
            .annotate(c=Count("pk"))
            .values("c")[:1]
        )
        return queryset.annotate(
            guias_em_uso=Coalesce(
                Subquery(usage, output_field=IntegerField()),
                Value(0),
                output_field=IntegerField(),
            ),
        ).order_by("name")

    def perform_update(self, serializer):
        instance = serializer.instance
        new_name = serializer.validated_data.get("name", instance.name)
        from .guide_registration import is_system_status

        if is_system_status(instance.name) and new_name != instance.name:
            raise ValidationError(
                {"name": "O nome de um status do sistema nao pode ser alterado."}
            )
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        from .guide_registration import is_system_status

        if is_system_status(instance.name):
            raise ValidationError(
                {"detail": "Status do sistema nao pode ser excluido."}
            )
        in_use = LoteDeGuia.objects.filter(status=instance).count()
        if in_use:
            raise ValidationError(
                {
                    "detail": (
                        "Status em uso por %s guia(s) de lote; "
                        "altere ou remova as guias antes." % in_use
                    )
                }
            )
        super().perform_destroy(instance)


class AdminOnlyModelViewSet(viewsets.ModelViewSet):
    permission_classes = [GEDAdminPermission]
    activity_entity = ""

    def get_queryset(self):
        queryset = super().get_queryset()
        term = self.request.query_params.get("q", "").strip()
        search_fields = getattr(self, "search_fields", ())
        if term and search_fields:
            search_query = Q()
            for field in search_fields:
                search_query |= Q(**{"%s__icontains" % field: term})
            queryset = queryset.filter(search_query)
        return queryset

    def _log_activity(self, action, instance, detail=""):
        entity = getattr(self, "activity_entity", "") or ""
        if not entity or instance is None:
            return
        log_activity(
            self.request.user,
            action,
            entity,
            entity_id=getattr(instance, "pk", ""),
            entity_label=label_for_instance(instance),
            detail=detail,
        )

    def perform_create(self, serializer):
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, instance)

    def perform_destroy(self, instance):
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


class ManagedUserViewSet(AdminOnlyModelViewSet):
    queryset = get_user_model().objects.prefetch_related(
        "groups", "department_memberships__department"
    ).all()
    serializer_class = ManagedUserSerializer
    search_fields = ("username", "first_name", "last_name", "email")
    activity_entity = "usuario"

    def perform_update(self, serializer):
        instance = serializer.save()
        parts = []
        if getattr(instance, "_audit_password_changed", False):
            parts.append("senha alterada")
        if getattr(instance, "_audit_groups_changed", False):
            parts.append("grupos atualizados")
        self._log_activity(
            ActivityLog.Action.UPDATE,
            instance,
            detail=" | ".join(parts),
        )


class GroupViewSet(AdminOnlyModelViewSet):
    queryset = Group.objects.prefetch_related("user_set", "module_permissions").all()
    serializer_class = GroupSerializer
    search_fields = ("name",)
    activity_entity = "grupo"

    def perform_update(self, serializer):
        instance = serializer.save()
        detail = ""
        if "module_permissions" in getattr(self.request, "data", {}):
            detail = "matriz de modulos atualizada"
        self._log_activity(ActivityLog.Action.UPDATE, instance, detail=detail)

    def perform_destroy(self, instance):
        if instance.name == "Administradores":
            raise ValidationError(
                {"detail": "O grupo Administradores nao pode ser excluido."}
            )
        if instance.user_set.exists():
            raise ValidationError(
                {"detail": "Remova os usuarios deste grupo antes de exclui-lo."}
            )
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()


class DepartmentViewSet(viewsets.ModelViewSet):
    """Departamentos: todos os autenticados leem os seus; so o admin altera."""

    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsAuthenticated()]
        return [GEDAdminPermission()]

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not is_app_admin(user):
            items = departments_payload(user)["departments"]
            queryset = queryset.filter(pk__in=[item["id"] for item in items])
        term = self.request.query_params.get("q", "").strip()
        if term:
            queryset = queryset.filter(nome__icontains=term)
        return queryset

    def perform_create(self, serializer):
        department = serializer.save()
        log_access(
            self.request.user,
            "departamento.criado",
            "%s (pode_guia=%s)" % (department.nome, department.pode_guia),
        )

    def perform_update(self, serializer):
        department = serializer.save()
        log_access(
            self.request.user,
            "departamento.atualizado",
            "%s (pode_guia=%s, ativo=%s)"
            % (department.nome, department.pode_guia, department.ativo),
        )

    def destroy(self, request, *args, **kwargs):
        """Apaga de verdade so se estiver vazio; senao arquiva (preserva o historico)."""
        department = self.get_object()
        if department.lotes.exists() or department.memberships.exists():
            department.ativo = False
            department.save(update_fields=["ativo", "updated_at"])
            log_access(request.user, "departamento.arquivado", department.nome)
            return Response(
                {
                    "arquivado": True,
                    "detail": (
                        "Departamento arquivado: possui lotes ou usuarios vinculados."
                    ),
                    "departamento": self.get_serializer(department).data,
                }
            )
        nome = department.nome
        department.delete()
        log_access(request.user, "departamento.apagado", nome)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["get", "put"],
        url_path="module-permissions",
        permission_classes=[GEDAdminPermission],
    )
    def module_permissions(self, request, pk=None):
        """Matriz grupo × módulo neste departamento (Administradores)."""
        department = self.get_object()
        group_id = str(request.query_params.get("group") or request.data.get("group") or "").strip()
        if not group_id.isdigit():
            raise ValidationError({"group": "Informe o id do grupo."})
        group = get_object_or_404(Group, pk=int(group_id))
        if request.method == "GET":
            stored = matrix_for_department_group(department.id, group.id)
            inherits = stored is None
            matrix = matrix_for_group(group) if inherits else stored
            labels = {
                key: label
                for key, label in MODULE_LABELS.items()
                if key not in UI_HIDDEN_MODULES
            }
            return Response(
                {
                    "department": department.id,
                    "group": group.id,
                    "group_name": group.name,
                    "inherits_global": inherits,
                    "modules": [
                        {"module": module, "label": labels.get(module, module), **matrix[module]}
                        for module in MODULES
                        if module not in UI_HIDDEN_MODULES
                    ],
                }
            )
        # PUT
        modules = request.data.get("modules")
        if modules is None:
            raise ValidationError({"modules": "Informe a lista de modulos."})
        matrix = set_department_group_matrix(department.id, group, modules)
        log_access(
            request.user,
            "departamento.matriz_modulos",
            "%s / %s" % (department.nome, group.name),
        )
        labels = {
            key: label for key, label in MODULE_LABELS.items() if key not in UI_HIDDEN_MODULES
        }
        return Response(
            {
                "department": department.id,
                "group": group.id,
                "group_name": group.name,
                "inherits_global": False,
                "modules": [
                    {"module": module, "label": labels.get(module, module), **matrix[module]}
                    for module in MODULES
                    if module not in UI_HIDDEN_MODULES
                ],
            }
        )

    @action(
        detail=True,
        methods=["delete"],
        url_path="module-permissions/reset",
        permission_classes=[GEDAdminPermission],
    )
    def module_permissions_reset(self, request, pk=None):
        """Remove overrides: grupo herda matriz global neste departamento."""
        department = self.get_object()
        group_id = str(request.query_params.get("group") or "").strip()
        if not group_id.isdigit():
            raise ValidationError({"group": "Informe o id do grupo."})
        group = get_object_or_404(Group, pk=int(group_id))
        clear_department_group_matrix(department.id, group)
        log_access(
            request.user,
            "departamento.matriz_modulos_reset",
            "%s / %s (herda global)" % (department.nome, group.name),
        )
        return Response({"inherits_global": True, "detail": "Matriz do setor removida; herda o grupo global."})


class DepartmentMembershipViewSet(viewsets.ModelViewSet):
    """Vinculo usuario x departamento x papel (somente administrador)."""

    queryset = DepartmentMembership.objects.select_related("user", "department")
    serializer_class = DepartmentMembershipSerializer
    permission_classes = [GEDAdminPermission]

    def get_queryset(self):
        queryset = super().get_queryset()
        for parameter, field in (("department", "department_id"), ("user", "user_id")):
            value = self.request.query_params.get(parameter, "").strip()
            if value:
                if not value.isdigit():
                    raise ValidationError({parameter: "Informe um identificador numerico."})
                queryset = queryset.filter(**{field: int(value)})
        return queryset

    @staticmethod
    def _describe(membership):
        return "%s -> %s (%s)" % (
            membership.user.username,
            membership.department.nome,
            membership.papel,
        )

    def perform_create(self, serializer):
        membership = serializer.save()
        log_access(self.request.user, "vinculo.criado", self._describe(membership))

    def perform_update(self, serializer):
        membership = serializer.save()
        log_access(self.request.user, "vinculo.atualizado", self._describe(membership))

    def perform_destroy(self, instance):
        description = self._describe(instance)
        instance.delete()
        log_access(self.request.user, "vinculo.removido", description)


class DocumentTypeViewSet(OwnedModelViewSet):
    queryset = DocumentType.objects.select_related("department").all()
    serializer_class = DocumentTypeSerializer
    search_fields = ("codigo", "nome")
    activity_entity = "tipo_documento"
    module_code = "acervo"

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return DocumentType.objects.none()
        queryset = scope_by_department(
            super().get_queryset(),
            self.request.user,
            "department",
            apply_guia_filter=False,
        )
        dept = self.request.query_params.get("department", "").strip()
        if dept.isdigit():
            queryset = queryset.filter(department_id=int(dept))
        if self.request.query_params.get("ativo", "").strip() in ("1", "true", "yes"):
            queryset = queryset.filter(ativo=True)
        categoria = self.request.query_params.get("categoria", "").strip().lower()
        if categoria:
            queryset = queryset.filter(categoria=categoria)
        obrigatorio = self.request.query_params.get("obrigatorio", "").strip().lower()
        if obrigatorio in ("1", "true", "yes", "sim"):
            queryset = queryset.filter(obrigatorio=True)
        elif obrigatorio in ("0", "false", "no", "nao", "não"):
            queryset = queryset.filter(obrigatorio=False)
        confidencial = self.request.query_params.get("confidencial", "").strip().lower()
        if confidencial in ("1", "true", "yes", "sim"):
            queryset = queryset.filter(confidencial=True)
        elif confidencial in ("0", "false", "no", "nao", "não"):
            queryset = queryset.filter(confidencial=False)
        validade = self.request.query_params.get("validade_padrao", "").strip().lower()
        if validade == "sim":
            queryset = queryset.exclude(validade_padrao__in=("na", ""))
        elif validade == "nao":
            queryset = queryset.filter(validade_padrao__in=("na", ""))
        elif validade:
            queryset = queryset.filter(validade_padrao=validade)
        q = self.request.query_params.get("q", "").strip()
        if q:
            queryset = queryset.filter(
                Q(nome__icontains=q)
                | Q(codigo__icontains=q)
                | Q(palavras_chave__icontains=q)
                | Q(categoria__icontains=q)
            )
        return queryset

    @action(detail=False, methods=["post"], url_path="importar-modelos")
    def importar_modelos(self, request):
        """Importa/atualiza tipos padrao do catalogo DP no departamento."""
        ensure_module(request.user, self.module_code, "write")
        dept = request.data.get("department")
        if not str(dept or "").isdigit():
            raise ValidationError({"department": "Informe o departamento."})
        department_id = int(dept)
        ensure_can(request.user, "criar", department_id)
        from core.integrations.document_types_catalog import (
            CATALOG_TYPE_META,
            NON_LEARNABLE_TYPES,
            ensure_document_type,
        )

        # Metadados de biblioteca para tipos conhecidos.
        library = {
            "ctps": ("admissao", "indeterminado", True, False),
            "rg": ("admissao", "indeterminado", True, False),
            "cpf": ("admissao", "indeterminado", True, False),
            "cnh": ("admissao", "variavel", True, False),
            "certidao_nascimento": ("admissao", "indeterminado", True, False),
            "comprovante_residencia": ("admissao", "90_dias", True, False),
            "atestado_medico": ("sst", "variavel", False, True),
            "receita_medica": ("sst", "variavel", False, True),
            "laudo_exame": ("sst", "variavel", False, True),
            "cartao_sus": ("beneficios", "indeterminado", False, False),
            "contrato": ("juridico", "variavel", False, True),
            "procuracao": ("juridico", "variavel", False, True),
            "passaporte": ("admissao", "variavel", False, False),
            "titulo_eleitor": ("admissao", "indeterminado", False, False),
            "contracheque": ("beneficios", "na", False, True),
        }
        created = 0
        updated = 0
        for codigo in CATALOG_TYPE_META:
            if codigo in NON_LEARNABLE_TYPES:
                continue
            doc_type, was_new = ensure_document_type(department_id, codigo)
            if doc_type is None:
                continue
            if was_new:
                created += 1
            meta = library.get(codigo)
            if not meta:
                continue
            categoria, validade, obrigatorio, confidencial = meta
            fields = []
            if doc_type.categoria != categoria:
                doc_type.categoria = categoria
                fields.append("categoria")
            if doc_type.validade_padrao != validade:
                doc_type.validade_padrao = validade
                fields.append("validade_padrao")
            if doc_type.obrigatorio != obrigatorio:
                doc_type.obrigatorio = obrigatorio
                fields.append("obrigatorio")
            if doc_type.confidencial != confidencial:
                doc_type.confidencial = confidencial
                fields.append("confidencial")
            if fields:
                fields.append("updated_at")
                doc_type.save(update_fields=fields)
                if not was_new:
                    updated += 1
        total = DocumentType.objects.filter(department_id=department_id, ativo=True).count()
        return Response(
            {
                "ok": True,
                "created": created,
                "updated": updated,
                "total_ativos": total,
            }
        )

    def perform_create(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        department = serializer.validated_data["department"]
        ensure_can(self.request.user, "criar", department.id)
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can(self.request.user, "editar", serializer.instance.department_id)
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, instance)

    @staticmethod
    def _document_type_in_use(instance) -> bool:
        from core.models import ScanDocument

        return (
            instance.documents.exists()
            or ScanDocument.objects.filter(document_type_id=instance.id).exists()
        )

    def perform_destroy(self, instance):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can(self.request.user, "apagar", instance.department_id)
        # Se o tipo ja foi usado, apenas desativa (preserva historico).
        if self._document_type_in_use(instance):
            instance.ativo = False
            instance.save(update_fields=["ativo", "updated_at"])
            self._log_activity(ActivityLog.Action.UPDATE, instance)
            return
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()

    @action(detail=False, methods=["post"], url_path="excluir-em-massa")
    def excluir_em_massa(self, request):
        """Desativa/exclui varios tipos de uma vez (ids no body)."""
        ensure_module(request.user, self.module_code, "write")
        raw_ids = request.data.get("ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValidationError({"ids": "Informe a lista de ids."})
        ids = [int(value) for value in raw_ids if str(value).isdigit()]
        if not ids:
            raise ValidationError({"ids": "Nenhum id valido."})
        queryset = self.get_queryset().filter(id__in=ids)
        deleted = 0
        deactivated = 0
        for instance in queryset:
            ensure_can(request.user, "apagar", instance.department_id)
            if self._document_type_in_use(instance):
                if instance.ativo:
                    instance.ativo = False
                    instance.save(update_fields=["ativo", "updated_at"])
                    deactivated += 1
                    self._log_activity(ActivityLog.Action.UPDATE, instance)
            else:
                self._log_activity(ActivityLog.Action.DELETE, instance)
                instance.delete()
                deleted += 1
        return Response(
            {
                "ok": True,
                "deleted": deleted,
                "deactivated": deactivated,
                "requested": len(ids),
            }
        )


class SubjectFolderViewSet(OwnedModelViewSet):
    queryset = SubjectFolder.objects.select_related("department", "created_by").annotate(
        documents_count=Count("documents", distinct=True)
    ).prefetch_related("documents")
    serializer_class = SubjectFolderSerializer
    # Busca custom em get_queryset (inclui CPF so com digitos).
    search_fields = ()
    activity_entity = "pasta"
    module_code = "acervo"

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return SubjectFolder.objects.none()
        queryset = scope_by_department(
            super().get_queryset(),
            self.request.user,
            "department",
            apply_guia_filter=False,
        )
        dept = self.request.query_params.get("department", "").strip()
        if dept.isdigit():
            queryset = queryset.filter(department_id=int(dept))
        if self.request.query_params.get("ativo", "").strip() in ("1", "true", "yes"):
            queryset = queryset.filter(ativo=True)
        empresa = self.request.query_params.get("empresa", "").strip()
        if empresa:
            queryset = queryset.filter(empresa__iexact=empresa)
        situacao = self.request.query_params.get("situacao", "").strip().lower()
        if situacao in ("ativo", "desligado"):
            queryset = queryset.filter(situacao=situacao)
        ctps_numero = self.request.query_params.get("ctps_numero", "").strip()
        if self.request.query_params.get("com_ctps", "").strip() == "1":
            queryset = queryset.exclude(dados_ctps={})
        if ctps_numero:
            if not re.fullmatch(r"[0-9]{5}", ctps_numero):
                raise ValidationError({"ctps_numero": "Informe os 5 digitos da CTPS."})
            queryset = queryset.annotate(
                _ctps_numero=Cast(KeyTextTransform("numero", "dados_ctps"), output_field=CharField())
            ).filter(_ctps_numero=ctps_numero)
        nome = self.request.query_params.get("nome", "").strip()
        if nome:
            if len(nome) < 3 or len(nome) > 100:
                raise ValidationError({"nome": "Informe de 3 a 100 caracteres do nome."})
            for token in nome.split():
                queryset = queryset.filter(nome__icontains=token)
        q = self.request.query_params.get("q", "").strip()
        if q:
            from django.db.models import F, Value
            from django.db.models.functions import Replace

            digits = "".join(ch for ch in q if ch.isdigit())
            search_q = (
                Q(nome__icontains=q)
                | Q(codigo_externo__icontains=q)
                | Q(cpf__icontains=q)
                | Q(cargo__icontains=q)
                | Q(empresa__icontains=q)
            )
            # CPF formatado: compara tambem so os digitos.
            if digits:
                queryset = queryset.annotate(
                    _cpf_digits=Replace(
                        Replace(Replace(F("cpf"), Value("."), Value("")), Value("-"), Value("")),
                        Value(" "),
                        Value(""),
                    )
                )
                search_q |= Q(_cpf_digits__icontains=digits)
                search_q |= Q(codigo_externo__icontains=digits)
            queryset = queryset.filter(search_q)
        return queryset

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        status = request.query_params.get("status", "").strip().lower()
        page = self.paginate_queryset(queryset)
        rows = page if page is not None else list(queryset)
        serializer = self.get_serializer(rows, many=True)
        data = list(serializer.data)
        if status in ("ativo", "pendencia", "desligado"):
            data = [row for row in data if row.get("status_prontuario") == status]
        # Contadores para os chips da UI.
        all_rows = self.get_serializer(list(self.filter_queryset(self.get_queryset())), many=True).data
        counts = {"todos": len(all_rows), "ativo": 0, "pendencia": 0, "desligado": 0}
        for row in all_rows:
            key = row.get("status_prontuario") or "ativo"
            if key in counts:
                counts[key] += 1
        if page is not None:
            response = self.get_paginated_response(data)
            response.data["counts"] = counts
            # Quando filtramos pos-paginacao, reescreve results.
            if isinstance(response.data, dict):
                response.data["results"] = data
            return response
        return Response({"results": data, "counts": counts})

    def perform_create(self, serializer):
        department = serializer.validated_data["department"]
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=department.id,
        )
        ensure_can(self.request.user, "criar", department.id)
        instance = serializer.save(created_by=self.request.user)
        self._log_activity(ActivityLog.Action.CREATE, instance)

    def perform_update(self, serializer):
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=serializer.instance.department_id,
        )
        ensure_can(self.request.user, "editar", serializer.instance.department_id)
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, instance)

    def perform_destroy(self, instance):
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=instance.department_id,
        )
        ensure_can(self.request.user, "apagar", instance.department_id)
        if instance.documents.exists():
            raise ValidationError(
                {"detail": "Pasta possui documentos. Arquive-a (ativo=false) em vez de excluir."}
            )
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()

    @action(detail=True, methods=["post"], url_path="anexar")
    def anexar(self, request, pk=None):
        """Anexa PDF/imagem ao prontuario.

        Sem document_type: OCR + classificador (regras/LLM) sugere e aplica o tipo.
        Com document_type: usa o tipo informado (checklist / forcar tipo).
        """
        folder = self.get_object()
        ensure_module(
            request.user,
            self.module_code,
            "write",
            department_id=folder.department_id,
        )
        ensure_can(request.user, "criar", folder.department_id)

        uploaded = request.FILES.get("arquivo")
        name = _validate_upload(uploaded)

        type_raw = str(request.data.get("document_type") or "").strip()
        document_type = None
        if type_raw:
            if not type_raw.isdigit():
                raise ValidationError({"document_type": "Informe um tipo valido."})
            document_type = get_object_or_404(
                DocumentType.objects.filter(department_id=folder.department_id),
                pk=int(type_raw),
            )

        auto_flag = str(request.data.get("auto_classify") or "").strip().lower()
        if auto_flag in ("0", "false", "no", "off"):
            auto_classify = False
        elif auto_flag in ("1", "true", "yes", "on"):
            auto_classify = True
        else:
            auto_classify = document_type is None

        force_llm_raw = str(request.data.get("force_llm") or "1").strip().lower()
        force_llm = force_llm_raw not in ("0", "false", "no", "off")

        data_emissao = None
        raw_emissao = str(request.data.get("data_emissao") or "").strip()
        if raw_emissao:
            data_emissao = parse_date(raw_emissao)
            if data_emissao is None:
                raise ValidationError({"data_emissao": "Data invalida (use AAAA-MM-DD)."})

        data_validade = None
        raw_validade = str(request.data.get("data_validade") or "").strip()
        if raw_validade:
            data_validade = parse_date(raw_validade)
            if data_validade is None:
                raise ValidationError({"data_validade": "Data invalida (use AAAA-MM-DD)."})

        titulo = str(request.data.get("titulo") or "").strip()
        suffix = Path(name).suffix.lower() or ".pdf"
        tmp_path = None
        classification_meta = {}
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                for chunk in uploaded.chunks():
                    tmp.write(chunk)
                tmp_path = Path(tmp.name)
            archived, classification_meta = attach_document_to_folder(
                folder=folder,
                local_path=tmp_path,
                document_type=document_type,
                user=request.user,
                titulo=titulo,
                data_emissao=data_emissao,
                data_validade=data_validade,
                auto_classify=auto_classify,
                force_llm=force_llm,
                filename=name,
                require_pending=str(request.data.get("require_pending") or "").strip().lower()
                in ("1", "true", "yes", "on"),
            )
        except WasabiConfigurationError as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except WasabiUploadError as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as error:
            raise ValidationError({"detail": str(error)}) from error
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        self._log_activity(ActivityLog.Action.CREATE, archived)
        payload = DepartmentDocumentSerializer(archived, context={"request": request}).data
        payload["classificacao"] = classification_meta
        return Response(payload, status=status.HTTP_201_CREATED)


class DepartmentDocumentViewSet(OwnedModelViewSet):
    queryset = DepartmentDocument.objects.select_related(
        "department", "folder", "document_type", "created_by", "dados_confirmados_por"
    ).all()
    serializer_class = DepartmentDocumentSerializer
    search_fields = ("titulo", "folder__nome", "document_type__nome")
    activity_entity = "documento_departamento"
    module_code = "acervo"
    # post: apenas actions (ex.: excluir-em-massa); create continua desabilitado via perform_create
    http_method_names = ["get", "head", "options", "post", "patch", "delete"]

    def create(self, request, *args, **kwargs):
        return Response(
            {"detail": "Use POST /api/pastas/{id}/anexar/ para incluir documentos."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get_queryset(self):
        if not user_can_module(self.request.user, self.module_code, "read"):
            return DepartmentDocument.objects.none()
        queryset = scope_by_department(
            super().get_queryset(),
            self.request.user,
            "department",
            apply_guia_filter=False,
        )
        dept = self.request.query_params.get("department", "").strip()
        if dept.isdigit():
            queryset = queryset.filter(department_id=int(dept))
        folder = self.request.query_params.get("folder", "").strip()
        if folder.isdigit():
            queryset = queryset.filter(folder_id=int(folder))
        return queryset

    def get_object(self):
        document = super().get_object()
        ensure_can(self.request.user, "ler", document.department_id)
        return document

    def perform_update(self, serializer):
        ensure_module(
            self.request.user,
            self.module_code,
            "write",
            department_id=serializer.instance.department_id,
        )
        ensure_can(self.request.user, "editar", serializer.instance.department_id)
        # So datas de validade/emissao (e tipo, se enviado) — nao troca arquivo.
        instance = serializer.save()
        self._log_activity(ActivityLog.Action.UPDATE, instance)

    def perform_destroy(self, instance):
        ensure_module(self.request.user, self.module_code, "write")
        ensure_can(self.request.user, "apagar", instance.department_id)
        self._log_activity(ActivityLog.Action.DELETE, instance)
        instance.delete()

    @action(detail=False, methods=["post"], url_path="excluir-em-massa")
    def excluir_em_massa(self, request):
        """Apaga varios documentos do arquivo (ids no body)."""
        ensure_module(request.user, self.module_code, "write")
        raw_ids = request.data.get("ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValidationError({"ids": "Informe a lista de ids."})
        ids = [int(value) for value in raw_ids if str(value).isdigit()]
        if not ids:
            raise ValidationError({"ids": "Nenhum id valido."})
        queryset = self.get_queryset().filter(id__in=ids)
        deleted = 0
        for instance in queryset:
            ensure_can(request.user, "apagar", instance.department_id)
            self._log_activity(ActivityLog.Action.DELETE, instance)
            instance.delete()
            deleted += 1
        return Response({"ok": True, "deleted": deleted, "requested": len(ids)})

    @action(detail=False, methods=["post"], url_path="classificar-em-massa")
    def classificar_em_massa(self, request):
        """Grava tipos de varios documentos de uma vez (revisao em lote).

        Body: { "items": [ {"id": 1, "document_type": 12}, ... ] }
        document_type pode ser null para limpar.
        """
        ensure_module(request.user, self.module_code, "write")
        raw_items = request.data.get("items") or []
        if not isinstance(raw_items, list) or not raw_items:
            raise ValidationError({"items": "Informe a lista de itens."})
        verificar = str(request.data.get("verificar") or "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )

        updated = 0
        verified = 0
        errors = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                errors.append({"detail": "Item invalido."})
                continue
            doc_id = str(raw.get("id") or "").strip()
            if not doc_id.isdigit():
                errors.append({"id": raw.get("id"), "detail": "Id invalido."})
                continue
            try:
                document = self.get_queryset().select_related("document_type").get(pk=int(doc_id))
            except DepartmentDocument.DoesNotExist:
                errors.append({"id": int(doc_id), "detail": "Documento nao encontrado."})
                continue
            ensure_can(request.user, "editar", document.department_id)

            type_raw = raw.get("document_type", "__missing__")
            if type_raw == "__missing__":
                errors.append({"id": document.id, "detail": "Informe document_type."})
                continue
            if type_raw in (None, "", "null"):
                next_type = None
            else:
                type_id = str(type_raw).strip()
                if not type_id.isdigit():
                    errors.append({"id": document.id, "detail": "Tipo invalido."})
                    continue
                next_type = DocumentType.objects.filter(
                    pk=int(type_id),
                    department_id=document.department_id,
                    ativo=True,
                ).first()
                if next_type is None:
                    errors.append({"id": document.id, "detail": "Tipo nao encontrado no departamento."})
                    continue

            current_id = document.document_type_id
            next_id = next_type.id if next_type else None
            if current_id != next_id:
                document.document_type = next_type
                update_fields = ["document_type", "updated_at"]
                if next_type is not None and (
                    not (document.titulo or "").strip()
                    or (document.titulo or "").lower().startswith("whatsapp")
                    or (document.titulo or "").strip().lower() == "documento"
                ):
                    document.titulo = next_type.nome[:255]
                    update_fields.append("titulo")
                document.save(update_fields=update_fields)
                self._log_activity(ActivityLog.Action.UPDATE, document)
                updated += 1

            if verificar and is_pending_document(document):
                try:
                    verify_department_document(document, request.user)
                except (WasabiConfigurationError, WasabiUploadError) as error:
                    errors.append({"id": document.id, "detail": str(error)})
                    continue
                except ValueError as error:
                    errors.append({"id": document.id, "detail": str(error)})
                    continue
                self._log_activity(ActivityLog.Action.UPDATE, document)
                verified += 1

        return Response(
            {
                "ok": True,
                "updated": updated,
                "verificados": verified,
                "requested": len(raw_items),
                "errors": errors,
            }
        )

    @action(detail=True, methods=["post"], url_path="verificar")
    def verificar(self, request, pk=None):
        """Aceita o documento pendente: sobe ao Wasabi com o nome original."""
        document = self.get_object()
        ensure_module(
            request.user,
            self.module_code,
            "write",
            department_id=document.department_id,
        )
        ensure_can(request.user, "editar", document.department_id)
        if not is_pending_document(document):
            raise ValidationError({"detail": "Documento ja verificado."})
        try:
            verify_department_document(document, request.user)
        except (WasabiConfigurationError, WasabiUploadError) as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except ValueError as error:
            raise ValidationError({"detail": str(error)}) from error
        self._log_activity(ActivityLog.Action.UPDATE, document)
        return Response(DepartmentDocumentSerializer(document, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="reclassificar")
    def reclassificar(self, request, pk=None):
        """Re-analisa OCR/IA e atualiza tipo do documento no arquivo."""
        document = self.get_object()
        ensure_module(
            request.user,
            self.module_code,
            "write",
            department_id=document.department_id,
        )
        ensure_can(request.user, "editar", document.department_id)
        force_llm_raw = str(request.data.get("force_llm") or "1").strip().lower()
        force_llm = force_llm_raw not in ("0", "false", "no", "off")
        try:
            summary = reclassify_department_document(document, force_llm=force_llm)
        except ValueError as error:
            raise ValidationError({"detail": str(error)}) from error
        except WasabiObjectNotFound:
            return Response(
                {"detail": "Arquivo ausente no Wasabi."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except (WasabiConfigurationError, WasabiUploadError) as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        document.refresh_from_db()
        if summary.get("applied"):
            self._log_activity(ActivityLog.Action.UPDATE, document)
        payload = DepartmentDocumentSerializer(document, context={"request": request}).data
        payload["classificacao"] = summary.get("classificacao") or {}
        payload["reclassificacao"] = {
            "applied": bool(summary.get("applied")),
            "document_type_codigo": summary.get("document_type_codigo") or "",
        }
        return Response(payload)

    @action(detail=False, methods=["get"], url_path="buscar")
    def buscar(self, request):
        """Busca avancada de documentos por funcionario (nome, CPF, matricula) e campos do tipo.

        Os campos do documento (ex.: numero e serie da CTPS) vem de dados_confirmados:
        so dado confirmado por uma pessoa entra na busca.
        """
        ensure_module(request.user, self.module_code, "read")
        params = request.query_params

        def text_param(name, max_len=100):
            value = str(params.get(name, "")).strip()
            if len(value) > max_len:
                raise ValidationError({name: "Filtro muito longo."})
            return value

        tipo_raw = text_param("tipo", 12)
        # "busca" (e nao "q"): o get_queryset ja trata "q" como filtro generico da listagem.
        free_text = text_param("busca")
        nome = text_param("nome")
        cpf_raw = text_param("cpf", 20)
        cpf_digits = re.sub(r"\D", "", cpf_raw)
        matricula = text_param("matricula", 64)
        empresa = text_param("empresa")
        situacao = text_param("situacao", 16)

        if nome and len(nome) < 3:
            raise ValidationError({"nome": "Informe ao menos 3 letras do nome."})
        if cpf_raw and len(cpf_digits) < 3:
            raise ValidationError({"cpf": "Informe ao menos 3 digitos do CPF."})
        if situacao and situacao not in SubjectFolder.Situacao.values:
            raise ValidationError({"situacao": "Situacao invalida."})

        raw_page = str(params.get("page", "1")).strip() or "1"
        raw_size = str(params.get("page_size", "25")).strip() or "25"
        if not (raw_page.isdigit() and raw_size.isdigit() and int(raw_page) >= 1):
            raise ValidationError({"detail": "Pagina invalida."})
        page_number = int(raw_page)
        page_size = max(1, min(int(raw_size), 200))

        queryset = self.get_queryset()

        schema = None
        document_type = None
        if tipo_raw:
            if not tipo_raw.isdigit():
                raise ValidationError({"tipo": "Tipo de documento invalido."})
            document_type = DocumentType.objects.filter(pk=int(tipo_raw)).first()
            if document_type is None:
                raise ValidationError({"tipo": "Tipo de documento invalido."})
            schema = schema_para_tipo(document_type)
            queryset = queryset.filter(document_type_id=document_type.id)

        # Filtros por campo do tipo (campo.<chave>; datas: campo.<chave>_de / _ate).
        campo_params = [name for name in params.keys() if name.startswith("campo.")]
        if campo_params and schema is None:
            raise ValidationError(
                {"detail": "Escolha um tipo de documento com ficha de dados para filtrar por campos."}
            )
        campo_filters = []
        numero_exato = text_param("campo.numero_exato", 5)
        if numero_exato:
            if not document_type or document_type.codigo != "ctps":
                raise ValidationError({"campo.numero_exato": "Escolha o tipo CTPS."})
            if not re.fullmatch(r"[0-9]{5}", numero_exato):
                raise ValidationError({"campo.numero_exato": "Informe os 5 digitos do numero da CTPS."})
            campo_filters.append(("numero", "exact", numero_exato))
            queryset = queryset.filter(dados_confirmados_em__isnull=False)
        if schema is not None:
            for campo in schema["campos"]:
                if not campo["pesquisavel"]:
                    continue
                chave = campo["chave"]
                if campo["tipo"] == "data":
                    for suffix, lookup in (("_de", "gte"), ("_ate", "lte")):
                        raw = text_param("campo.%s%s" % (chave, suffix), 20)
                        if not raw:
                            continue
                        normalized = normalizar_busca_campo(campo, raw)
                        if not normalized:
                            raise ValidationError(
                                {"campo.%s%s" % (chave, suffix): "Data invalida (use DD/MM/AAAA)."}
                            )
                        campo_filters.append((chave, lookup, normalized))
                else:
                    raw = text_param("campo.%s" % chave)
                    if not raw:
                        continue
                    normalized = normalizar_busca_campo(campo, raw)
                    if not normalized:
                        raise ValidationError({"campo.%s" % chave: "Valor invalido para %s." % campo["rotulo"]})
                    lookup = "iexact" if campo["tipo"] == "uf" else "icontains"
                    campo_filters.append((chave, lookup, normalized))

        if not (tipo_raw or free_text or nome or cpf_digits or matricula or empresa or campo_filters):
            raise ValidationError(
                {
                    "detail": (
                        "Escolha o tipo de documento ou informe a busca livre, o nome, "
                        "o CPF, a matricula ou a empresa."
                    )
                }
            )

        def matricula_variants(value):
            bare = value.lstrip("0") or value
            return {value, bare, "0" + bare}

        queryset = queryset.annotate(
            _cpf_digits=Replace(
                Replace("folder__cpf", Value("."), Value("")), Value("-"), Value("")
            )
        )
        if nome:
            for token in nome.split():
                queryset = queryset.filter(folder__nome__icontains=token)
        if cpf_digits:
            queryset = queryset.filter(_cpf_digits__icontains=cpf_digits)
        if matricula:
            condition = Q()
            for variant in matricula_variants(matricula):
                condition |= Q(folder__codigo_externo__istartswith=variant)
            queryset = queryset.filter(condition)
        if empresa:
            queryset = queryset.filter(folder__empresa__icontains=empresa)
        if situacao:
            queryset = queryset.filter(folder__situacao=situacao)

        for chave, lookup, value in campo_filters:
            alias = "_f_%s" % chave
            if alias not in queryset.query.annotations:
                queryset = queryset.annotate(**{alias: Cast(KeyTextTransform(chave, "dados_confirmados"), output_field=CharField())})
            queryset = queryset.filter(**{"%s__%s" % (alias, lookup): value})

        if free_text:
            condition = (
                Q(folder__nome__icontains=free_text)
                | Q(titulo__icontains=free_text)
                | Q(folder__empresa__icontains=free_text)
            )
            q_digits = re.sub(r"\D", "", free_text)
            if len(q_digits) >= 3:
                condition |= Q(_cpf_digits__icontains=q_digits)
            if " " not in free_text:
                for variant in matricula_variants(free_text):
                    condition |= Q(folder__codigo_externo__istartswith=variant)
            searchable = {
                campo["chave"]
                for item in DOCUMENT_SCHEMAS.values()
                for campo in item["campos"]
                if campo["pesquisavel"] and campo["tipo"] != "data"
            }
            for chave in sorted(searchable):
                alias = "_q_%s" % chave
                queryset = queryset.annotate(**{alias: Cast(KeyTextTransform(chave, "dados_confirmados"), output_field=CharField())})
                condition |= Q(**{"%s__icontains" % alias: free_text})
            queryset = queryset.filter(condition)
        total = queryset.count()
        pages = (total + page_size - 1) // page_size if total else 0
        offset = (page_number - 1) * page_size
        rows = queryset.order_by("folder__nome", "document_type__nome", "-created_at", "-id")[
            offset : offset + page_size
        ]

        results = []
        for doc in rows:
            folder = doc.folder
            confirmados = doc.dados_confirmados if isinstance(doc.dados_confirmados, dict) else {}
            confirmador = doc.dados_confirmados_por
            results.append(
                {
                    "id": doc.id,
                    "titulo": doc.titulo,
                    "arquivo": doc.arquivo,
                    "arquivo_url": "/api/documentos-departamento/%s/pdf/" % doc.pk,
                    "status": doc.status,
                    "department": doc.department_id,
                    "document_type": doc.document_type_id,
                    "document_type_nome": doc.document_type.nome if doc.document_type else "",
                    "document_type_codigo": doc.document_type.codigo if doc.document_type else "",
                    "folder_id": folder.id,
                    "funcionario_nome": folder.nome,
                    "matricula": folder.codigo_externo or "",
                    "cpf": folder.cpf or "",
                    "empresa": folder.empresa or "",
                    "situacao": folder.situacao,
                    "campos": confirmados,
                    "confirmado": bool(doc.dados_confirmados_em),
                    "confirmado_em": doc.dados_confirmados_em,
                    "confirmado_por": (
                        (confirmador.get_full_name() or confirmador.get_username()) if confirmador else ""
                    ),
                    "data_emissao": doc.data_emissao,
                    "created_at": doc.created_at,
                }
            )
        return Response(
            {
                "results": results,
                "total": total,
                "page": page_number,
                "page_size": page_size,
                "pages": pages,
                "tipo": (
                    {"id": document_type.id, "codigo": document_type.codigo, "nome": document_type.nome}
                    if document_type
                    else None
                ),
            }
        )

    @action(detail=False, methods=["get"], url_path="esquemas")
    def esquemas(self, request):
        """Campos por tipo de documento: a tela monta a ficha e a busca com isso."""
        ensure_module(request.user, self.module_code, "read")
        return Response({"esquemas": list(DOCUMENT_SCHEMAS.values())})

    @action(detail=True, methods=["post"], url_path="confirmar-dados")
    def confirmar_dados(self, request, pk=None):
        """Grava os dados digitados e confirmados pelo DP (so estes entram na busca).

        Body: { "campos": { "numero": "97760", "serie": "132", ... } }
        Tudo vazio limpa a confirmacao.
        """
        document = self.get_object()
        ensure_module(
            request.user,
            self.module_code,
            "write",
            department_id=document.department_id,
        )
        ensure_can(request.user, "editar", document.department_id)
        schema = schema_para_tipo(document.document_type)
        if schema is None:
            raise ValidationError({"detail": "Este tipo de documento nao tem ficha de dados."})
        campos = request.data.get("campos")
        if not isinstance(campos, dict):
            raise ValidationError({"campos": "Informe os campos."})
        limpos, erros = validar_valores(schema, campos)
        if erros:
            raise ValidationError({"campos": erros})
        if any(limpos.values()):
            document.dados_confirmados = limpos
            document.dados_confirmados_em = timezone.now()
            document.dados_confirmados_por = request.user
        else:
            document.dados_confirmados = {}
            document.dados_confirmados_em = None
            document.dados_confirmados_por = None
        document.save(
            update_fields=[
                "dados_confirmados",
                "dados_confirmados_em",
                "dados_confirmados_por",
                "updated_at",
            ]
        )
        self._log_activity(ActivityLog.Action.UPDATE, document, detail="dados do documento confirmados")
        return Response(DepartmentDocumentSerializer(document, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="ler-dados")
    def ler_dados(self, request, pk=None):
        """Relê a ficha de dados (CTPS): so conferencia, nao altera o prontuario."""
        document = self.get_object()
        ensure_module(
            request.user,
            self.module_code,
            "write",
            department_id=document.department_id,
        )
        ensure_can(request.user, "editar", document.department_id)
        try:
            ler_dados_documento(document)
        except ValueError as error:
            raise ValidationError({"detail": str(error)}) from error
        except WasabiObjectNotFound:
            return Response(
                {"detail": "Arquivo ausente no Wasabi."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except (WasabiConfigurationError, WasabiUploadError) as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        document.refresh_from_db()
        return Response(DepartmentDocumentSerializer(document, context={"request": request}).data)

    @action(detail=False, methods=["post"], url_path="reclassificar-em-massa")
    def reclassificar_em_massa(self, request):
        """Reclassifica varios documentos (ids no body)."""
        ensure_module(request.user, self.module_code, "write")
        raw_ids = request.data.get("ids") or []
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValidationError({"ids": "Informe a lista de ids."})
        ids = [int(value) for value in raw_ids if str(value).isdigit()]
        if not ids:
            raise ValidationError({"ids": "Nenhum id valido."})
        force_llm_raw = str(request.data.get("force_llm") or "1").strip().lower()
        force_llm = force_llm_raw not in ("0", "false", "no", "off")
        queryset = self.get_queryset().filter(id__in=ids)
        applied = 0
        errors = []
        for instance in queryset:
            ensure_can(request.user, "editar", instance.department_id)
            try:
                summary = reclassify_department_document(instance, force_llm=force_llm)
            except ValueError as error:
                errors.append({"id": instance.id, "detail": str(error)})
                continue
            except WasabiObjectNotFound:
                errors.append({"id": instance.id, "detail": "Arquivo ausente no Wasabi."})
                continue
            except (WasabiConfigurationError, WasabiUploadError) as error:
                errors.append({"id": instance.id, "detail": str(error)})
                continue
            if summary.get("applied"):
                applied += 1
                self._log_activity(ActivityLog.Action.UPDATE, instance)
        return Response(
            {
                "ok": True,
                "requested": len(ids),
                "processed": queryset.count(),
                "applied": applied,
                "errors": errors,
            }
        )

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        from .integrations import wasabi_storage

        document = self.get_object()
        if not document.arquivo:
            return Response(
                {"detail": "Documento sem arquivo."},
                status=status.HTTP_404_NOT_FOUND,
            )
        key = document.arquivo.strip()
        try:
            if is_pending_document(document):
                if not document.arquivo_local:
                    return Response(
                        {"detail": "Arquivo local do documento pendente nao encontrado."},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                with document.arquivo_local.open("rb") as handle:
                    data = handle.read()
            elif wasabi_storage.is_probable_wasabi_key(key):
                data = wasabi_storage.download_object(key)
            else:
                return Response(
                    {"detail": "Arquivo nao encontrado no Wasabi."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        except wasabi_storage.WasabiObjectNotFound:
            return Response(
                {"detail": "Objeto ausente no Wasabi."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except (
            wasabi_storage.WasabiConfigurationError,
            wasabi_storage.WasabiUploadError,
            wasabi_storage.WasabiKeyError,
        ) as error:
            return Response({"detail": str(error)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        # Visualizacao inline (PDF/imagem) a partir da chave Wasabi dept/matricula/arquivo.
        key_name = Path(key).name or "documento.pdf"
        suffix = Path(key_name).suffix.lower() or ".pdf"
        content_type, _ = mimetypes.guess_type(key_name)
        if not content_type:
            content_type = "application/pdf" if suffix == ".pdf" else "application/octet-stream"
        download_name = _safe_filename(document.titulo or Path(key_name).stem or "documento")
        if not download_name.lower().endswith(suffix):
            download_name = download_name + suffix
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.write(data)
        tmp.flush()
        tmp.seek(0)
        response = FileResponse(
            open(tmp.name, "rb"),
            as_attachment=False,
            filename=download_name,
            content_type=content_type,
        )
        response["Content-Disposition"] = 'inline; filename="%s"' % download_name.replace('"', "")
        response["X-Frame-Options"] = "SAMEORIGIN"
        return response


class AccessLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AccessLog.objects.select_related("actor")
    serializer_class = AccessLogSerializer
    permission_classes = [GEDAdminPermission]


class AuditLogPagination(PageNumberPagination):
    """Pagina timeline/erros (evita carregar milhares de linhas de uma vez)."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = LIST_MAX_PAGE_SIZE


def _raise_date_errors(errors):
    if not errors:
        return
    payload = {}
    for field, message in errors:
        payload.setdefault(field, []).append(message)
    raise ValidationError(payload)


def _filter_created_at_range(queryset, request):
    """Aplica data_inicial/data_final (YYYY-MM-DD) em created_at.

    Intervalo inclusivo no fuso America/Sao_Paulo (settings.TIME_ZONE):
    De 00:00:00 ate Ate 23:59:59.999999 (implementado como < dia seguinte).
    Nao usa created_at__date (MariaDB sem tabelas CONVERT_TZ zera o resultado).
    """
    qs, errors = filter_created_at_range(
        queryset,
        data_inicial=(request.query_params.get("data_inicial") or "").strip(),
        data_final=(request.query_params.get("data_final") or "").strip(),
        data=(request.query_params.get("data") or "").strip(),
    )
    _raise_date_errors(errors)
    return qs


class AppErrorLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AppErrorLog.objects.all()
    serializer_class = AppErrorLogSerializer
    permission_classes = [GEDAdminPermission]
    pagination_class = AuditLogPagination

    def get_queryset(self):
        qs = _filter_created_at_range(AppErrorLog.objects.all(), self.request)
        level = (self.request.query_params.get("level") or "").strip()
        source = (self.request.query_params.get("source") or "").strip()
        q = (self.request.query_params.get("q") or "").strip()
        username = (self.request.query_params.get("username") or "").strip()
        if level:
            qs = qs.filter(level=level)
        if source:
            qs = qs.filter(source=source)
        if username:
            qs = qs.filter(username__icontains=username)
        if q:
            qs = qs.filter(
                Q(message__icontains=q)
                | Q(username__icontains=q)
                | Q(detail__icontains=q)
                | Q(source__icontains=q)
            )
        return qs


class ActivityLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Timeline de auditoria.

    Contadores (summary) e lista usam os mesmos filtros.
    Total do periodo: eventos do filtro atual; logout so entra se include_logout=1.
    """

    queryset = ActivityLog.objects.select_related("actor")
    serializer_class = ActivityLogSerializer
    permission_classes = [GEDAdminPermission]
    pagination_class = AuditLogPagination

    def get_queryset(self):
        qs = _filter_created_at_range(
            ActivityLog.objects.select_related("actor"), self.request
        )
        action = (self.request.query_params.get("action") or "").strip()
        entity_type = (self.request.query_params.get("entity_type") or "").strip()
        username = (self.request.query_params.get("username") or "").strip()
        q = (self.request.query_params.get("q") or "").strip()
        kind = (self.request.query_params.get("kind") or "").strip().lower()
        include_logout = (self.request.query_params.get("include_logout") or "").strip().lower()
        if action:
            qs = qs.filter(action=action)
        if entity_type:
            qs = qs.filter(entity_type=entity_type)
        if kind == "access":
            qs = qs.filter(entity_type="sessao")
        elif kind == "crud":
            qs = qs.exclude(entity_type="sessao")
        if username:
            qs = qs.filter(
                Q(actor__username__icontains=username)
                | Q(entity_label__icontains=username)
                | Q(entity_id__icontains=username)
            )
        if q:
            qs = qs.filter(
                Q(entity_label__icontains=q)
                | Q(entity_type__icontains=q)
                | Q(detail__icontains=q)
                | Q(actor__username__icontains=q)
                | Q(entity_id__icontains=q)
                | Q(action__icontains=q)
            )
        if include_logout not in ("1", "true", "yes"):
            qs = qs.exclude(action=ActivityLog.Action.LOGOUT)
        return qs

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """Contadores do filtro aplicado (mesmo queryset da lista).

        total = soma das acoes no filtro; logout so conta se include_logout=1.
        """
        qs = self.get_queryset()
        counts = qs.values("action").annotate(total=Count("id"))
        by_action = {row["action"]: row["total"] for row in counts}
        return Response(
            {
                "logins": by_action.get(ActivityLog.Action.LOGIN, 0),
                "login_fails": by_action.get(ActivityLog.Action.LOGIN_FAIL, 0),
                "logouts": by_action.get(ActivityLog.Action.LOGOUT, 0),
                "creates": by_action.get(ActivityLog.Action.CREATE, 0),
                "updates": by_action.get(ActivityLog.Action.UPDATE, 0),
                "deletes": by_action.get(ActivityLog.Action.DELETE, 0),
                "exports": by_action.get(ActivityLog.Action.EXPORT, 0),
                "denies": by_action.get(ActivityLog.Action.DENY, 0),
                "total": sum(by_action.values()),
                "timezone": "America/Sao_Paulo",
                "logout_in_total": (request.query_params.get("include_logout") or "").strip().lower()
                in ("1", "true", "yes"),
            }
        )

    @action(detail=False, methods=["get"], url_path="export")
    def export_txt(self, request):
        """Baixa .txt com os mesmos filtros da lista (streaming em lotes)."""
        raw_start = (request.query_params.get("data_inicial") or "").strip()
        raw_end = (request.query_params.get("data_final") or "").strip()
        raw_day = (request.query_params.get("data") or "").strip()
        if not raw_start and not raw_end and not raw_day:
            raise ValidationError(
                {"data": "Informe data ou data_inicial/data_final (YYYY-MM-DD)."}
            )
        qs = self.get_queryset().order_by("created_at", "id")
        start_label = raw_start or raw_day or raw_end or "periodo"
        end_label = raw_end or raw_day or raw_start or ""
        period = start_label if start_label == end_label or not end_label else "%s_%s" % (
            start_label,
            end_label,
        )
        username = (request.query_params.get("username") or "").strip()

        def line_batches(batch_size=500):
            yielded = False
            buffer = []
            for row in qs.iterator(chunk_size=batch_size):
                buffer.append(format_activity_line(row))
                yielded = True
                if len(buffer) >= batch_size:
                    yield "\n".join(buffer) + "\n"
                    buffer = []
            if buffer:
                yield "\n".join(buffer) + "\n"
            if not yielded:
                yield "# Nenhum evento em %s%s\n" % (
                    period,
                    (" para " + username) if username else "",
                )

        log_activity(
            request.user,
            ActivityLog.Action.EXPORT,
            "auditoria",
            entity_label=period,
            detail="export .txt | filtros aplicados | include_logout=%s"
            % ((request.query_params.get("include_logout") or "0")),
        )

        filename = "auditoria-%s%s.txt" % (
            period,
            ("-" + username) if username else "",
        )
        response = StreamingHttpResponse(
            line_batches(), content_type="text/plain; charset=utf-8"
        )
        response["Content-Disposition"] = 'attachment; filename="%s"' % filename
        return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def my_departments(request):
    """Departamentos e papeis do usuario logado (alimenta o front)."""
    return Response(departments_payload(request.user))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def my_permissions(request):
    """Matriz efetiva de modulos do usuario (unioes dos grupos)."""
    return Response(permissions_payload(request.user))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pendencias_documentais(request):
    """Lista pendencias do Acervo/DP: incompletos, vencendo e criticos."""
    ensure_module(request.user, "acervo", "read")
    dept = (request.query_params.get("department") or "").strip()
    if not dept.isdigit():
        raise ValidationError({"department": "Informe o departamento."})
    department_id = int(dept)
    ensure_can(request.user, "ler", department_id)

    from core.integrations.pendencias import build_pendencias

    empresa = (request.query_params.get("empresa") or "").strip()
    status_filter = (request.query_params.get("status") or "").strip().lower()
    gravidade_raw = (request.query_params.get("gravidade") or "").strip().lower()
    tipo_raw = (request.query_params.get("tipo") or request.query_params.get("tipos") or "").strip()

    gravidades = None
    if status_filter in ("critico", "vencendo", "incompleto"):
        gravidades = {status_filter}
    elif gravidade_raw:
        parts = {p.strip() for p in gravidade_raw.replace(";", ",").split(",") if p.strip()}
        parts &= {"critico", "vencendo", "incompleto"}
        gravidades = parts or None

    tipo_ids = None
    if tipo_raw:
        tipo_ids = {int(p) for p in tipo_raw.replace(";", ",").split(",") if p.strip().isdigit()}

    vencendo_dias = 30
    raw_dias = (request.query_params.get("vencendo_dias") or "").strip()
    if raw_dias.isdigit():
        vencendo_dias = max(1, min(365, int(raw_dias)))

    payload = build_pendencias(
        department_id,
        empresa=empresa,
        tipo_ids=tipo_ids,
        gravidades=gravidades,
        vencendo_dias=vencendo_dias,
    )
    return Response(payload)
