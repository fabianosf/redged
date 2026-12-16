from rest_framework.permissions import SAFE_METHODS, BasePermission


READ_GROUPS = {"Administradores", "Digitalizadores", "Somente Consulta"}
WRITE_GROUPS = {"Administradores", "Digitalizadores"}


class GEDGroupPermission(BasePermission):
    """Porta de entrada da API.

    Vale quem tem papel em algum departamento (ou, sem vinculos, os grupos
    antigos). A decisao fina por departamento e feita em ``core.departments``.
    """

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        # Import tardio: departments importa models, que nao dependem daqui.
        from .departments import user_can_use_app

        write = request.method not in SAFE_METHODS
        return user_can_use_app(request.user, write=write)


class GEDAdminPermission(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and (
                request.user.is_superuser
                or request.user.groups.filter(name="Administradores").exists()
            )
        )
