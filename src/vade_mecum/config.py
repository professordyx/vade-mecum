"""Configurações da aplicação carregadas via variáveis de ambiente (.env)."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Neo4j
    neo4j_uri: str = Field(default="bolt://localhost:7687")
    neo4j_user: str = Field(default="neo4j")
    neo4j_password: str = Field(default="vademecum123")
    neo4j_database: str = Field(default="neo4j")

    # Gemini API
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.5-flash-lite")
    gemini_embedding_model: str = Field(default="gemini-embedding-001")
    gemini_embedding_dim: int = Field(default=768, ge=128, le=3072)

    # Dados e versionamento
    data_dir: Path = Field(default=Path("./data"))
    default_edition: str = Field(default="live")
    http_timeout_seconds: float = Field(default=30.0)
    root_path: str = Field(default="", description="Subcaminho de proxy reverso, ex.: /vade-mecum")
    public_base_url: str = Field(default="https://vade-mecum.pro")

    # SaaS Auth & Pagamentos (Asaas + Google OAuth)
    admin_email: str = Field(
        default="diocelio@bluestars.com.br",
        description="E-mail exclusivo com permissão de administrador do sistema",
    )
    jwt_secret: str = Field(default="vade-mecum-dev-secret-troque-em-producao")
    google_client_id: str = Field(default="")
    asaas_api_key: str = Field(default="")
    asaas_env: str = Field(default="sandbox")
    asaas_webhook_token: str = Field(default="")
    require_auth: bool = Field(default=True)


def get_settings() -> Settings:
    return Settings()
