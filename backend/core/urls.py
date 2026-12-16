from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .integration_views import (
    integration_ldap_save,
    integration_ldap_test,
    integration_oracle_save,
    integration_oracle_test,
    integration_scanner_config,
    integration_status,
    integration_guia_liberar_reenvio,
    integration_guia_liberar_reenvio_lote,
    integration_wasabi_delete_object,
    integration_wasabi_iam_policy,
    integration_wasabi_objects,
    integration_wasabi_test,
    integration_wasabi_verify,
    missing_guides_by_collection,
    missing_guides_by_travel,
    oracle_funcionario_lookup,
    oracle_funcionario_prontuario_lookup,
    oracle_guia_lookup,
    oracle_guia_search,
)
from .station_views import (
    agent_installer,
    station_agent_config,
    station_device_detail,
    station_devices,
)
from .views import (
    AccessLogViewSet,
    ActivityLogViewSet,
    AppErrorLogViewSet,
    CaixaViewSet,
    DepartmentDocumentViewSet,
    DepartmentMembershipViewSet,
    DepartmentViewSet,
    DocumentTypeViewSet,
    my_departments,
    my_permissions,
    pendencias_documentais,
    GuiaLegadoViewSet,
    GuiaViewSet,
    LoteDeGuiaViewSet,
    LoteViewSet,
    ScanDocumentViewSet,
    StatusViewSet,
    SubjectFolderViewSet,
    current_user,
    csrf_cookie,
    GroupViewSet,
    ManagedUserViewSet,
    session_login,
    session_logout,
    guides_csv_report,
    operational_report,
    operational_report_operadores,
    process_lote,
    send_lote,
    scan_batch_into_lot,
    scan_into_lot,
    append_escl_network_host,
    ocr_status,
    scanner_devices,
)

router = DefaultRouter()
router.register("caixas", CaixaViewSet)
router.register("lotes", LoteViewSet)
router.register("guias", GuiaViewSet)
router.register("guias-legado", GuiaLegadoViewSet)
router.register("guias-do-lote", LoteDeGuiaViewSet)
router.register("documentos", ScanDocumentViewSet)
router.register("status", StatusViewSet)
router.register("usuarios", ManagedUserViewSet)
router.register("grupos", GroupViewSet)
router.register("departments", DepartmentViewSet)
router.register("department-memberships", DepartmentMembershipViewSet)
router.register("tipos-documento", DocumentTypeViewSet)
router.register("pastas", SubjectFolderViewSet)
router.register("documentos-departamento", DepartmentDocumentViewSet)
router.register("access-logs", AccessLogViewSet)
router.register("app-error-logs", AppErrorLogViewSet)
router.register("activity-logs", ActivityLogViewSet)

urlpatterns = [
    path("me/departments/", my_departments, name="my-departments"),
    path("me/permissions/", my_permissions, name="my-permissions"),
    path(
        "pendencias-documentais/",
        pendencias_documentais,
        name="pendencias-documentais",
    ),
    path("auth/csrf/", csrf_cookie, name="csrf-cookie"),
    path("auth/login/", session_login, name="session-login"),
    path("auth/logout/", session_logout, name="session-logout"),
    path("auth/me/", current_user, name="current-user"),
    path("digitalizacao/scanners/", scanner_devices, name="scanner-devices"),
    path("estacao/agente/", station_agent_config, name="station-agent-config"),
    path("estacao/dispositivos/", station_devices, name="station-devices"),
    path("estacao/dispositivos/<int:pk>/", station_device_detail, name="station-device-detail"),
    path("estacao/agente/instalador/", agent_installer, name="agent-installer"),
    path("digitalizacao/ocr-status/", ocr_status, name="ocr-status"),
    path(
        "digitalizacao/escl-hosts/",
        append_escl_network_host,
        name="append-escl-network-host",
    ),
    path("lotes/<int:lote_id>/digitalizar/", scan_into_lot, name="scan-into-lot"),
    path(
        "lotes/<int:lote_id>/digitalizar-lote/",
        scan_batch_into_lot,
        name="scan-batch-into-lot",
    ),
    path("lotes/<int:lote_id>/processar-lote/", process_lote, name="process-lote"),
    path("lotes/<int:lote_id>/enviar-lote/", send_lote, name="send-lote"),
    path("relatorios/", operational_report, name="operational-report"),
    path(
        "relatorios/operadores/",
        operational_report_operadores,
        name="operational-report-operadores",
    ),
    path("relatorios/guias.csv", guides_csv_report, name="guides-csv-report"),
    path(
        "relatorios/guias-nao-digitalizadas/",
        missing_guides_by_travel,
        name="missing-guides-travel",
    ),
    path(
        "relatorios/guias-nao-digitalizadas-arrec/",
        missing_guides_by_collection,
        name="missing-guides-collection",
    ),
    path("oracle/guias/", oracle_guia_lookup, name="oracle-guia-lookup"),
    path("oracle/guias/buscar/", oracle_guia_search, name="oracle-guia-search"),
    path("oracle/funcionarios/", oracle_funcionario_lookup, name="oracle-funcionario-lookup"),
    path("oracle/funcionarios/prontuario/", oracle_funcionario_prontuario_lookup, name="oracle-funcionario-prontuario-lookup"),
    path("integracao/status/", integration_status, name="integration-status"),
    path("integracao/oracle/", integration_oracle_save, name="integration-oracle-save"),
    path(
        "integracao/oracle/test/",
        integration_oracle_test,
        name="integration-oracle-test",
    ),
    path("integracao/ldap/", integration_ldap_save, name="integration-ldap-save"),
    path(
        "integracao/ldap/test/",
        integration_ldap_test,
        name="integration-ldap-test",
    ),
    path(
        "integracao/wasabi/test/",
        integration_wasabi_test,
        name="integration-wasabi-test",
    ),
    path(
        "integracao/wasabi/politica-iam/",
        integration_wasabi_iam_policy,
        name="integration-wasabi-iam-policy",
    ),
    path(
        "integracao/wasabi/verificar/",
        integration_wasabi_verify,
        name="integration-wasabi-verify",
    ),
    path(
        "integracao/wasabi/objetos/",
        integration_wasabi_objects,
        name="integration-wasabi-objects",
    ),
    path(
        "integracao/wasabi/objetos/apagar/",
        integration_wasabi_delete_object,
        name="integration-wasabi-delete-object",
    ),
    path(
        "integracao/guia/liberar-reenvio/",
        integration_guia_liberar_reenvio,
        name="integration-guia-liberar-reenvio",
    ),
    path(
        "integracao/guia/liberar-reenvio-lote/",
        integration_guia_liberar_reenvio_lote,
        name="integration-guia-liberar-reenvio-lote",
    ),
    path(
        "integracao/scanner/",
        integration_scanner_config,
        name="integration-scanner-config",
    ),
    path("", include(router.urls)),
]
