"""Autenticação segura: scrypt (stdlib), JWT HS256 assinado e Google OAuth (ID Token)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token


def hash_password(password: str) -> str:
    """Gera hash seguro com scrypt + salt aleatório de 16 bytes."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Verifica senha contra hash scrypt usando comparação em tempo constante."""
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    try:
        _, salt_b64, dk_b64 = stored_hash.split("$", 2)
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(dk_b64.encode())
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001
        return False


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def create_jwt(
    *,
    user_id: str,
    email: str,
    role: str,
    secret: str,
    ttl_hours: int = 24 * 7,
) -> tuple[str, str, datetime]:
    """Cria JWT HS256 assinado e retorna (token, jti, expires_at)."""
    now = datetime.now(UTC)
    exp = now + timedelta(hours=ttl_hours)
    jti = uuid.uuid4().hex
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    h_seg = _b64u_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_seg = _b64u_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    token = f"{h_seg}.{p_seg}.{_b64u_encode(sig)}"
    return token, jti, exp


def decode_jwt(token: str, secret: str) -> dict[str, Any] | None:
    """Valida assinatura e expiração de um JWT HS256."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        h_seg, p_seg, s_seg = parts
        signing_input = f"{h_seg}.{p_seg}".encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64u_decode(s_seg)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64u_decode(p_seg).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(datetime.now(UTC).timestamp()):
            return None
        return payload
    except Exception:  # noqa: BLE001
        return None


def verify_google_id_token(credential: str, google_client_id: str) -> dict[str, str]:
    """Valida ID Token do Google Identity Services (GIS) e extrai sub, email e nome."""
    if not google_client_id.strip():
        raise ValueError("GOOGLE_CLIENT_ID não configurado no Painel Administrativo.")
    info = google_id_token.verify_oauth2_token(
        credential,
        google_requests.Request(),
        audience=google_client_id.strip(),
    )
    email = str(info.get("email") or "").strip().lower()
    sub = str(info.get("sub") or "").strip()
    name = str(info.get("name") or email.split("@")[0]).strip()
    if not email or not sub:
        raise ValueError("Token Google inválido: e-mail ou identificador ausente.")
    if info.get("email_verified") is False:
        raise ValueError("Conta Google com e-mail não verificado.")
    return {"sub": sub, "email": email, "nome": name}
