"""Handler DRF: registra acessos negados sem derrubar a resposta padrao."""

from __future__ import annotations

from rest_framework.exceptions import PermissionDenied, NotAuthenticated
from rest_framework.views import exception_handler


def redged_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    try:
        if isinstance(exc, PermissionDenied):
            request = context.get("request")
            view = context.get("view")
            from core.activity import log_activity
            from core.models import ActivityLog

            user = getattr(request, "user", None) if request else None
            path = getattr(request, "path", "") if request else ""
            view_name = type(view).__name__ if view is not None else ""
            log_activity(
                user if getattr(user, "is_authenticated", False) else None,
                ActivityLog.Action.DENY,
                "permissao",
                entity_label=view_name[:255],
                detail="path=%s | %s" % (path[:200], str(exc.detail)[:300]),
            )
        elif isinstance(exc, NotAuthenticated):
            pass
    except Exception:  # noqa: BLE001
        pass
    return response
