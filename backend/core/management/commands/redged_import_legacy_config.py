from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.integration_secrets import SecretsConfigurationError
from core.integration_service import bootstrap_from_env
from core.legacy_config import (
    default_legacy_paths,
    merge_env_file,
    parse_appconfig_ini,
    parse_db1_oracle,
    read_web2py_auth_key,
)


class Command(BaseCommand):
    help = (
        "Importa URI MariaDB (appconfig.ini) e Oracle (db1.py) para o .env do RedGED. "
        "Padrao: dry-run (use --write para gravar)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--write",
            action="store_true",
            help="Grava variaveis no backend/.env (nao sobrescreve chaves nao importadas).",
        )
        parser.add_argument(
            "--apply-integration",
            action="store_true",
            help="Apos --write, executa redged_set_integration --from-env (Oracle cifrado).",
        )
        parser.add_argument(
            "--legacy-root",
            type=str,
            default="",
            help="Raiz do repositorio ged-openrio (padrao: pai de redged/).",
        )
        parser.add_argument(
            "--appconfig",
            type=str,
            default="",
            help="Caminho para private/appconfig.ini do GED legado.",
        )
        parser.add_argument(
            "--db1",
            type=str,
            default="",
            help="Caminho para models/db1.py do GED legado.",
        )
        parser.add_argument(
            "--auth-key-path",
            type=str,
            default="",
            help="Caminho para auth.key copiado do servidor web2py (WEB2PY_AUTH_KEY).",
        )
        parser.add_argument(
            "--skip-oracle",
            action="store_true",
            help="Nao importar ORACLE_* de db1.py (mantem valores atuais do .env).",
        )
        parser.add_argument(
            "--mariadb-only",
            action="store_true",
            help="Alias para --skip-oracle: so MariaDB e autenticacao legado.",
        )

    def handle(self, *args, **options):
        repo_root = self._repo_root(options["legacy_root"])
        paths = default_legacy_paths(repo_root)
        if options["appconfig"]:
            paths["appconfig"] = Path(options["appconfig"])
        if options["db1"]:
            paths["db1"] = Path(options["db1"])
        if options["auth_key_path"]:
            paths["auth_key"] = Path(options["auth_key_path"])

        skip_oracle = options["skip_oracle"] or options["mariadb_only"]
        mariadb = parse_appconfig_ini(paths["appconfig"])
        oracle = None if skip_oracle else parse_db1_oracle(paths["db1"])
        auth_key = read_web2py_auth_key(paths["auth_key"])

        self.stdout.write("Relatorio de importacao legado -> RedGED\n")
        self._report_file("appconfig.ini", paths["appconfig"], mariadb is not None)
        if mariadb:
            self.stdout.write(
                "  MariaDB: %s@%s:%s/%s"
                % (mariadb.user, mariadb.host, mariadb.port, mariadb.database)
            )
        else:
            self.stdout.write(self.style.WARNING("  MariaDB: uri nao encontrada ou invalida."))

        self._report_file("db1.py", paths["db1"], oracle is not None)
        if oracle:
            self.stdout.write(
                "  Oracle: %s@%s:%s/%s (somente consulta no app legado)"
                % (oracle.user, oracle.host, oracle.port, oracle.service)
            )
        else:
            self.stdout.write(self.style.WARNING("  Oracle: DAL oracle:// nao encontrado."))

        self._report_file("auth.key", paths["auth_key"], auth_key is not None)
        if auth_key:
            self.stdout.write("  WEB2PY_AUTH_KEY: encontrado (valor omitido).")
        else:
            self.stdout.write(
                self.style.WARNING(
                    "  WEB2PY_AUTH_KEY: ausente - copie applications/ged/private/auth.key "
                    "do servidor web2py ou use --auth-key-path / WEB2PY_AUTH_KEY no .env."
                )
            )

        updates: dict[str, str] = {}
        if mariadb:
            updates.update(mariadb.env_lines())
            updates["REDGED_LEGACY_AUTH"] = "1"
        if oracle:
            updates.update(oracle.env_lines())
        if auth_key:
            updates["WEB2PY_AUTH_KEY"] = auth_key

        if not updates:
            raise CommandError("Nada para importar.")

        env_path = Path(settings.BASE_DIR) / ".env"
        if not options["write"]:
            self.stdout.write("\nDry-run: nenhum arquivo alterado. Use --write para gravar .env.")
            self.stdout.write("Chaves que seriam definidas/atualizadas:")
            for key in sorted(updates):
                if key in ("MARIADB_PASSWORD", "ORACLE_PASSWORD", "WEB2PY_AUTH_KEY"):
                    self.stdout.write("  %s=***" % key)
                elif key == "DATABASE_URL":
                    self.stdout.write("  DATABASE_URL=mysql://***")
                else:
                    self.stdout.write("  %s=%s" % (key, updates[key]))
            return

        merge_env_file(env_path, updates)
        self.stdout.write(self.style.SUCCESS("\nArquivo %s atualizado." % env_path))

        if options["apply_integration"]:
            try:
                config = bootstrap_from_env()
            except SecretsConfigurationError as error:
                raise CommandError(str(error)) from error
            self.stdout.write(
                self.style.SUCCESS(
                    "Integracao Oracle gravada (ativo=%s)."
                    % ("sim" if config.oracle_enabled else "nao")
                )
            )

    def _repo_root(self, legacy_root: str) -> Path:
        if legacy_root:
            return Path(legacy_root).resolve()
        # backend/ → redged/ → ged-openrio/
        return Path(settings.BASE_DIR).resolve().parent.parent

    def _report_file(self, label: str, path: Path, ok: bool) -> None:
        if not path.is_file():
            self.stdout.write(self.style.ERROR("[%s] arquivo ausente: %s" % (label, path)))
            return
        style = self.style.SUCCESS if ok else self.style.WARNING
        self.stdout.write(style("[%s] %s" % (label, path)))
