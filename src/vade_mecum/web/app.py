"""Aplicação FastAPI do Vade Mecum Legal GraphRAG (UI Interativa + Painel Administrativo)."""

from __future__ import annotations

import base64
import time
from contextlib import suppress
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vade_mecum.agent.orchestrator import LegalGraphRAGAgent
from vade_mecum.agent.tools import LegalAgentToolkit
from vade_mecum.catalog import CATALOGO_NORMAS, buscar_norma_por_codigo, listar_normas
from vade_mecum.graph.store import GraphStore, InMemoryGraphStore, Neo4jGraphStore
from vade_mecum.graph.taxonomy import get_taxonomy_payload, resolve_category
from vade_mecum.graph.updater import VadeMecumUpdater
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.fetcher import (
    PlanaltoFetcher,
    _decode_planalto_bytes,
    sumulas_oficiais_seed,
)
from vade_mecum.ingestion.parser import parse_norma_html, parse_norma_text
from vade_mecum.ingestion.sumulas import SumulasConnector, parse_sumulas_content
from vade_mecum.models import EdicaoVadeMecum, NormaParseada
from vade_mecum.saas.asaas import AsaasAPIError, AsaasClient
from vade_mecum.saas.auth import (
    create_jwt,
    decode_jwt,
    hash_password,
    verify_google_id_token,
    verify_password,
)
from vade_mecum.saas.database import PLANOS, SaaSDatabase
from vade_mecum.search.embeddings import BaseEmbedder, GeminiEmbedder, LocalHashEmbedder
from vade_mecum.search.hybrid import HybridLegalRetriever
from vade_mecum.web.admin_config import (
    AdminConfigPublic,
    AdminConfigUpdate,
    RuntimeConfigManager,
)
from vade_mecum.web.help_assistant import HelpRateLimiter, ManualHelpAssistant
from vade_mecum.web.jobs import IngestJobManager
from vade_mecum.web.manual_data import get_manual_chapters

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE_NAME = "vm_session"
_NORMAS_BY_URN = {n.urn_lex: n for n in CATALOGO_NORMAS}


# === Modelos de Request/Response da API ===


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    edicao: str = "live"
    norma_codigo: str | None = None
    top_k: int = Field(default=8, ge=1, le=20)
    incluir_revogados: bool = False
    graph_depth: int = Field(default=1, ge=1, le=2)


class AskRequest(BaseModel):
    pergunta: str = Field(..., min_length=2)
    edicao: str = "live"


class DiffRequest(BaseModel):
    urn_fragmento: str
    edicao_a: str
    edicao_b: str


class IngestRequest(BaseModel):
    edicao: str = "v2026.2"
    descricao: str = "Ingestão via Painel Administrativo (Fontes Oficiais Abertas)"
    codigos: list[str] = Field(default_factory=lambda: ["CF88", "CTN", "EC132", "LC214", "LC227"])
    anterior: str | None = None
    force_refresh: bool = False
    skip_embeddings: bool = False


class ImportSumulasRequest(BaseModel):
    tribunal: Literal["STF", "STJ", "ALL"] = "ALL"
    incluir_vinculantes: bool = True
    incluir_comuns: bool = True
    max_pages_stj: int = Field(default=5, ge=1, le=15)
    fallback_seed: bool = True


class UploadNormaRequest(BaseModel):
    codigo_norma: str = Field(..., min_length=2)
    edicao: str = Field(default="v2027.1-fev", min_length=1)
    anterior: str | None = None
    descricao: str = "Upload manual via Painel Administrativo (fonte oficial salva)"
    filename: str = "norma.html"
    content_base64: str | None = None
    content_text: str | None = None
    skip_embeddings: bool = False


class UploadSumulasRequest(BaseModel):
    tribunal: Literal["STF", "STJ"] = "STF"
    vinculante: bool = False
    filename: str = "sumulas.txt"
    content_base64: str | None = None
    content_text: str | None = None


class RegisterRequest(BaseModel):
    nome: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=180)
    password: str = Field(..., min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=180)
    password: str = Field(..., min_length=1, max_length=128)


class GoogleAuthRequest(BaseModel):
    credential: str = Field(..., min_length=20)


class CheckoutRequest(BaseModel):
    plan_tier: Literal["pro", "premium"]
    cpf_cnpj: str = ""
    billing_type: Literal["UNDEFINED", "PIX", "BOLETO", "CREDIT_CARD"] = "UNDEFINED"


class AdminUserUpdateRequest(BaseModel):
    plan_tier: Literal["free", "pro", "premium"] | None = None
    role: Literal["user", "admin"] | None = None
    is_active: bool | None = None


class HelpHistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=1500)


class HelpAskRequest(BaseModel):
    pergunta: str = Field(..., min_length=2, max_length=600)
    historico: list[HelpHistoryTurn] = Field(default_factory=list, max_length=10)


class AppStateContainer:
    """Gerencia ciclo de vida do GraphStore e Embedder com recarga dinâmica via Admin."""

    def __init__(
        self,
        config_manager: RuntimeConfigManager,
        store_override: GraphStore | None = None,
        embedder_override: BaseEmbedder | None = None,
    ) -> None:
        self.config_manager = config_manager
        self._store_override = store_override
        self._embedder_override = embedder_override
        self._memory_store = InMemoryGraphStore()
        self._neo4j_store: Neo4jGraphStore | None = None
        self._active_neo4j_sig: tuple[str, str, str, str] | None = None

    def get_store(self) -> tuple[GraphStore, str]:
        if self._store_override is not None:
            return self._store_override, "custom"

        settings, backend = self.config_manager.load_settings()
        if backend == "memory":
            return self._memory_store, "memory"

        sig = (
            settings.neo4j_uri,
            settings.neo4j_user,
            settings.neo4j_password,
            settings.neo4j_database,
        )
        if self._neo4j_store is None or self._active_neo4j_sig != sig:
            if self._neo4j_store is not None:
                with suppress(Exception):
                    self._neo4j_store.close()
            self._neo4j_store = Neo4jGraphStore(
                uri=settings.neo4j_uri,
                user=settings.neo4j_user,
                password=settings.neo4j_password,
                database=settings.neo4j_database,
            )
            self._active_neo4j_sig = sig
        return self._neo4j_store, "neo4j"

    def get_embedder(self, allow_local_fallback: bool = True) -> BaseEmbedder | None:
        if self._embedder_override is not None:
            return self._embedder_override

        settings, backend = self.config_manager.load_settings()
        if settings.gemini_api_key.strip():
            return GeminiEmbedder(
                api_key=settings.gemini_api_key.strip(),
                model=settings.gemini_embedding_model,
                output_dimensionality=settings.gemini_embedding_dim,
            )
        if allow_local_fallback and backend == "memory":
            return LocalHashEmbedder(output_dimensionality=256)
        return None

    def load_demo_dataset(self) -> dict[str, Any]:
        """Popula duas edições de demonstração (v2026.2 e v2027.1-fev) para exploração imediata."""
        store, backend = self.get_store()
        embedder = self.get_embedder(allow_local_fallback=True)
        settings, _ = self.config_manager.load_settings()

        if backend == "neo4j":
            dim = embedder.dimensions if embedder else settings.gemini_embedding_dim
            store.init_schema(embedding_dim=dim)

        cf = buscar_norma_por_codigo("CF88")
        ctn = buscar_norma_por_codigo("CTN")
        lc214 = buscar_norma_por_codigo("LC214")
        lc227 = buscar_norma_por_codigo("LC227")
        assert cf and ctn and lc214 and lc227

        cf_2026 = parse_norma_text(
            cf,
            """
            TÍTULO VI
            DA TRIBUTAÇÃO E DO ORÇAMENTO
            CAPÍTULO I
            DO SISTEMA TRIBUTÁRIO NACIONAL
            Art. 150. Sem prejuízo de outras garantias asseguradas ao contribuinte, é vedado à União, aos Estados, ao Distrito Federal e aos Municípios exigir ou aumentar tributo sem lei que o estabeleça.
            Art. 156-A. Lei complementar instituirá imposto sobre bens e serviços (IBS) de competência compartilhada entre Estados, Distrito Federal e Municípios. (Incluído pela Emenda Constitucional nº 132, de 2023)
            § 1º O imposto previsto no caput será informado pelo princípio da neutralidade e terá legislação única e uniforme em todo o território nacional.
            I - incidirá sobre operações com bens materiais ou imateriais, inclusive direitos, ou com serviços;
            VIII - será não cumulativo, compensando-se o imposto devido pelo contribuinte com o montante cobrado sobre todas as operações nas quais seja adquirente de bem material ou imaterial ou de serviço.
            Art. 156-B. Os Estados, o Distrito Federal e os Municípios exercerão de forma integrada, exclusivamente por meio do Comitê Gestor do Imposto sobre Bens e Serviços, as competências administrativas relativas ao imposto de que trata o art. 156-A. (Incluído pela Emenda Constitucional nº 132, de 2023)
            """,
        )
        ctn_2026 = parse_norma_text(
            ctn,
            """
            LIVRO SEGUNDO
            NORMAS GERAIS DE DIREITO TRIBUTÁRIO
            Art. 142. Compete privativamente à autoridade administrativa constituir o crédito tributário pelo lançamento.
            Art. 151. Suspendem a exigibilidade do crédito tributário a moratória, o depósito do seu montante integral, as reclamações e os recursos administrativos, a concessão de medida liminar e o parcelamento.
            Art. 173. O direito de a Fazenda Pública constituir o crédito tributário extingue-se após 5 (cinco) anos, contados do primeiro dia do exercício seguinte àquele em que o lançamento poderia ter sido efetuado.
            Art. 174. A ação para a cobrança do crédito tributário prescreve em cinco anos, contados da data da sua constituição definitiva.
            """,
        )
        lc214_2026 = parse_norma_text(
            lc214,
            """
            LIVRO I
            DO IMPOSTO SOBRE BENS E SERVIÇOS (IBS) E DA CONTRIBUIÇÃO SOCIAL SOBRE BENS E SERVIÇOS (CBS)
            Art. 1º Ficam instituídos o Imposto sobre Bens e Serviços (IBS), de competência compartilhada entre Estados, Distrito Federal e Municípios, e a Contribuição Social sobre Bens e Serviços (CBS), de competência da União, nos termos do art. 156-A da Constituição Federal.
            Art. 4º O IBS e a CBS incidem sobre operações onerosas com bens ou com serviços, observado o princípio da não cumulatividade plena e o recolhimento no destino.
            Art. 47. O sujeito passivo poderá apropriar créditos do IBS e da CBS quando ocorrer a extinção dos débitos relativos às operações em que seja adquirente, inclusive via split payment.
            """,
        )

        for n in (cf_2026, ctn_2026, lc214_2026):
            n.remissoes = extrair_remissoes(n.dispositivos, n.spec)

        updater = VadeMecumUpdater(store=store, embedder=embedder)
        rep1 = updater.apply_edition(
            edicao=EdicaoVadeMecum(
                id_edicao="v2026.2",
                descricao="Vade Mecum 2026.2 — Base Tributária e LC 214/2025",
                data_corte=date(2026, 8, 1),
            ),
            normas=[cf_2026, ctn_2026, lc214_2026],
            sumulas=sumulas_oficiais_seed(),
        )

        # Segunda edição (v2027.1-fev): acrescenta LC 227/2026 (CGIBS/ITCMD) e altera Art. 47 da LC 214
        lc214_2027 = parse_norma_text(
            lc214,
            """
            LIVRO I
            DO IMPOSTO SOBRE BENS E SERVIÇOS (IBS) E DA CONTRIBUIÇÃO SOCIAL SOBRE BENS E SERVIÇOS (CBS)
            Art. 1º Ficam instituídos o Imposto sobre Bens e Serviços (IBS), de competência compartilhada entre Estados, Distrito Federal e Municípios, e a Contribuição Social sobre Bens e Serviços (CBS), de competência da União, nos termos do art. 156-A da Constituição Federal.
            Art. 4º O IBS e a CBS incidem sobre operações onerosas com bens ou com serviços, observado o princípio da não cumulatividade plena e o recolhimento no destino.
            Art. 47. O sujeito passivo poderá apropriar créditos do IBS e da CBS mediante liquidação financeira (split payment) ou pagamento efetivo, observadas as normas de compensação editadas pelo Comitê Gestor do IBS na Lei Complementar nº 227, de 2026. (Redação dada pela Lei Complementar nº 227, de 2026)
            """,
        )
        lc227_2027 = parse_norma_text(
            lc227,
            """
            TÍTULO I
            DO COMITÊ GESTOR DO IMPOSTO SOBRE BENS E SERVIÇOS (CGIBS)
            Art. 1º Fica instituído o Comitê Gestor do Imposto sobre Bens e Serviços (CGIBS), entidade pública sob regime especial dotada de independência técnica, administrativa, orçamentária e financeira, nos termos do art. 156-B da Constituição Federal.
            Art. 2º Compete ao CGIBS editar regulamento único do IBS, gerir a arrecadação centralizada, efetuar a distribuição do produto da arrecadação aos entes federativos e julgar o processo administrativo tributário do IBS, observada a Lei Complementar nº 214, de 2025.
            Art. 140. O Imposto sobre Transmissão Causa Mortis e Doação (ITCMD) será progressivo em razão do valor do quinhão, do legado ou da doação, nos termos da Constituição Federal.
            """,
        )
        for n in (cf_2026, ctn_2026, lc214_2027, lc227_2027):
            n.remissoes = extrair_remissoes(n.dispositivos, n.spec)

        rep2 = updater.apply_edition(
            edicao=EdicaoVadeMecum(
                id_edicao="v2027.1-fev",
                descricao="Vade Mecum 2027.1 — Inclui LC 227/2026 (CGIBS, PAT do IBS e ITCMD)",
                data_corte=date(2027, 2, 1),
            ),
            normas=[cf_2026, ctn_2026, lc214_2027, lc227_2027],
            previous_edition_id="v2026.2",
        )
        return {
            "backend": backend,
            "edicao_1": rep1.model_dump(),
            "edicao_2": rep2.model_dump(),
        }


def create_app(
    env_path: Path | None = None,
    store_override: GraphStore | None = None,
    embedder_override: BaseEmbedder | None = None,
    db_path_override: Path | None = None,
    require_auth: bool | None = None,
) -> FastAPI:
    """Factory da aplicação FastAPI (facilita testes isolados e deploy em subcaminho ou raiz)."""
    config_manager = RuntimeConfigManager(env_path=env_path)
    initial_settings, _ = config_manager.load_settings()

    # Em testes com store_override sem require_auth explícito, mantém retrocompatibilidade sem login obrigatório
    effective_require_auth = (
        require_auth
        if require_auth is not None
        else (False if store_override is not None else initial_settings.require_auth)
    )

    saas_db_path = db_path_override or (initial_settings.data_dir / "vademecum_saas.db")
    saas_db = SaaSDatabase(saas_db_path)
    saas_db.enforce_exclusive_admin(initial_settings.admin_email)

    app = FastAPI(
        title="Vade Mecum Pro — Legal GraphRAG",
        description="SaaS de Pesquisa Jurídica por Grafo de Conhecimento (Neo4j + Gemini + Asaas).",
        version="0.3.0",
        root_path=initial_settings.root_path,
    )

    job_manager = IngestJobManager()
    help_rate_limiter = HelpRateLimiter(max_requests=20, window_seconds=3600)
    state = AppStateContainer(
        config_manager=config_manager,
        store_override=store_override,
        embedder_override=embedder_override,
    )

    def _extract_token(request: Request) -> str | None:
        auth_hdr = request.headers.get("authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            return auth_hdr[7:].strip()
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
        return cookie_tok.strip() if cookie_tok else None

    def _get_current_user(request: Request) -> tuple[dict[str, Any] | None, str | None]:
        tok = _extract_token(request)
        if not tok:
            return None, None
        settings, _ = config_manager.load_settings()
        payload = decode_jwt(tok, settings.jwt_secret)
        if not payload:
            return None, None
        jti = str(payload.get("jti") or "")
        if not jti or not saas_db.is_session_valid(jti):
            return None, None
        user = saas_db.get_user_by_id(str(payload.get("sub") or ""))
        if not user or not user.get("is_active"):
            return None, None
        return user, jti

    def _is_exclusive_admin(user: dict[str, Any] | None) -> bool:
        if not user or not user.get("is_active"):
            return False
        settings, _ = config_manager.load_settings()
        return (
            user.get("role") == "admin"
            and str(user.get("email") or "").strip().lower()
            == settings.admin_email.strip().lower()
        )

    def _public_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": user["id"],
            "email": user["email"],
            "nome": user["nome"],
            "role": user["role"],
            "is_admin": _is_exclusive_admin(user),
            "plan_tier": user["plan_tier"],
            "is_active": bool(user["is_active"]),
            "created_at": user["created_at"],
        }

    def _issue_session_response(
        response: Response, user: dict[str, Any], request: Request
    ) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        token, jti, exp = create_jwt(
            user_id=user["id"],
            email=user["email"],
            role=user["role"],
            secret=settings.jwt_secret,
        )
        saas_db.register_session(
            user_id=user["id"],
            jti=jti,
            expires_at=exp,
            plan_tier=user["plan_tier"],
            user_agent=request.headers.get("user-agent", ""),
        )
        is_https = (
            request.headers.get("x-forwarded-proto") == "https"
            or request.url.scheme == "https"
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https,
            max_age=7 * 24 * 3600,
            path="/",
        )
        return {
            "user": _public_user(user),
            "quota": saas_db.get_quota_status(user),
            "token": token,
        }

    @app.middleware("http")
    async def admin_role_guard(request: Request, call_next: Any) -> Any:
        raw_path = str(request.scope.get("path") or request.url.path or "")
        root_prefix = (initial_settings.root_path or "").rstrip("/")
        is_admin_path = (
            raw_path == "/api/admin"
            or raw_path.startswith("/api/admin/")
            or (
                bool(root_prefix)
                and (
                    raw_path == f"{root_prefix}/api/admin"
                    or raw_path.startswith(f"{root_prefix}/api/admin/")
                )
            )
        )
        if effective_require_auth and is_admin_path:
            user, _ = _get_current_user(request)
            if not user:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Autenticação necessária para acessar o Painel Administrativo."},
                )
            if not _is_exclusive_admin(user):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Acesso exclusivo ao administrador do sistema."},
                )
        return await call_next(request)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon() -> FileResponse:
        ico = STATIC_DIR / "favicon.ico"
        if ico.exists():
            return FileResponse(ico, media_type="image/x-icon")
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    @app.get("/", include_in_schema=False)
    def serve_landing() -> FileResponse:
        landing = STATIC_DIR / "landing.html"
        return FileResponse(landing if landing.exists() else STATIC_DIR / "index.html")

    @app.get("/app", include_in_schema=False)
    @app.get("/entrar", include_in_schema=False)
    @app.get("/cadastro", include_in_schema=False)
    @app.get("/admin", include_in_schema=False)
    def serve_app() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/plans")
    def api_plans() -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        return {
            "planos": [
                {
                    "tier": p.tier,
                    "nome": p.nome,
                    "preco_brl": p.preco_brl,
                    "limite_diario": p.limite_diario,
                    "limite_mensal": p.limite_mensal,
                    "descricao": p.descricao,
                }
                for p in PLANOS.values()
            ],
            "google_oauth_enabled": bool(settings.google_client_id.strip()),
            "google_client_id": settings.google_client_id.strip(),
            "asaas_enabled": bool(settings.asaas_api_key.strip()),
            "require_auth": effective_require_auth,
        }

    @app.get("/api/graph/taxonomy")
    def api_graph_taxonomy() -> dict[str, Any]:
        return get_taxonomy_payload()

    # === MANUAL OFICIAL & ASSISTENTE DE AJUDA (GEMINI API) ===

    @app.get("/api/manual")
    def api_manual(request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        include_admin = _is_exclusive_admin(user) or (not effective_require_auth)
        chapters = get_manual_chapters(is_admin=include_admin)
        return {
            "total": len(chapters),
            "includes_admin_guide": include_admin,
            "chapters": chapters,
        }

    @app.post("/api/help/ask")
    def api_help_ask(req: HelpAskRequest, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        include_admin = _is_exclusive_admin(user) or (not effective_require_auth)

        fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        client_ip = fwd or (request.client.host if request.client else "local")
        rate_key = f"u:{user['id']}" if user else f"ip:{client_ip}"
        allowed, remaining = help_rate_limiter.check_and_record(rate_key)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Limite de perguntas ao Assistente do Manual atingido nesta hora. Consulte a aba Manual de Uso ou aguarde alguns minutos.",
            )

        settings, _ = config_manager.load_settings()
        assistant = ManualHelpAssistant(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
        result = assistant.answer(
            req.pergunta,
            history=[t.model_dump() for t in req.historico],
            is_admin=include_admin,
        )
        result["rate_remaining"] = remaining
        return result

    # === AUTENTICAÇÃO MULTI-USUÁRIO (E-MAIL/SENHA + GOOGLE OAUTH) ===

    @app.post("/api/auth/register")
    def auth_register(req: RegisterRequest, request: Request, response: Response) -> dict[str, Any]:
        if "@" not in req.email or "." not in req.email.split("@")[-1]:
            raise HTTPException(status_code=400, detail="Informe um endereço de e-mail válido.")
        if saas_db.get_user_by_email(req.email):
            raise HTTPException(status_code=409, detail="Já existe uma conta cadastrada com este e-mail.")
        settings, _ = config_manager.load_settings()
        user = saas_db.create_user(
            email=req.email,
            nome=req.nome,
            password_hash=hash_password(req.password),
            plan_tier="free",
            admin_email=settings.admin_email,
        )
        return _issue_session_response(response, user, request)

    @app.post("/api/auth/login")
    def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        saas_db.enforce_exclusive_admin(settings.admin_email)
        user = saas_db.get_user_by_email(req.email)
        if not user or not verify_password(req.password, user.get("password_hash")):
            raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
        if not user.get("is_active"):
            raise HTTPException(status_code=403, detail="Conta desativada pelo administrador.")
        return _issue_session_response(response, user, request)

    @app.post("/api/auth/google")
    def auth_google(req: GoogleAuthRequest, request: Request, response: Response) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        try:
            ginfo = verify_google_id_token(req.credential, settings.google_client_id)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Falha na autenticação Google: {exc}") from exc

        user = saas_db.get_user_by_google_sub(ginfo["sub"])
        if not user:
            existing_by_email = saas_db.get_user_by_email(ginfo["email"])
            if existing_by_email:
                saas_db.link_google_sub(existing_by_email["id"], ginfo["sub"])
                user = saas_db.get_user_by_id(existing_by_email["id"])
            else:
                user = saas_db.create_user(
                    email=ginfo["email"],
                    nome=ginfo["nome"],
                    google_sub=ginfo["sub"],
                    plan_tier="free",
                    admin_email=settings.admin_email,
                )
        saas_db.enforce_exclusive_admin(settings.admin_email)
        if user:
            user = saas_db.get_user_by_id(user["id"])
        if not user or not user.get("is_active"):
            raise HTTPException(status_code=403, detail="Conta desativada pelo administrador.")
        return _issue_session_response(response, user, request)

    @app.post("/api/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        _, jti = _get_current_user(request)
        if jti:
            saas_db.revoke_session(jti)
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        user, _ = _get_current_user(request)
        if not user:
            return {
                "authenticated": False,
                "require_auth": effective_require_auth,
                "google_client_id": settings.google_client_id.strip(),
                "asaas_enabled": bool(settings.asaas_api_key.strip()),
                "user": None,
                "quota": None,
            }
        return {
            "authenticated": True,
            "require_auth": effective_require_auth,
            "google_client_id": settings.google_client_id.strip(),
            "asaas_enabled": bool(settings.asaas_api_key.strip()),
            "user": _public_user(user),
            "quota": saas_db.get_quota_status(user),
            "subscriptions": saas_db.get_user_subscriptions(user["id"]),
        }

    @app.get("/api/chats")
    def api_user_chats(
        request: Request, limit: int = 50, q: str = "", summary: bool = False
    ) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Faça login para ver seu histórico de consultas.")
        return {
            "chats": saas_db.list_user_chats(
                user["id"],
                limit=max(1, min(limit, 100)),
                q=q,
                include_payload=not summary,
            )
        }

    @app.get("/api/chats/{chat_id}")
    def api_get_user_chat(chat_id: str, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Faça login para reabrir consultas salvas.")
        chat = saas_db.get_user_chat(user["id"], chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="Consulta não encontrada no seu histórico.")
        return chat

    @app.delete("/api/chats/{chat_id}")
    def api_delete_user_chat(chat_id: str, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Autenticação necessária.")
        deleted = saas_db.delete_user_chat(user["id"], chat_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Consulta não encontrada.")
        return {"ok": True, "deleted_id": chat_id}

    @app.get("/api/searches")
    def api_user_searches(request: Request, limit: int = 50, q: str = "") -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Faça login para ver seu histórico de buscas.")
        return {
            "searches": saas_db.list_user_searches(
                user["id"], limit=max(1, min(limit, 100)), q=q
            )
        }

    @app.get("/api/searches/{search_id}")
    def api_get_user_search(search_id: str, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Faça login para reabrir buscas salvas.")
        entry = saas_db.get_user_search(user["id"], search_id)
        if not entry:
            raise HTTPException(status_code=404, detail="Busca não encontrada no seu histórico.")
        return entry

    @app.delete("/api/searches/{search_id}")
    def api_delete_user_search(search_id: str, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Autenticação necessária.")
        deleted = saas_db.delete_user_search(user["id"], search_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Busca não encontrada.")
        return {"ok": True, "deleted_id": search_id}

    # === COBRANÇA ASAAS (PIX + CARTÃO + ASSINATURAS) ===

    @app.post("/api/billing/checkout")
    def billing_checkout(req: CheckoutRequest, request: Request) -> dict[str, Any]:
        user, _ = _get_current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Faça login para assinar um plano.")
        settings, _ = config_manager.load_settings()
        if not settings.asaas_api_key.strip():
            raise HTTPException(
                status_code=400,
                detail="Gateway Asaas ainda não configurado. Solicite ao administrador ou configure ASAAS_API_KEY no Painel Admin.",
            )
        try:
            asaas = AsaasClient(api_key=settings.asaas_api_key, env=settings.asaas_env)
            cust_id = asaas.ensure_customer(
                nome=user["nome"],
                email=user["email"],
                cpf_cnpj=req.cpf_cnpj,
                existing_customer_id=user.get("asaas_customer_id"),
            )
            if cust_id != user.get("asaas_customer_id"):
                saas_db.set_asaas_customer_id(user["id"], cust_id)
            sub = asaas.create_monthly_subscription(
                customer_id=cust_id,
                plan_tier=req.plan_tier,
                user_id=user["id"],
                billing_type=req.billing_type,
            )
            saas_db.create_or_update_subscription(
                user_id=user["id"],
                external_id=sub["subscription_id"],
                plan_tier=req.plan_tier,
                status="pending",
                invoice_url=sub["invoice_url"],
            )
            return sub
        except AsaasAPIError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Erro ao gerar assinatura no Asaas: {exc}") from exc

    @app.post("/api/webhooks/asaas")
    async def asaas_webhook(request: Request) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        expected_token = settings.asaas_webhook_token.strip()
        if expected_token:
            received = (request.headers.get("asaas-access-token") or "").strip()
            if received != expected_token:
                raise HTTPException(status_code=401, detail="Token de webhook Asaas inválido.")

        payload = await request.json()
        event = str(payload.get("event") or "").upper()
        payment = payload.get("payment") or {}
        subscription = payload.get("subscription") or {}

        ext_sub_id = str(payment.get("subscription") or subscription.get("id") or "")
        ext_ref = str(payment.get("externalReference") or subscription.get("externalReference") or "")

        user_id: str | None = None
        plan_tier: str | None = None
        if ext_ref.startswith("vm:"):
            parts = ext_ref.split(":")
            if len(parts) >= 3:
                user_id, plan_tier = parts[1], parts[2]

        if not user_id and ext_sub_id:
            existing = saas_db.find_subscription_by_external_id(ext_sub_id)
            if existing:
                user_id = existing["user_id"]
                plan_tier = existing["plan_tier"]

        if not user_id or not plan_tier:
            return {"ok": True, "ignored": True, "event": event}

        if event in {"PAYMENT_CONFIRMED", "PAYMENT_RECEIVED"}:
            saas_db.create_or_update_subscription(
                user_id=user_id,
                external_id=ext_sub_id or ext_ref,
                plan_tier=plan_tier,
                status="active",
                invoice_url=str(payment.get("invoiceUrl") or ""),
            )
            return {"ok": True, "activated_plan": plan_tier, "user_id": user_id}

        if event in {"PAYMENT_OVERDUE", "SUBSCRIPTION_DELETED", "SUBSCRIPTION_INACTIVATED"}:
            saas_db.create_or_update_subscription(
                user_id=user_id,
                external_id=ext_sub_id or ext_ref,
                plan_tier=plan_tier,
                status="canceled" if "DELETED" in event or "INACTIVATED" in event else "overdue",
            )
            return {"ok": True, "downgraded_to": "free", "user_id": user_id}

        return {"ok": True, "event": event}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        cfg = config_manager.get_public_config()
        edicoes: list[dict[str, Any]] = []
        store_ok = True
        store_error = ""
        try:
            store, backend = state.get_store()
            edicoes = store.list_edicoes()
        except Exception as exc:  # noqa: BLE001
            backend = cfg.storage_backend
            store_ok = False
            store_error = str(exc)

        return {
            "status": "ok" if store_ok else "degraded",
            "storage_backend": backend,
            "store_connected": store_ok,
            "store_error": store_error,
            "gemini_configured": cfg.gemini_api_key_configured,
            "gemini_model": cfg.gemini_model,
            "edicoes_count": len(edicoes),
            "edicoes": edicoes,
        }

    @app.get("/api/catalog")
    def api_catalog(categoria: str | None = None) -> dict[str, Any]:
        cats = [c.strip() for c in categoria.split(",")] if categoria else None
        normas = listar_normas(cats)
        return {"total": len(normas), "normas": [n.model_dump(mode="json") for n in normas]}

    @app.get("/api/editions")
    def api_editions() -> dict[str, Any]:
        try:
            store, _ = state.get_store()
            return {"edicoes": store.list_edicoes()}
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Erro ao consultar grafo: {exc}") from exc

    @app.post("/api/search")
    def api_search(req: SearchRequest, request: Request) -> dict[str, Any]:
        try:
            store, _ = state.get_store()
            embedder = state.get_embedder(allow_local_fallback=True)
            retriever = HybridLegalRetriever(store=store, embedder=embedder)
            analysis, hits = retriever.search(
                query=req.query,
                edicao_id=req.edicao,
                top_k=req.top_k,
                norma_codigo=req.norma_codigo or None,
                include_revoked=req.incluir_revogados,
                expand_graph=True,
                graph_depth=req.graph_depth,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Falha na busca híbrida: {exc}") from exc

        result_payload = {
            "intent": analysis.intent,
            "weights": {
                "lexical": analysis.lexical_weight,
                "semantic": analysis.semantic_weight,
            },
            "detected_norma": analysis.detected_norma.codigo if analysis.detected_norma else None,
            "total": len(hits),
            "hits": [h.model_dump(mode="json") for h in hits],
        }
        user, _ = _get_current_user(request)
        if user:
            result_payload["search_id"] = saas_db.save_search_entry(
                user_id=user["id"],
                query=req.query,
                edicao=req.edicao,
                norma_codigo=req.norma_codigo,
                incluir_revogados=req.incluir_revogados,
                resultado=result_payload,
            )
        return result_payload

    @app.get("/api/graph/subgraph")
    def api_subgraph(urn: str, edicao: str = "live", depth: int = 1) -> dict[str, Any]:
        """Retorna nós e arestas estruturados para renderização visual do grafo na UI."""
        try:
            store, _ = state.get_store()
            retriever = HybridLegalRetriever(store=store)
            resolved = retriever.resolve_edicao(edicao)
            center = store.get_dispositivo(urn, resolved)
            if not center:
                raise HTTPException(status_code=404, detail="Dispositivo não encontrado na edição.")
            ctx = store.expand_context(urn, resolved, depth=max(1, min(depth, 2)))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, str]] = []

        nodes[urn] = {
            "id": urn,
            "label": f"{center['norma_codigo']} {center['rotulo']}",
            "group": "center",
            "category": resolve_category(center["norma_codigo"]),
            "norma_codigo": center["norma_codigo"],
            "status": center["status"],
            "snippet": center["texto_integral"][:220],
        }

        for p in ctx.get("pais", []):
            pid = p["urn"]
            nodes.setdefault(
                pid,
                {
                    "id": pid,
                    "label": p["rotulo"],
                    "group": "parent",
                    "category": resolve_category(center["norma_codigo"]),
                    "norma_codigo": center["norma_codigo"],
                    "status": "VIGENTE",
                    "snippet": p["texto"][:200],
                },
            )
            edges.append({"source": pid, "target": urn, "label": "PAI_DE"})

        for r in ctx.get("remissoes", []):
            rid = r["destino_urn"]
            base_r = rid.split("!")[0]
            spec_r = _NORMAS_BY_URN.get(base_r)
            rcod = spec_r.codigo if spec_r else ""
            nodes.setdefault(
                rid,
                {
                    "id": rid,
                    "label": r["rotulo"],
                    "group": "norma" if "!" not in rid else "remissao",
                    "category": resolve_category(rcod),
                    "norma_codigo": rcod,
                    "status": r.get("status", "VIGENTE"),
                    "snippet": r.get("texto", "")[:200],
                },
            )
            edges.append(
                {"source": urn, "target": rid, "label": "REMITE_A" if "!" in rid else "CITA"}
            )

        for s in ctx.get("sumulas", []):
            sid = s["id_sumula"]
            nodes.setdefault(
                sid,
                {
                    "id": sid,
                    "label": sid,
                    "group": "sumula",
                    "category": "sumula",
                    "norma_codigo": s.get("tribunal", "STF"),
                    "status": s.get("status", "ATIVA"),
                    "snippet": s.get("enunciado", "")[:220],
                },
            )
            edges.append({"source": sid, "target": urn, "label": "INTERPRETA"})

        return {
            "edicao": resolved,
            "nodes": list(nodes.values()),
            "edges": edges,
            "taxonomy": get_taxonomy_payload(),
        }

    @app.post("/api/diff")
    def api_diff(req: DiffRequest) -> dict[str, Any]:
        try:
            store, _ = state.get_store()
            retriever = HybridLegalRetriever(store=store)
            toolkit = LegalAgentToolkit(store=store, retriever=retriever)
            return toolkit.comparar_versoes_dispositivo(
                req.urn_fragmento, req.edicao_a, req.edicao_b
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/ask")
    def api_ask(req: AskRequest, request: Request) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        user, _ = _get_current_user(request)
        if effective_require_auth and not user:
            raise HTTPException(
                status_code=401,
                detail="Crie sua conta gratuita (2 consultas/dia) ou faça login para consultar o Agente GraphRAG.",
            )
        if not settings.gemini_api_key.strip():
            raise HTTPException(
                status_code=400,
                detail="GEMINI_API_KEY não configurada. Acesse o Painel Administrativo para cadastrá-la.",
            )

        quota_info: dict[str, Any] | None = None
        if user:
            quota_preview = saas_db.get_quota_status(user)
            if not quota_preview["allowed"]:
                raise HTTPException(
                    status_code=402,
                    detail={
                        "message": quota_preview["reason"],
                        "upgrade_required": True,
                        "quota": quota_preview,
                    },
                )

        try:
            store, _ = state.get_store()
            embedder = state.get_embedder(allow_local_fallback=True)
            retriever = HybridLegalRetriever(store=store, embedder=embedder)
            toolkit = LegalAgentToolkit(store=store, retriever=retriever, default_edition=req.edicao)
            agent = LegalGraphRAGAgent(
                toolkit=toolkit,
                api_key=settings.gemini_api_key.strip(),
                model=settings.gemini_model,
            )
            resp = agent.ask(req.pergunta, edicao=req.edicao)
            payload = resp.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Erro no agente Gemini: {exc}") from exc

        if user:
            quota_info = saas_db.check_and_record_ask(user, req.edicao, req.pergunta)
            chat_id = saas_db.save_chat_entry(user["id"], req.edicao, req.pergunta, payload)
            payload["quota"] = quota_info
            payload["chat_id"] = chat_id
        return payload

    # === Painel Administrativo ===

    @app.get("/api/admin/users")
    def admin_list_users() -> dict[str, Any]:
        return {"users": saas_db.list_users_with_usage()}

    @app.patch("/api/admin/users/{user_id}")
    def admin_update_user(user_id: str, req: AdminUserUpdateRequest) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        try:
            updated = saas_db.update_user_admin(
                user_id,
                plan_tier=req.plan_tier,
                role=req.role,
                is_active=req.is_active,
                admin_email=settings.admin_email,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        return {"user": _public_user(updated), "quota": saas_db.get_quota_status(updated)}

    @app.get("/api/admin/config", response_model=AdminConfigPublic)
    def admin_get_config() -> AdminConfigPublic:
        return config_manager.get_public_config()

    @app.put("/api/admin/config", response_model=AdminConfigPublic)
    def admin_update_config(payload: AdminConfigUpdate) -> AdminConfigPublic:
        return config_manager.update_config(payload)

    @app.post("/api/admin/test-connections")
    def admin_test_connections() -> dict[str, Any]:
        settings, backend = config_manager.load_settings()
        report: dict[str, Any] = {
            "storage_backend": backend,
            "neo4j": {"ok": False, "detail": ""},
            "gemini": {"ok": False, "detail": ""},
        }

        # Teste Neo4j / Store
        t0 = time.perf_counter()
        try:
            store, active_backend = state.get_store()
            eds = store.list_edicoes()
            ms = round((time.perf_counter() - t0) * 1000, 1)
            report["neo4j"] = {
                "ok": True,
                "detail": f"Conectado ({active_backend}) — {len(eds)} edições encontradas ({ms} ms).",
            }
        except Exception as exc:  # noqa: BLE001
            report["neo4j"] = {"ok": False, "detail": str(exc)}

        # Teste Gemini API
        if not settings.gemini_api_key.strip():
            report["gemini"] = {"ok": False, "detail": "GEMINI_API_KEY não configurada."}
        else:
            t1 = time.perf_counter()
            try:
                emb = GeminiEmbedder(
                    api_key=settings.gemini_api_key.strip(),
                    model=settings.gemini_embedding_model,
                    output_dimensionality=settings.gemini_embedding_dim,
                )
                vec = emb.embed_query("teste de conectividade jurídica")
                ms = round((time.perf_counter() - t1) * 1000, 1)
                report["gemini"] = {
                    "ok": True,
                    "detail": (
                        f"Gemini API ativa ({settings.gemini_embedding_model}, "
                        f"{len(vec)}d, {ms} ms)."
                    ),
                }
            except Exception as exc:  # noqa: BLE001
                report["gemini"] = {"ok": False, "detail": str(exc)}

        return report

    @app.post("/api/admin/init-db")
    def admin_init_db() -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        try:
            store, backend = state.get_store()
            store.init_schema(embedding_dim=settings.gemini_embedding_dim)
            return {
                "ok": True,
                "backend": backend,
                "embedding_dim": settings.gemini_embedding_dim,
            }
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/admin/load-demo")
    def admin_load_demo() -> dict[str, Any]:
        try:
            return state.load_demo_dataset()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/admin/ingest/jobs", status_code=202)
    def admin_start_ingest_job(req: IngestRequest) -> dict[str, Any]:
        """Inicia um job assíncrono de ingestão incremental com acompanhamento de progresso."""
        settings, _ = config_manager.load_settings()
        fetcher = PlanaltoFetcher(cache_dir=settings.data_dir, timeout=settings.http_timeout_seconds)
        store, _ = state.get_store()
        embedder = None if req.skip_embeddings else state.get_embedder(allow_local_fallback=True)
        try:
            return job_manager.start_batch_job(
                edicao=req.edicao,
                anterior=req.anterior,
                descricao=req.descricao,
                codigos=req.codigos,
                force_refresh=req.force_refresh,
                skip_embeddings=req.skip_embeddings,
                fetcher=fetcher,
                store=store,
                embedder=embedder,
                embedding_dim=settings.gemini_embedding_dim,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/admin/ingest/jobs")
    def admin_list_ingest_jobs() -> dict[str, Any]:
        """Lista os jobs recentes de ingestão."""
        return {"jobs": job_manager.list_jobs()}

    @app.get("/api/admin/ingest/jobs/{job_id}")
    def admin_get_ingest_job(job_id: str) -> dict[str, Any]:
        """Retorna o progresso em tempo real de um job de ingestão."""
        job = job_manager.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job não encontrado: {job_id}")
        return job

    @app.post("/api/admin/ingest/jobs/{job_id}/cancel")
    def admin_cancel_ingest_job(job_id: str) -> dict[str, Any]:
        """Solicita o cancelamento seguro de um job em execução."""
        job = job_manager.cancel_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job não encontrado: {job_id}")
        return job

    @app.post("/api/admin/ingest")
    def admin_ingest(req: IngestRequest) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        specs = []
        for code in req.codigos:
            spec = buscar_norma_por_codigo(code)
            if not spec:
                raise HTTPException(status_code=400, detail=f"Norma desconhecida: {code}")
            specs.append(spec)

        fetcher = PlanaltoFetcher(cache_dir=settings.data_dir, timeout=settings.http_timeout_seconds)
        normas_parseadas: list[NormaParseada] = []
        erros: list[str] = []

        for spec in specs:
            try:
                fetched = fetcher.fetch(spec, force_refresh=req.force_refresh)
                parsed = parse_norma_html(
                    spec, fetched.html, etag=fetched.etag, last_modified=fetched.last_modified
                )
                parsed.remissoes = extrair_remissoes(parsed.dispositivos, spec)
                normas_parseadas.append(parsed)
            except Exception as exc:  # noqa: BLE001
                erros.append(f"{spec.codigo}: {exc}")

        if not normas_parseadas:
            raise HTTPException(
                status_code=502,
                detail=f"Nenhuma norma pôde ser baixada do Planalto. Erros: {'; '.join(erros)}",
            )

        try:
            store, _ = state.get_store()
            embedder = None if req.skip_embeddings else state.get_embedder(allow_local_fallback=True)
            store.init_schema(embedding_dim=settings.gemini_embedding_dim)
            updater = VadeMecumUpdater(store=store, embedder=embedder)
            report = updater.apply_edition(
                edicao=EdicaoVadeMecum(
                    id_edicao=req.edicao,
                    descricao=req.descricao,
                    data_corte=date.today(),
                ),
                normas=normas_parseadas,
                previous_edition_id=req.anterior,
            )
            return {"report": report.model_dump(mode="json"), "erros_parciais": erros}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Falha na ingestão: {exc}") from exc

    @app.post("/api/admin/import-sumulas")
    def admin_import_sumulas(req: ImportSumulasRequest) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        connector = SumulasConnector(
            cache_dir=settings.data_dir, timeout=settings.http_timeout_seconds
        )
        results = []
        all_sumulas = []

        if req.tribunal in {"STF", "ALL"}:
            r_stf = connector.fetch_stf(
                incluir_vinculantes=req.incluir_vinculantes,
                incluir_comuns=req.incluir_comuns,
                fallback_seed=req.fallback_seed,
            )
            results.append(r_stf)
            all_sumulas.extend(r_stf.sumulas)

        if req.tribunal in {"STJ", "ALL"}:
            r_stj = connector.fetch_stj(
                max_pages=req.max_pages_stj,
                fallback_seed=req.fallback_seed,
            )
            results.append(r_stj)
            all_sumulas.extend(r_stj.sumulas)

        store, _ = state.get_store()
        if all_sumulas:
            store.upsert_sumulas(all_sumulas)

        return {
            "total_persistidas": len(all_sumulas),
            "detalhes": [
                {
                    "tribunal": r.tribunal,
                    "total_importadas": r.total_importadas,
                    "ativas": r.ativas,
                    "canceladas_ou_revogadas": r.canceladas_ou_revogadas,
                    "vinculos_extraidos": r.vinculos_extraidos,
                    "origem": r.origem,
                    "avisos": r.avisos,
                }
                for r in results
            ],
        }

    @app.post("/api/admin/load-curated-sumulas")
    def admin_load_curated_sumulas() -> dict[str, Any]:
        """Persiste diretamente a base curada oficial expandida (STF Vinculantes + STJ)."""
        sumulas = sumulas_oficiais_seed()
        store, backend = state.get_store()
        store.upsert_sumulas(sumulas)
        stf_count = sum(1 for s in sumulas if s.tribunal == "STF")
        stj_count = sum(1 for s in sumulas if s.tribunal == "STJ")
        vinculos = sum(len(s.dispositivos_relacionados) for s in sumulas)
        return {
            "backend": backend,
            "total_persistidas": len(sumulas),
            "stf_vinculantes": stf_count,
            "stj_sumulas": stj_count,
            "vinculos_interpreta": vinculos,
        }

    @app.post("/api/admin/upload-sumulas")
    def admin_upload_sumulas(req: UploadSumulasRequest) -> dict[str, Any]:
        """Importa Súmulas STF/STJ via upload de arquivo (.html, .json, .txt) ou texto colado."""
        if req.content_base64:
            try:
                raw_bytes = base64.b64decode(req.content_base64)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Base64 inválido: {exc}") from exc
            raw_text = _decode_planalto_bytes(raw_bytes)
        elif req.content_text and req.content_text.strip():
            raw_text = req.content_text
        else:
            raise HTTPException(
                status_code=400,
                detail="Envie um arquivo (.html, .json, .txt) ou cole o texto das súmulas.",
            )

        try:
            sumulas = parse_sumulas_content(
                raw_text=raw_text,
                filename=req.filename,
                tribunal=req.tribunal,
                vinculante=req.vinculante,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Falha ao parsear súmulas: {exc}") from exc

        if not sumulas:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Nenhuma súmula reconhecida no conteúdo enviado. "
                    "Use formato 'Súmula 123: texto...', HTML salvo do STF/STJ ou JSON."
                ),
            )

        store, backend = state.get_store()
        store.upsert_sumulas(sumulas)
        ativas = sum(1 for s in sumulas if s.status == "ATIVA")
        vinculos = sum(len(s.dispositivos_relacionados) for s in sumulas)
        return {
            "backend": backend,
            "arquivo": req.filename,
            "tribunal": req.tribunal,
            "total_importadas": len(sumulas),
            "ativas": ativas,
            "canceladas_ou_revogadas": len(sumulas) - ativas,
            "vinculos_interpreta": vinculos,
            "amostra_ids": [s.id_sumula for s in sumulas[:10]],
        }

    @app.post("/api/admin/upload-norma")
    def admin_upload_norma(req: UploadNormaRequest) -> dict[str, Any]:
        """Ingere ou atualiza uma norma via upload (.html/.htm/.txt salvo do Planalto) com diff incremental."""
        spec = buscar_norma_por_codigo(req.codigo_norma)
        if not spec:
            raise HTTPException(status_code=400, detail=f"Código de norma inválido: {req.codigo_norma}")

        if req.content_base64:
            try:
                raw_bytes = base64.b64decode(req.content_base64)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Base64 inválido: {exc}") from exc
            raw_text = _decode_planalto_bytes(raw_bytes)
        elif req.content_text and req.content_text.strip():
            raw_text = req.content_text
        else:
            raise HTTPException(
                status_code=400,
                detail="Envie um arquivo (.html, .htm, .txt) ou cole o texto consolidado da norma.",
            )

        ext = Path(req.filename).suffix.lower()
        is_html = ext in {".html", ".htm"} or "<html" in raw_text[:600].lower() or "<p" in raw_text[:600].lower()
        parsed = parse_norma_html(spec, raw_text) if is_html else parse_norma_text(spec, raw_text)
        if not parsed.dispositivos:
            raise HTTPException(
                status_code=422,
                detail="Nenhum artigo/dispositivo (LC 95/1998) encontrado no arquivo enviado.",
            )
        parsed.remissoes = extrair_remissoes(parsed.dispositivos, spec)

        settings, _ = config_manager.load_settings()
        store, backend = state.get_store()
        embedder = None if req.skip_embeddings else state.get_embedder(allow_local_fallback=True)
        store.init_schema(embedding_dim=settings.gemini_embedding_dim)
        updater = VadeMecumUpdater(store=store, embedder=embedder)
        report = updater.apply_edition(
            edicao=EdicaoVadeMecum(
                id_edicao=req.edicao,
                descricao=req.descricao,
                data_corte=date.today(),
                origem=f"upload:{req.filename}",
            ),
            normas=[parsed],
            previous_edition_id=req.anterior or None,
        )
        return {
            "backend": backend,
            "norma": spec.codigo,
            "arquivo": req.filename,
            "remissoes_extraidas": len(parsed.remissoes),
            "report": report.model_dump(mode="json"),
        }

    return app


app = create_app()
