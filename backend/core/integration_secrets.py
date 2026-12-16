import json
import os

from cryptography.fernet import Fernet, InvalidToken


class SecretsConfigurationError(RuntimeError):
    pass


def _fernet():
    key = os.environ.get("REDGED_CONFIG_KEY", "").strip()
    if not key:
        raise SecretsConfigurationError(
            "Defina REDGED_CONFIG_KEY no ambiente para criptografar credenciais."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (TypeError, ValueError) as error:
        raise SecretsConfigurationError(
            "REDGED_CONFIG_KEY invalida; use uma chave Fernet em base64."
        ) from error


def encrypt_secrets(payload: dict) -> bytes:
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return _fernet().encrypt(data)


def decrypt_secrets(ciphertext: bytes | None) -> dict:
    if not ciphertext:
        return {}
    try:
        data = _fernet().decrypt(bytes(ciphertext))
    except InvalidToken as error:
        raise SecretsConfigurationError(
            "Nao foi possivel decifrar as credenciais salvas."
        ) from error
    payload = json.loads(data.decode("utf-8"))
    return payload if isinstance(payload, dict) else {}


def generate_config_key() -> str:
    return Fernet.generate_key().decode("ascii")
