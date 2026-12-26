"""Definições Cypher DDL para Neo4j 5.x (Constraints, Full-Text BM25 e Índice Vetorial HNSW)."""

from __future__ import annotations


def get_schema_statements(embedding_dim: int = 768) -> list[str]:
    """Retorna instruções idempotentes para inicializar o grafo jurídico no Neo4j."""
    return [
        # Constraints de unicidade
        (
            "CREATE CONSTRAINT edicao_id_unique IF NOT EXISTS "
            "FOR (e:EdicaoVadeMecum) REQUIRE e.id_edicao IS UNIQUE"
        ),
        (
            "CREATE CONSTRAINT norma_urn_unique IF NOT EXISTS "
            "FOR (n:Norma) REQUIRE n.urn_lex IS UNIQUE"
        ),
        (
            "CREATE CONSTRAINT dispositivo_urn_unique IF NOT EXISTS "
            "FOR (d:Dispositivo) REQUIRE d.urn_fragmento IS UNIQUE"
        ),
        (
            "CREATE CONSTRAINT versao_id_unique IF NOT EXISTS "
            "FOR (v:VersaoDispositivo) REQUIRE v.id_versao IS UNIQUE"
        ),
        (
            "CREATE CONSTRAINT sumula_id_unique IF NOT EXISTS "
            "FOR (s:Sumula) REQUIRE s.id_sumula IS UNIQUE"
        ),
        # Índices B-Tree auxiliares
        (
            "CREATE INDEX norma_codigo_idx IF NOT EXISTS "
            "FOR (n:Norma) ON (n.codigo)"
        ),
        (
            "CREATE INDEX versao_urn_idx IF NOT EXISTS "
            "FOR (v:VersaoDispositivo) ON (v.urn_fragmento)"
        ),
        (
            "CREATE INDEX versao_status_idx IF NOT EXISTS "
            "FOR (v:VersaoDispositivo) ON (v.status)"
        ),
        # Índice Full-Text (Lucene / BM25) para busca léxica exata e normativa
        (
            "CREATE FULLTEXT INDEX dispositivo_fulltext_idx IF NOT EXISTS "
            "FOR (v:VersaoDispositivo) "
            "ON EACH [v.rotulo, v.norma_codigo, v.norma_nome, v.texto_integral, v.texto_contextualizado]"
        ),
        (
            "CREATE FULLTEXT INDEX sumula_fulltext_idx IF NOT EXISTS "
            "FOR (s:Sumula) ON EACH [s.id_sumula, s.enunciado]"
        ),
        # Índice Vetorial HNSW nativo do Neo4j para busca semântica (Gemini Embeddings)
        (
            "CREATE VECTOR INDEX dispositivo_vector_idx IF NOT EXISTS "
            "FOR (v:VersaoDispositivo) ON (v.embedding) "
            f"OPTIONS {{indexConfig: {{`vector.dimensions`: {int(embedding_dim)}, "
            "`vector.similarity_function`: 'cosine'}}"
        ),
    ]
