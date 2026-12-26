"""Carrega offline no Neo4j todas as 17 bases do Planalto já baixadas em `data/planalto/`
junto com as 35 Súmulas oficiais curadas (STF/STJ), sem depender de acesso externo.

Uso:
    uv run python scripts/load_cached_bases.py --edicao v2027.1-fev --skip-embeddings
    uv run python scripts/load_cached_bases.py --edicao v2027.1-fev   # com embeddings Gemini
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from vade_mecum.catalog import CATALOGO_NORMAS
from vade_mecum.config import get_settings
from vade_mecum.graph.store import Neo4jGraphStore
from vade_mecum.graph.updater import VadeMecumUpdater
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.fetcher import sumulas_oficiais_seed
from vade_mecum.ingestion.parser import parse_norma_html
from vade_mecum.models import EdicaoVadeMecum
from vade_mecum.search.embeddings import DailyQuotaExceededError, GeminiEmbedder


def main() -> None:
    parser = argparse.ArgumentParser(description="Carrega bases locais de data/planalto/ no Neo4j.")
    parser.add_argument("--edicao", default="v2027.1-fev", help="ID da edição/snapshot")
    parser.add_argument("--anterior", default=None, help="Edição anterior para diff incremental")
    parser.add_argument(
        "--skip-embeddings",
        action="store_true",
        help="Grava Grafo + Remissões + BM25 sem chamar a API de embeddings",
    )
    args = parser.parse_args()

    settings = get_settings()
    planalto_dir = Path(settings.data_dir) / "planalto"
    if not planalto_dir.exists():
        raise SystemExit(f"Pasta não encontrada: {planalto_dir}")

    store = Neo4jGraphStore(
        uri=settings.neo4j_uri,
        user=settings.neo4j_user,
        password=settings.neo4j_password,
        database=settings.neo4j_database,
    )
    embedder = None
    if not args.skip_embeddings and settings.gemini_api_key.strip():
        embedder = GeminiEmbedder(
            api_key=settings.gemini_api_key.strip(),
            model=settings.gemini_embedding_model,
            output_dimensionality=settings.gemini_embedding_dim,
        )

    try:
        store.init_schema(embedding_dim=settings.gemini_embedding_dim)
        updater = VadeMecumUpdater(store=store, embedder=embedder)
        ed = EdicaoVadeMecum(
            id_edicao=args.edicao,
            descricao="Carga offline das 17 bases oficiais em cache (Planalto + Súmulas STF/STJ)",
            data_corte=date.today(),
            origem="cache-oficial-local",
        )

        total_disp = 0
        total_rems = 0
        for spec in CATALOGO_NORMAS:
            html_path = planalto_dir / f"{spec.codigo.lower()}.html"
            if not html_path.exists():
                print(f"[PULADA] {spec.codigo}: arquivo {html_path} ausente.")
                continue
            parsed = parse_norma_html(spec, html_path.read_text(encoding="utf-8"))
            parsed.remissoes = extrair_remissoes(parsed.dispositivos, spec)
            try:
                rep = updater.apply_edition(
                    edicao=ed,
                    normas=[parsed],
                    previous_edition_id=args.anterior,
                )
            except DailyQuotaExceededError as qerr:
                print(f"[AVISO] {qerr}")
                updater.embedder = None
                rep = updater.apply_edition(
                    edicao=ed,
                    normas=[parsed],
                    previous_edition_id=args.anterior,
                )
            total_disp += rep.total_processados
            total_rems += len(parsed.remissoes)
            print(
                f"[OK] {spec.codigo:6s} | {rep.total_processados:5d} disp. | "
                f"inalterados={rep.inalterados} novos={rep.adicionados} alterados={rep.alterados} "
                f"re-emb={rep.reembeddings_necessarios}"
            )

        sumulas = sumulas_oficiais_seed()
        store.upsert_sumulas(sumulas)
        print(
            f"\nConcluído! {total_disp} dispositivos, {total_rems} remissões e "
            f"{len(sumulas)} súmulas STF/STJ gravados na edição '{args.edicao}'."
        )
    finally:
        store.close()


if __name__ == "__main__":
    main()
