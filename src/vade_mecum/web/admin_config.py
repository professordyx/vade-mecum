"""Gerenciador seguro de configurações em tempo de execução (.env) para o Painel Administrativo.

Garante:
- Persistência atômica no arquivo `.env` local com permissão restrita (`0600`).
- Mascaramento obrigatório de credenciais (`GEMINI_API_KEY`, `NEO4J_PASSWORD`) em todas as leituras.
- Recarga dinâmica sem necessidade de reiniciar o servidor web.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from vade_mecum.config import Settings

ENV_KEY_MAP = {
    "gemini_api_key": "GEMINI_API_KEY",
    "gemini_model": "GEMINI_MODEL",
    "gemini_embedding_model": "GEMINI_EMBEDDING_MODEL",
    "gemini_embedding_dim": "GEMINI_EMBEDDING_DIM",
    "neo4j_uri": "NEO4J_URI",
    "neo4j_user": "NEO4J_USER",
    "neo4j_password": "NEO4J_PASSWORD",
    "neo4j_database": "NEO4J_DATABASE",
    "storage_backend": "STORAGE_BACKEND",
    "default_edition": "DEFAULT_EDITION",
    "google_client_id": "GOOGLE_CLIENT_ID",
    "asaas_api_key": "ASAAS_API_KEY",
    "asaas_env": "ASAAS_ENV",
    "asaas_webhook_token": "ASAAS_WEBHOOK_TOKEN",
    "public_base_url": "PUBLIC_BASE_URL",
    "admin_email": "ADMIN_EMAIL",
}


def mask_secret(value: str) -> str:
    """Retorna representação mascarada de um segredo (nunca expõe o valor completo)."""
    clean = value.strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "•" * len(clean)
    return f"{clean[:4]}{'•' * 8}{clean[-4:]}"


class AdminConfigPublic(BaseModel):
    """Visão pública segura da configuração (sem segredos em texto plano)."""

    storage_backend: Literal["neo4j", "memory"] = "neo4j"
    gemini_api_key_configured: bool = False
    gemini_api_key_masked: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dim: int = 768
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password_configured: bool = False
    neo4j_database: str = "neo4j"
    default_edition: str = "live"
    google_client_id: str = ""
    asaas_api_key_configured: bool = False
    asaas_api_key_masked: str = ""
    asaas_env: str = "sandbox"
    asaas_webhook_token_configured: bool = False
    public_base_url: str = "https://vade-mecum.pro"
    admin_email: str = "diocelio@bluestars.com.br"
    env_file: str = ".env"


class AdminConfigUpdate(BaseModel):
    """Payload de atualização enviado pelo Painel Administrativo."""

    storage_backend: Literal["neo4j", "memory"] | None = None
    gemini_api_key: str | None = Field(
        default=None, description="Deixe vazio/None para manter a chave atual"
    )
    clear_gemini_api_key: bool = False
    gemini_model: str | None = None
    gemini_embedding_model: str | None = None
    gemini_embedding_dim: int | None = Field(default=None, ge=128, le=3072)
    neo4j_uri: str | None = None
    neo4j_user: str | None = None
    neo4j_password: str | None = None
    neo4j_database: str | None = None
    default_edition: str | None = None
    google_client_id: str | None = None
    asaas_api_key: str | None = None
    asaas_env: Literal["sandbox", "production"] | None = None
    asaas_webhook_token: str | None = None
    public_base_url: str | None = None


class RuntimeConfigManager:
    """Lê e grava configurações do projeto no arquivo `.env` e sincroniza `os.environ`."""

    def __init__(self, env_path: Path | None = None) -> None:
        self.env_path = env_path or Path(".env")

    def _read_env_dict(self) -> dict[str, str]:
        data: dict[str, str] = {}
        if not self.env_path.exists():
            return data
        for raw_line in self.env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            data[k.strip()] = v
        return data

    def load_settings(self) -> tuple[Settings, Literal["neo4j", "memory"]]:
        env_vals = self._read_env_dict()
        # Sincroniza valores do .env com prioridade sobre defaults vazios
        kwargs: dict[str, object] = {}
        for field_name, env_key in ENV_KEY_MAP.items():
            if field_name == "storage_backend":
                continue
            val = env_vals.get(env_key)
            if val is None:
                val = os.environ.get(env_key)
            if val is not None:
                kwargs[field_name] = val

        settings = Settings(**kwargs)  # type: ignore[arg-type]
        raw_backend = (
            env_vals.get("STORAGE_BACKEND") or os.environ.get("STORAGE_BACKEND") or "neo4j"
        ).lower()
        backend: Literal["neo4j", "memory"] = "memory" if raw_backend == "memory" else "neo4j"
        return settings, backend

    def get_public_config(self) -> AdminConfigPublic:
        settings, backend = self.load_settings()
        return AdminConfigPublic(
            storage_backend=backend,
            gemini_api_key_configured=bool(settings.gemini_api_key.strip()),
            gemini_api_key_masked=mask_secret(settings.gemini_api_key),
            gemini_model=settings.gemini_model,
            gemini_embedding_model=settings.gemini_embedding_model,
            gemini_embedding_dim=settings.gemini_embedding_dim,
            neo4j_uri=settings.neo4j_uri,
            neo4j_user=settings.neo4j_user,
            neo4j_password_configured=bool(settings.neo4j_password.strip()),
            neo4j_database=settings.neo4j_database,
            default_edition=settings.default_edition,
            google_client_id=settings.google_client_id,
            asaas_api_key_configured=bool(settings.asaas_api_key.strip()),
            asaas_api_key_masked=mask_secret(settings.asaas_api_key),
            asaas_env=settings.asaas_env,
            asaas_webhook_token_configured=bool(settings.asaas_webhook_token.strip()),
            public_base_url=settings.public_base_url,
            admin_email=settings.admin_email.strip().lower(),
            env_file=str(self.env_path),
        )

    def update_config(self, payload: AdminConfigUpdate) -> AdminConfigPublic:
        updates: dict[str, str] = {}

        if payload.clear_gemini_api_key:
            updates["GEMINI_API_KEY"] = ""
        elif (
            payload.gemini_api_key is not None
            and payload.gemini_api_key.strip()
            and "•" not in payload.gemini_api_key
        ):
            # Ignora se o usuário reenviou acidentalmente a string mascarada
            updates["GEMINI_API_KEY"] = payload.gemini_api_key.strip()

        simple_fields = [
            "storage_backend",
            "gemini_model",
            "gemini_embedding_model",
            "gemini_embedding_dim",
            "neo4j_uri",
            "neo4j_user",
            "neo4j_database",
            "default_edition",
            "google_client_id",
            "asaas_env",
            "public_base_url",
        ]
        for fname in simple_fields:
            val = getattr(payload, fname)
            if val is not None:
                updates[ENV_KEY_MAP[fname]] = str(val).strip()

        if payload.neo4j_password is not None and payload.neo4j_password.strip():
            updates["NEO4J_PASSWORD"] = payload.neo4j_password.strip()
        if (
            payload.asaas_api_key is not None
            and payload.asaas_api_key.strip()
            and "•" not in payload.asaas_api_key
        ):
            updates["ASAAS_API_KEY"] = payload.asaas_api_key.strip()
        if (
            payload.asaas_webhook_token is not None
            and payload.asaas_webhook_token.strip()
            and "•" not in payload.asaas_webhook_token
        ):
            updates["ASAAS_WEBHOOK_TOKEN"] = payload.asaas_webhook_token.strip()

        if updates:
            self._write_env_updates(updates)
            for k, v in updates.items():
                os.environ[k] = v

        return self.get_public_config()

    def _write_env_updates(self, updates: dict[str, str]) -> None:
        lines: list[str] = []
        if self.env_path.exists():
            lines = self.env_path.read_text(encoding="utf-8").splitlines()

        remaining = dict(updates)
        new_lines: list[str] = []

        for line in lines:
            m = re.match(r"^\s*([A-Z0-9_]+)\s*=", line)
            if m and m.group(1) in remaining:
                key = m.group(1)
                val = remaining.pop(key)
                new_lines.append(f"{key}={val}")
            else:
                new_lines.append(line)

        for key, val in remaining.items():
            new_lines.append(f"{key}={val}")

        self.env_path.parent.mkdir(parents=True, exist_ok=True)
        content = "\n".join(new_lines) + "\n"
        tmp = self.env_path.parent / f".{self.env_path.name}.tmp"
        try:
            tmp.write_text(content, encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            tmp.replace(self.env_path)
        except OSError:
            # Em containers Docker com single-file bind mount (`./.env:/app/.env`),
            # `rename()`/`replace()` lança EBUSY ([Errno 16] Device or resource busy).
            # Nesse caso, escrevemos in-place diretamente no arquivo montado.
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            self.env_path.write_text(content, encoding="utf-8")
            try:
                os.chmod(self.env_path, 0o600)
            except OSError:
                pass
