"""Upload de PDFs para Wasabi (API S3-compatible)."""

from __future__ import annotations

import mimetypes
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class WasabiSettings:
    enabled: bool
    access_key_id: str
    secret_access_key: str
    bucket: str
    region: str
    endpoint_url: str
    key_prefix: str
    acl: str
    upload_timeout: int


class WasabiConfigurationError(Exception):
    pass


class WasabiUploadError(Exception):
    pass


class WasabiKeyError(Exception):
    pass


def _env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _normalize_endpoint_url(endpoint: str, region: str) -> str:
    endpoint = (endpoint or "").strip()
    if not endpoint:
        return "https://s3.%s.wasabisys.com" % region
    if not endpoint.startswith(("http://", "https://")):
        endpoint = "https://" + endpoint
    return endpoint


def get_wasabi_settings() -> WasabiSettings | None:
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        return None
    access_key = os.environ.get("REDGED_WASABI_ACCESS_KEY_ID", "").strip()
    secret_key = os.environ.get("REDGED_WASABI_SECRET_ACCESS_KEY", "").strip()
    bucket = os.environ.get("REDGED_WASABI_BUCKET", "").strip()
    region = os.environ.get("REDGED_WASABI_REGION", "us-east-1").strip() or "us-east-1"
    endpoint = _normalize_endpoint_url(
        os.environ.get("REDGED_WASABI_ENDPOINT_URL", "").strip(),
        region,
    )
    prefix = os.environ.get("REDGED_WASABI_KEY_PREFIX", "").strip()
    if prefix and not prefix.endswith("/"):
        prefix = prefix + "/"
    acl = os.environ.get("REDGED_WASABI_ACL", "private").strip() or "private"
    try:
        timeout = int(os.environ.get("REDGED_WASABI_UPLOAD_TIMEOUT", "120") or "120")
    except ValueError:
        timeout = 120
    if not all([access_key, secret_key, bucket]):
        raise WasabiConfigurationError(
            "Wasabi habilitado, mas faltam REDGED_WASABI_ACCESS_KEY_ID, "
            "REDGED_WASABI_SECRET_ACCESS_KEY ou REDGED_WASABI_BUCKET."
        )
    return WasabiSettings(
        enabled=True,
        access_key_id=access_key,
        secret_access_key=secret_key,
        bucket=bucket,
        region=region,
        endpoint_url=endpoint,
        key_prefix=prefix,
        acl=acl,
        upload_timeout=max(timeout, 30),
    )


def is_wasabi_configured() -> bool:
    try:
        return get_wasabi_settings() is not None
    except WasabiConfigurationError:
        return False


def is_probable_wasabi_key(arquivo: str) -> bool:
    """True se `arquivo` parece chave S3 (ex.: redged/13924/guia.pdf), nao nome local."""
    key = (arquivo or "").strip().lstrip("/")
    if not key or "\\" in key:
        return False
    return "/" in key


def legacy_object_key(filename: str, settings: WasabiSettings | None = None) -> str:
    """Chave dos PDFs copiados do Swift: {prefixo}legado/{nome}, ex. redged/legado/guia-19-K1TDH.pdf."""
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    name = (filename or "").strip().replace("\\", "/").split("/")[-1]
    if not name or name in (".", "..") or ".." in name:
        raise WasabiKeyError("Nome de arquivo legado invalido.")
    folder = os.environ.get("REDGED_WASABI_LEGACY_PREFIX", "legado").strip().strip("/")
    prefix = settings.key_prefix or ""
    key = "%s%s/%s" % (prefix, folder, name) if folder else "%s%s" % (prefix, name)
    return assert_key_under_prefix(key, settings)


def wasabi_status_for_api() -> dict:
    enabled = _env_bool("REDGED_WASABI_ENABLED", "0")
    try:
        settings = get_wasabi_settings()
        configured = settings is not None
        bucket = settings.bucket if settings else os.environ.get("REDGED_WASABI_BUCKET", "").strip()
        region = settings.region if settings else os.environ.get("REDGED_WASABI_REGION", "").strip()
    except WasabiConfigurationError:
        configured = False
        bucket = os.environ.get("REDGED_WASABI_BUCKET", "").strip()
        region = os.environ.get("REDGED_WASABI_REGION", "").strip()
    return {
        "enabled": enabled,
        "configured": configured,
        "bucket": bucket,
        "region": region,
    }


def sanitize_object_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    if not base or base in (".", ".."):
        raise WasabiUploadError("Nome de arquivo invalido para o Wasabi.")
    ascii_name = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    cleaned = _SAFE_NAME.sub("_", ascii_name).strip("._")
    if not cleaned:
        raise WasabiUploadError("Nome de arquivo invalido para o Wasabi.")
    return cleaned[:200]


def build_object_key(*, lote_id: int, filename: str, settings: WasabiSettings) -> str:
    safe = sanitize_object_filename(filename)
    return "%s%s/%s" % (settings.key_prefix, lote_id, safe)


def build_department_object_key(
    *,
    department_slug: str,
    matricula: str = "",
    folder_id: int | None = None,
    document_type_codigo: str = "",
    filename: str,
    settings: WasabiSettings,
) -> str:
    """Chave: {prefix}{dept_slug}/{matricula}/{arquivo}.

    Ex.: redged/departamento-pessoal/57819/cnh-ab12cd34.pdf
    ``document_type_codigo`` e ``folder_id`` ficam so como fallback legado
    (matricula vazia → pasta-{folder_id}).
    """
    del document_type_codigo  # nao entra mais no caminho
    safe = sanitize_object_filename(filename)
    dept = _SAFE_NAME.sub("_", (department_slug or "dept").strip()).strip("._") or "dept"
    person = _SAFE_NAME.sub("_", (matricula or "").strip()).strip("._")
    if not person:
        if folder_id is not None:
            person = "pasta-%s" % int(folder_id)
        else:
            person = "sem-matricula"
    return "%s%s/%s/%s" % (settings.key_prefix, dept, person, safe)


def _s3_client(settings: WasabiSettings):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.endpoint_url,
        region_name=settings.region,
        aws_access_key_id=settings.access_key_id,
        aws_secret_access_key=settings.secret_access_key,
        config=Config(
            connect_timeout=min(settings.upload_timeout, 60),
            read_timeout=settings.upload_timeout,
            retries={"max_attempts": 2, "mode": "standard"},
        ),
    )


def upload_file(local_path: Path, object_key: str, settings: WasabiSettings | None = None) -> str:
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    path = Path(local_path)
    if not path.is_file():
        raise WasabiUploadError("Arquivo local nao encontrado: %s" % path)
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    extra = {"ContentType": content_type}
    if settings.acl:
        extra["ACL"] = settings.acl
    try:
        client = _s3_client(settings)
        with path.open("rb") as handle:
            client.upload_fileobj(handle, settings.bucket, object_key, ExtraArgs=extra)
    except WasabiConfigurationError:
        raise
    except Exception as error:  # noqa: BLE001 — boto3 ClientError e rede
        raise WasabiUploadError("Falha ao enviar para Wasabi: %s" % error) from error
    return object_key


class WasabiObjectExists(Exception):
    pass


def object_exists(object_key: str, settings: WasabiSettings) -> bool:
    from botocore.exceptions import ClientError

    try:
        _s3_client(settings).head_object(Bucket=settings.bucket, Key=object_key)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return False
        raise WasabiUploadError("Erro ao consultar Wasabi: %s" % code) from error
    return True


def upload_bytes(
    data: bytes,
    object_key: str,
    content_type: str = "application/pdf",
    settings: WasabiSettings | None = None,
) -> str:
    """Grava um objeto novo; recusa sobrescrever chave existente."""
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    key = assert_key_under_prefix(object_key, settings)
    if object_exists(key, settings):
        raise WasabiObjectExists("Objeto %s ja existe no Wasabi." % key)
    extra = {"ContentType": content_type}
    if settings.acl:
        extra["ACL"] = settings.acl
    try:
        _s3_client(settings).put_object(Bucket=settings.bucket, Key=key, Body=data, **extra)
    except Exception as error:  # noqa: BLE001 — boto3 ClientError e rede
        raise WasabiUploadError("Falha ao enviar para Wasabi: %s" % error) from error
    return key


def list_keys(prefix: str, settings: WasabiSettings | None = None):
    """Gera (chave, tamanho) de todos os objetos sob `prefix` (dentro do prefixo do .env)."""
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    full_prefix = assert_key_under_prefix(prefix, settings)
    paginator = _s3_client(settings).get_paginator("list_objects_v2")
    try:
        for page in paginator.paginate(Bucket=settings.bucket, Prefix=full_prefix):
            for row in page.get("Contents") or []:
                key = row.get("Key") or ""
                if key and not key.endswith("/"):
                    yield key, row.get("Size")
    except Exception as error:  # noqa: BLE001
        raise WasabiUploadError("Erro ao listar Wasabi: %s" % error) from error


def _normalized_key_prefix(settings: WasabiSettings) -> str:
    return (settings.key_prefix or "").strip().lstrip("/")


def build_list_prefix(settings: WasabiSettings, prefix_suffix: str = "") -> str:
    """Prefixo S3 = key_prefix do .env + filtro opcional (ex.: 13924/)."""
    base = settings.key_prefix or ""
    extra = (prefix_suffix or "").strip().replace("\\", "/").lstrip("/")
    if ".." in extra.split("/"):
        raise WasabiKeyError("Prefixo de listagem invalido.")
    return "%s%s" % (base, extra)


def key_is_under_prefix(object_key: str, settings: WasabiSettings) -> bool:
    key = (object_key or "").strip().lstrip("/")
    prefix = _normalized_key_prefix(settings)
    if not prefix:
        return bool(key)
    if key == prefix or key.startswith(prefix.rstrip("/") + "/"):
        return True
    return False


def assert_key_under_prefix(object_key: str, settings: WasabiSettings | None = None) -> str:
    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    key = (object_key or "").strip().lstrip("/")
    if not key:
        raise WasabiKeyError("Chave do objeto vazia.")
    if not key_is_under_prefix(key, settings):
        raise WasabiKeyError(
            "Chave fora do prefixo permitido (%s)." % (settings.key_prefix or "")
        )
    return key


def list_objects_page(
    *,
    prefix_suffix: str = "",
    max_keys: int = 50,
    continuation_token: str = "",
    settings: WasabiSettings | None = None,
) -> dict:
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        return {
            "ok": False,
            "bucket": "",
            "prefix": "",
            "objects": [],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": "Wasabi desligado (REDGED_WASABI_ENABLED=0).",
        }
    try:
        settings = settings if settings is not None else get_wasabi_settings()
    except WasabiConfigurationError as error:
        return {
            "ok": False,
            "bucket": "",
            "prefix": "",
            "objects": [],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": str(error),
        }
    if settings is None:
        return {
            "ok": False,
            "bucket": "",
            "prefix": "",
            "objects": [],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": "Wasabi nao configurado.",
        }
    try:
        full_prefix = build_list_prefix(settings, prefix_suffix)
    except WasabiKeyError as error:
        return {
            "ok": False,
            "bucket": settings.bucket,
            "prefix": "",
            "objects": [],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": str(error),
        }
    limit = max(1, min(int(max_keys), 200))
    params = {
        "Bucket": settings.bucket,
        "Prefix": full_prefix,
        "MaxKeys": limit,
    }
    token = (continuation_token or "").strip()
    if token:
        params["ContinuationToken"] = token
    try:
        response = _s3_client(settings).list_objects_v2(**params)
    except Exception as error:  # noqa: BLE001
        return {
            "ok": False,
            "bucket": settings.bucket,
            "prefix": full_prefix,
            "objects": [],
            "is_truncated": False,
            "next_continuation_token": "",
            "detail": "Erro ao listar Wasabi: %s" % error,
        }
    objects = []
    for row in response.get("Contents") or []:
        key = row.get("Key") or ""
        if not key or key.endswith("/"):
            continue
        last_modified = row.get("LastModified")
        objects.append(
            {
                "key": key,
                "size": row.get("Size"),
                "last_modified": last_modified.isoformat() if last_modified else None,
            }
        )
    return {
        "ok": True,
        "bucket": settings.bucket,
        "prefix": full_prefix,
        "objects": objects,
        "is_truncated": bool(response.get("IsTruncated")),
        "next_continuation_token": response.get("NextContinuationToken") or "",
        "detail": "%s objeto(s) nesta pagina." % len(objects),
    }


def delete_object(object_key: str, settings: WasabiSettings | None = None) -> dict:
    """Remove objeto do bucket (best-effort). Nao levanta excecao em falha de rede."""
    from botocore.exceptions import ClientError

    key = (object_key or "").strip().lstrip("/")
    base = {
        "removed": False,
        "access_denied": False,
        "wasabi_key": key,
        "detail": "",
    }
    if not key:
        base["detail"] = "Chave do objeto vazia."
        return base
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        base["detail"] = "Wasabi desligado; objeto nao removido."
        return base
    try:
        settings = settings if settings is not None else get_wasabi_settings()
    except WasabiConfigurationError as error:
        base["detail"] = str(error)
        return base
    if settings is None:
        base["detail"] = "Wasabi nao configurado; objeto nao removido."
        return base
    try:
        _s3_client(settings).delete_object(Bucket=settings.bucket, Key=key)
        base["removed"] = True
        base["detail"] = "Objeto removido do Wasabi."
        return base
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchKey", "NotFound"):
            base["detail"] = "Objeto ja ausente no Wasabi."
            return base
        if code in ("AccessDenied", "403"):
            base["access_denied"] = True
            base["detail"] = (
                "Sem permissao DeleteObject no Wasabi (politica IAM da chave de acesso)."
            )
            return base
        base["detail"] = "Erro ao remover do Wasabi: %s" % error
        return base
    except Exception as error:  # noqa: BLE001
        base["detail"] = "Erro ao remover do Wasabi: %s" % error
        return base


def ping_wasabi(settings: WasabiSettings | None = None) -> bool:
    return ping_wasabi_detail(settings=settings).get("ok") is True


def _iam_prefix_segment(settings: WasabiSettings) -> str:
    return (settings.key_prefix or "").strip().strip("/")


def build_recommended_iam_policy(settings: WasabiSettings) -> dict:
    """Politica IAM minima para upload, listagem e delete no prefixo RedGED."""
    bucket = settings.bucket
    prefix = _iam_prefix_segment(settings)
    if prefix:
        object_arn = "arn:aws:s3:::%s/%s/*" % (bucket, prefix)
        list_prefix = ["%s/*" % prefix]
    else:
        object_arn = "arn:aws:s3:::%s/*" % bucket
        list_prefix = ["*"]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "RedGEDListBucket",
                "Effect": "Allow",
                "Action": ["s3:ListBucket"],
                "Resource": ["arn:aws:s3:::%s" % bucket],
                "Condition": {"StringLike": {"s3:prefix": list_prefix}},
            },
            {
                "Sid": "RedGEDObjectAccess",
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject",
                    "s3:HeadObject",
                ],
                "Resource": [object_arn],
            },
        ],
    }


def check_wasabi_permissions_detail(settings: WasabiSettings | None = None) -> dict:
    """Testa ListBucket e DeleteObject (probe inexistente) com a chave do .env."""
    from botocore.exceptions import ClientError

    base = {
        "list_bucket": False,
        "delete_object": False,
        "head_bucket": False,
        "detail_list": "",
        "detail_delete": "",
    }
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        base["detail"] = "Wasabi desligado."
        return base
    try:
        settings = settings if settings is not None else get_wasabi_settings()
    except WasabiConfigurationError as error:
        base["detail"] = str(error)
        return base
    if settings is None:
        base["detail"] = "Wasabi nao configurado."
        return base
    client = _s3_client(settings)
    try:
        client.head_bucket(Bucket=settings.bucket)
        base["head_bucket"] = True
    except Exception as error:  # noqa: BLE001
        base["detail"] = "HeadBucket falhou: %s" % error
        return base
    list_prefix = settings.key_prefix or ""
    try:
        client.list_objects_v2(Bucket=settings.bucket, Prefix=list_prefix, MaxKeys=1)
        base["list_bucket"] = True
        base["detail_list"] = "ListBucket OK."
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        base["detail_list"] = "ListBucket: %s (%s)" % (code, error)
    seg = _iam_prefix_segment(settings)
    probe = "%s.__redged_delete_probe__" % (seg or "redged")
    try:
        client.delete_object(Bucket=settings.bucket, Key=probe)
        base["delete_object"] = True
        base["detail_delete"] = "DeleteObject OK."
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchKey", "NotFound"):
            base["delete_object"] = True
            base["detail_delete"] = "DeleteObject OK (objeto probe inexistente)."
        elif code in ("AccessDenied", "403"):
            base["detail_delete"] = (
                "DeleteObject negado — inclua s3:DeleteObject na politica IAM do sub-usuario."
            )
        else:
            base["detail_delete"] = "DeleteObject: %s (%s)" % (code, error)
    base["can_delete_in_app"] = base["delete_object"]
    base["can_list_in_app"] = base["list_bucket"]
    return base


def ping_wasabi_detail(settings: WasabiSettings | None = None) -> dict:
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        return {"ok": False, "detail": "Wasabi desligado (REDGED_WASABI_ENABLED=0)."}
    try:
        settings = settings if settings is not None else get_wasabi_settings()
    except WasabiConfigurationError as error:
        return {"ok": False, "detail": str(error)}
    if settings is None:
        return {"ok": False, "detail": "Wasabi nao configurado."}
    try:
        _s3_client(settings).head_bucket(Bucket=settings.bucket)
        return {
            "ok": True,
            "detail": "Bucket Wasabi acessivel (%s)." % settings.bucket,
            "bucket": settings.bucket,
        }
    except Exception as error:  # noqa: BLE001
        return {
            "ok": False,
            "detail": (
                "Nao foi possivel acessar o bucket Wasabi. Verifique credenciais, "
                "regiao, endpoint e rede. (%s)"
            )
            % error,
            "bucket": settings.bucket,
        }


def head_object_info(object_key: str, settings: WasabiSettings | None = None) -> dict:
    from botocore.exceptions import ClientError

    key = (object_key or "").strip().lstrip("/")
    base = {
        "exists": False,
        "verified": False,
        "wasabi_key": key,
        "key": key,
        "bucket": "",
        "content_length": None,
        "last_modified": None,
        "detail": "",
    }
    if not key:
        base["detail"] = "Chave do objeto vazia."
        return base
    if not _env_bool("REDGED_WASABI_ENABLED", "0"):
        base["detail"] = "Wasabi desligado (REDGED_WASABI_ENABLED=0)."
        return base
    try:
        settings = settings if settings is not None else get_wasabi_settings()
    except WasabiConfigurationError as error:
        base["detail"] = str(error)
        return base
    if settings is None:
        base["detail"] = "Wasabi nao configurado."
        return base
    base["bucket"] = settings.bucket
    try:
        response = _s3_client(settings).head_object(Bucket=settings.bucket, Key=key)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchKey", "NotFound"):
            base["detail"] = "Objeto nao encontrado no bucket (%s)." % key
            return base
        base["detail"] = "Erro ao consultar Wasabi: %s" % error
        return base
    except Exception as error:  # noqa: BLE001
        base["detail"] = "Erro ao consultar Wasabi: %s" % error
        return base
    last_modified = response.get("LastModified")
    base.update(
        {
            "exists": True,
            "verified": True,
            "content_length": response.get("ContentLength"),
            "last_modified": last_modified.isoformat() if last_modified else None,
            "detail": "Objeto encontrado no Wasabi.",
        }
    )
    return base

class WasabiObjectNotFound(LookupError):
    pass


def download_object(
    object_key: str, settings: WasabiSettings | None = None, max_bytes: int = 50 * 1024 * 1024
) -> bytes:
    """Baixa um objeto do bucket (somente leitura), restrito ao prefixo configurado."""
    from botocore.exceptions import ClientError

    settings = settings or get_wasabi_settings()
    if settings is None:
        raise WasabiConfigurationError("Wasabi nao esta configurado.")
    key = assert_key_under_prefix(object_key, settings)
    try:
        response = _s3_client(settings).get_object(Bucket=settings.bucket, Key=key)
        body = response["Body"]
        data = body.read(max_bytes + 1)
        body.close()
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code in ("NoSuchKey", "404", "NotFound"):
            raise WasabiObjectNotFound("Arquivo %s nao existe no Wasabi." % key) from error
        raise WasabiUploadError("Falha ao ler do Wasabi: %s" % code) from error
    except Exception as error:  # noqa: BLE001 — rede
        raise WasabiUploadError("Falha ao ler do Wasabi: %s" % error) from error
    if len(data) > max_bytes:
        raise WasabiUploadError("Arquivo %s maior que o limite de 50 MB." % key)
    return data
