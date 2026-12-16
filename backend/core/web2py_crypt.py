"""Verify web2py CRYPT passwords (pbkdf2 / HMAC) without importing gluon."""

from __future__ import annotations

import hashlib
import hmac
from hashlib import md5, sha1, sha224, sha256, sha384, sha512


DIGEST_ALG_BY_SIZE = {
    128 // 4: "md5",
    160 // 4: "sha1",
    224 // 4: "sha224",
    256 // 4: "sha256",
    384 // 4: "sha384",
    512 // 4: "sha512",
}


def _get_digest(name: str):
    name = name.lower()
    mapping = {
        "md5": md5,
        "sha1": sha1,
        "sha224": sha224,
        "sha256": sha256,
        "sha384": sha384,
        "sha512": sha512,
    }
    if name not in mapping:
        raise ValueError(f"Invalid digest algorithm: {name}")
    return mapping[name]


def _pbkdf2_hex(data: str, salt: str, iterations: int, keylen: int, alg: str) -> str:
    digest = _get_digest(alg)()
    raw = hashlib.pbkdf2_hmac(
        digest.name, data.encode("utf-8"), salt.encode("utf-8"), iterations, keylen
    )
    return raw.hex()


def simple_hash(text: str, key: str = "", salt: str = "", digest_alg: str = "md5") -> str:
    if digest_alg.startswith("pbkdf2"):
        inner = digest_alg[7:-1]
        iterations, keylen, alg = inner.split(",")
        return _pbkdf2_hex(text, salt, int(iterations), int(keylen), alg)
    if key:
        digest = _get_digest(digest_alg)
        return hmac.new((key + salt).encode("utf-8"), text.encode("utf-8"), digest).hexdigest()
    digest = _get_digest(digest_alg)()
    digest.update((text + salt).encode("utf-8"))
    return digest.hexdigest()


def verify_web2py_password(password: str, stored_password: str, hmac_key: str) -> bool:
    if not stored_password or not password:
        return False

    if hmac_key and ":" in hmac_key:
        key = hmac_key.split(":", 1)[1]
    else:
        key = hmac_key or ""

    if stored_password.count("$") == 2:
        digest_alg, salt, _hash = stored_password.split("$", 2)
        hashed = simple_hash(password, key, salt, digest_alg)
        candidate = f"{digest_alg}${salt}${hashed}"
        return hmac.compare_digest(candidate, stored_password)

    digest_alg = DIGEST_ALG_BY_SIZE.get(len(stored_password))
    if not digest_alg:
        return False
    candidate = simple_hash(password, key, "", digest_alg)
    return hmac.compare_digest(candidate, stored_password)
