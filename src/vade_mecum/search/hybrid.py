"""Motor de Busca Híbrida (Léxica BM25 + Semântica Vetorial + Fusão RRF + Expansão em Grafo)."""

from __future__ import annotations

from typing import Any

from vade_mecum.graph.store import GraphStore
from vade_mecum.models import SearchHit, StatusVigencia
from vade_mecum.search.embeddings import BaseEmbedder
from vade_mecum.search.normalizer import QueryAnalysis, analyze_query


class HybridLegalRetriever:
    """Combina lookup exato de URN, BM25, busca vetorial e expansão em grafo (1-2 hops)."""

    def __init__(
        self,
        store: GraphStore,
        embedder: BaseEmbedder | None = None,
        rrf_k: int = 60,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.rrf_k = rrf_k

    def resolve_edicao(self, edicao_id: str | None) -> str:
        if not edicao_id or edicao_id.lower() == "live":
            latest = self.store.get_latest_edicao_id()
            if not latest:
                raise ValueError("Nenhuma edição do Vade Mecum encontrada no grafo.")
            return latest
        return edicao_id

    def search(
        self,
        query: str,
        edicao_id: str | None = None,
        top_k: int = 8,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
        expand_graph: bool = True,
        graph_depth: int = 1,
    ) -> tuple[QueryAnalysis, list[SearchHit]]:
        """Executa o pipeline completo de busca híbrida + GraphRAG."""
        resolved_ed = self.resolve_edicao(edicao_id)
        analysis = analyze_query(query)
        filtro_norma = norma_codigo or (
            analysis.detected_norma.codigo if analysis.detected_norma else None
        )

        # Acumuladores por URN
        docs_by_urn: dict[str, dict[str, Any]] = {}
        lex_scores: dict[str, float] = {}
        sem_scores: dict[str, float] = {}
        exact_boosts: dict[str, float] = {}

        # 1. Lookup exato por URN candidata (prioridade máxima em citações explícitas)
        for idx, urn in enumerate(analysis.candidate_urns):
            exact = self.store.get_dispositivo(urn, resolved_ed)
            if exact:
                docs_by_urn[urn] = exact
                exact_boosts[urn] = 0.25 if idx == 0 else 0.12

        # 2. Canal Léxico (BM25 / Lucene Full-Text)
        lex_results = self.store.lexical_search(
            query=analysis.normalized_lexical,
            edicao_id=resolved_ed,
            limit=max(top_k * 3, 20),
            norma_codigo=filtro_norma,
            include_revoked=include_revoked,
        )
        # Se o filtro automático de norma retornou pouco, faz fallback global sem filtro
        if not lex_results and filtro_norma and norma_codigo is None:
            lex_results = self.store.lexical_search(
                query=analysis.normalized_lexical,
                edicao_id=resolved_ed,
                limit=max(top_k * 3, 20),
                norma_codigo=None,
                include_revoked=include_revoked,
            )

        for rank, row in enumerate(lex_results, start=1):
            urn = row["urn_fragmento"]
            docs_by_urn.setdefault(urn, row)
            lex_scores[urn] = analysis.lexical_weight / (self.rrf_k + rank)

        # 3. Canal Semântico (Vetorial HNSW / Cosseno com Gemini Embeddings)
        if self.embedder is not None:
            q_vec: list[float] | None = None
            try:
                q_vec = self.embedder.embed_query(query)
            except Exception:  # noqa: BLE001
                # Degradação elegante: se a cota de embeddings estiver esgotada, mantém BM25 + Grafo
                q_vec = None
            if q_vec is not None:
                sem_results = self.store.vector_search(
                    query_embedding=q_vec,
                    edicao_id=resolved_ed,
                    limit=max(top_k * 3, 20),
                    norma_codigo=filtro_norma,
                    include_revoked=include_revoked,
                )
                if not sem_results and filtro_norma and norma_codigo is None:
                    sem_results = self.store.vector_search(
                        query_embedding=q_vec,
                        edicao_id=resolved_ed,
                        limit=max(top_k * 3, 20),
                        norma_codigo=None,
                        include_revoked=include_revoked,
                    )
                for rank, row in enumerate(sem_results, start=1):
                    urn = row["urn_fragmento"]
                    docs_by_urn.setdefault(urn, row)
                    sem_scores[urn] = analysis.semantic_weight / (self.rrf_k + rank)

        # 4. Fusão RRF + Expansão de Grafo para os candidatos de topo
        prelim_ranked = sorted(
            docs_by_urn.keys(),
            key=lambda u: lex_scores.get(u, 0.0)
            + sem_scores.get(u, 0.0)
            + exact_boosts.get(u, 0.0),
            reverse=True,
        )[: max(top_k * 2, 12)]

        top_set = set(prelim_ranked)
        hits: list[SearchHit] = []

        for urn in prelim_ranked:
            doc = docs_by_urn[urn]
            ctx_pai: str | None = None
            remissoes: list[dict[str, str]] = []
            sumulas: list[dict[str, str]] = []
            graph_boost = 0.0

            if expand_graph:
                expanded = self.store.expand_context(urn, resolved_ed, depth=graph_depth)
                pais = expanded.get("pais", [])
                if pais:
                    ctx_pai = " > ".join(f"{p['rotulo']}: {p['texto'][:160]}" for p in reversed(pais))
                remissoes = [
                    {
                        "destino_urn": r["destino_urn"],
                        "rotulo": r["rotulo"],
                        "texto": r["texto"][:260],
                        "status": r["status"],
                    }
                    for r in expanded.get("remissoes", [])
                ]
                sumulas = [
                    {
                        "id_sumula": s["id_sumula"],
                        "tribunal": s["tribunal"],
                        "enunciado": s["enunciado"],
                    }
                    for s in expanded.get("sumulas", [])
                ]

                # Boost de centralidade/relevância no grafo:
                # + bônus se remete a outro candidato de topo ou possui Súmula vinculada
                overlap_rem = sum(1 for r in remissoes if r["destino_urn"] in top_set)
                graph_boost = min(0.006 * overlap_rem + 0.004 * len(sumulas), 0.025)

            s_lex = lex_scores.get(urn, 0.0)
            s_sem = sem_scores.get(urn, 0.0)
            s_exact = exact_boosts.get(urn, 0.0)
            s_final = s_lex + s_sem + s_exact + graph_boost

            hits.append(
                SearchHit(
                    urn_fragmento=urn,
                    norma_urn=doc["norma_urn"],
                    norma_codigo=doc["norma_codigo"],
                    norma_nome=doc["norma_nome"],
                    rotulo=doc["rotulo"],
                    texto_integral=doc["texto_integral"],
                    caminho_hierarquico=doc.get("caminho_hierarquico") or [],
                    status=StatusVigencia(doc.get("status", StatusVigencia.VIGENTE.value)),
                    nota_legislativa=doc.get("nota_legislativa") or "",
                    edicao=resolved_ed,
                    score_final=round(s_final, 6),
                    score_lexico=round(s_lex, 6),
                    score_semantico=round(s_sem, 6),
                    score_grafo=round(graph_boost + s_exact, 6),
                    contexto_pai=ctx_pai,
                    remissoes=remissoes,
                    sumulas=sumulas,
                )
            )

        hits.sort(key=lambda h: h.score_final, reverse=True)
        return analysis, hits[:top_k]
