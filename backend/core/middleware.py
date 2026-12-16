"""Middleware de captura de erros nao tratados para AppErrorLog."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse


class AppErrorLogMiddleware:
    """Registra excecoes 500 nao tratadas (sem senhas)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, exception: Exception):
        try:
            from core.app_logging import log_app_error

            user = getattr(request, "user", None)
            username = ""
            if user is not None and getattr(user, "is_authenticated", False):
                username = getattr(user, "username", "") or ""
            log_app_error(
                source="api",
                message="Excecao nao tratada: %s" % type(exception).__name__,
                level="error",
                username=username,
                path=request.path[:512],
                status_code=500,
                detail=str(exception)[:500],
                exc=exception,
            )
        except Exception:  # noqa: BLE001
            pass
        return None
