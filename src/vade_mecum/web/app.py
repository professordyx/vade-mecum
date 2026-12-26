"""Aplicação FastAPI do Vade Mecum Legal GraphRAG (UI Interativa + Painel Administrativo)."""

from __future__ import annotations

import base64
import time
from contextlib import suppress
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vade_mecum.agent.orchestrator import LegalGraphRAGAgent
from vade_mecum.agent.tools import LegalAgentToolkit
from vade_mecum.catalog import buscar_norma_por_codigo, listar_normas
from vade_mecum.graph.store import GraphStore, InMemoryGraphStore, Neo4jGraphStore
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
from vade_mecum.search.embeddings import BaseEmbedder, GeminiEmbedder, LocalHashEmbedder
from vade_mecum.search.hybrid import HybridLegalRetriever
from vade_mecum.web.admin_config import (
    AdminConfigPublic,
    AdminConfigUpdate,
    RuntimeConfigManager,
)
from vade_mecum.web.jobs import IngestJobManager

STATIC_DIR = Path(__file__).parent / "static"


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
) -> FastAPI:
    """Factory da aplicação FastAPI (facilita testes isolados e deploy em subcaminho)."""
    config_manager = RuntimeConfigManager(env_path=env_path)
    initial_settings, _ = config_manager.load_settings()

    app = FastAPI(
        title="Vade Mecum Legal GraphRAG",
        description="Interface Web, API de Busca Híbrida + Grafo de Conhecimento e Painel Administrativo.",
        version="0.2.0",
        root_path=initial_settings.root_path,
    )

    job_manager = IngestJobManager()
    state = AppStateContainer(
        config_manager=config_manager,
        store_override=store_override,
        embedder_override=embedder_override,
    )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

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
    def api_search(req: SearchRequest) -> dict[str, Any]:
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

        return {
            "intent": analysis.intent,
            "weights": {
                "lexical": analysis.lexical_weight,
                "semantic": analysis.semantic_weight,
            },
            "detected_norma": analysis.detected_norma.codigo if analysis.detected_norma else None,
            "total": len(hits),
            "hits": [h.model_dump(mode="json") for h in hits],
        }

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
                    "status": "VIGENTE",
                    "snippet": p["texto"][:200],
                },
            )
            edges.append({"source": pid, "target": urn, "label": "PAI_DE"})

        for r in ctx.get("remissoes", []):
            rid = r["destino_urn"]
            nodes.setdefault(
                rid,
                {
                    "id": rid,
                    "label": r["rotulo"],
                    "group": "norma" if "!" not in rid else "remissao",
                    "status": r.get("status", "VIGENTE"),
                    "snippet": r.get("texto", "")[:200],
                },
            )
            edges.append({"source": urn, "target": rid, "label": "REMITE_A"})

        for s in ctx.get("sumulas", []):
            sid = s["id_sumula"]
            nodes.setdefault(
                sid,
                {
                    "id": sid,
                    "label": sid,
                    "group": "sumula",
                    "status": s.get("status", "ATIVA"),
                    "snippet": s.get("enunciado", "")[:220],
                },
            )
            edges.append({"source": sid, "target": urn, "label": "INTERPRETA"})

        return {"edicao": resolved, "nodes": list(nodes.values()), "edges": edges}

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
    def api_ask(req: AskRequest) -> dict[str, Any]:
        settings, _ = config_manager.load_settings()
        if not settings.gemini_api_key.strip():
            raise HTTPException(
                status_code=400,
                detail="GEMINI_API_KEY não configurada. Acesse o Painel Administrativo para cadastrá-la.",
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
            return resp.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Erro no agente Gemini: {exc}") from exc

    # === Painel Administrativo ===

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
