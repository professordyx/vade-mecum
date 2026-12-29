"""Camada de persistência e consulta do Grafo de Conhecimento Jurídico.

Fornece:
- `Neo4jGraphStore`: implementação principal para produção usando Neo4j 5.x (Cypher + Lucene BM25 + HNSW Vector).
- `InMemoryGraphStore`: implementação fiel em memória (com Okapi BM25 e cosseno) para testes rápidos e modo offline.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from collections import Counter
from typing import Any

from neo4j import Driver, GraphDatabase

from vade_mecum.graph.schema import get_schema_statements
from vade_mecum.models import (
    DispositivoParseado,
    EdicaoVadeMecum,
    NormaSpec,
    RemissaoExtraida,
    StatusVigencia,
    Sumula,
)


def _tokenize_pt(text: str) -> list[str]:
    return re.findall(r"[a-zA-ZÀ-ÿ0-9\-]+", text.lower())


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class GraphStore(ABC):
    """Contrato único para operações de grafo, busca léxica, busca vetorial e versionamento."""

    @abstractmethod
    def init_schema(self, embedding_dim: int = 768) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def upsert_edicao(self, edicao: EdicaoVadeMecum) -> None: ...

    @abstractmethod
    def list_edicoes(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_latest_edicao_id(self) -> str | None: ...

    @abstractmethod
    def upsert_norma(self, spec: NormaSpec) -> None: ...

    @abstractmethod
    def get_edition_version_map(
        self, edicao_id: str, norma_urn: str | None = None
    ) -> dict[str, dict[str, Any]]:
        """Retorna mapa urn_fragmento -> metadados da VersaoDispositivo naquela edição."""
        ...

    @abstractmethod
    def upsert_dispositivo_versao(
        self,
        edicao_id: str,
        spec: NormaSpec,
        disp: DispositivoParseado,
        id_versao: str,
        vigencia_inicio: str,
        embedding: list[float] | None = None,
        previous_id_versao: str | None = None,
    ) -> None: ...

    @abstractmethod
    def link_existing_versao_to_edicao(self, edicao_id: str, id_versao: str) -> None: ...

    @abstractmethod
    def mark_versao_ended(self, id_versao: str, vigencia_fim: str) -> None: ...

    @abstractmethod
    def upsert_remissoes(self, remissoes: list[RemissaoExtraida]) -> None: ...

    @abstractmethod
    def upsert_sumulas(self, sumulas: list[Sumula]) -> None: ...

    @abstractmethod
    def lexical_search(
        self,
        query: str,
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def vector_search(
        self,
        query_embedding: list[float],
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_dispositivo(
        self,
        urn_fragmento: str,
        edicao_id: str,
    ) -> dict[str, Any] | None: ...

    @abstractmethod
    def expand_context(
        self,
        urn_fragmento: str,
        edicao_id: str,
        depth: int = 1,
    ) -> dict[str, Any]: ...

    @abstractmethod
    def compare_editions(
        self,
        urn_fragmento: str,
        edicao_a: str,
        edicao_b: str,
    ) -> dict[str, Any]: ...


class Neo4jGraphStore(GraphStore):
    """Implementação Neo4j 5.x com Cypher, Lucene BM25 e Índice Vetorial HNSW."""

    def __init__(
        self,
        uri: str,
        user: str,
        password: str,
        database: str = "neo4j",
    ) -> None:
        self._driver: Driver = GraphDatabase.driver(uri, auth=(user, password))
        self._database = database

    def close(self) -> None:
        self._driver.close()

    def init_schema(self, embedding_dim: int = 768) -> None:
        with self._driver.session(database=self._database) as session:
            for stmt in get_schema_statements(embedding_dim=embedding_dim):
                session.run(stmt)

    def upsert_edicao(self, edicao: EdicaoVadeMecum) -> None:
        cypher = """
        MERGE (e:EdicaoVadeMecum {id_edicao: $id_edicao})
        SET e.descricao = $descricao,
            e.data_corte = $data_corte,
            e.origem = $origem,
            e.criado_em = $criado_em,
            e.hash_snapshot = $hash_snapshot
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                id_edicao=edicao.id_edicao,
                descricao=edicao.descricao,
                data_corte=edicao.data_corte.isoformat(),
                origem=edicao.origem,
                criado_em=edicao.criado_em.isoformat(),
                hash_snapshot=edicao.hash_snapshot,
            )

    def list_edicoes(self) -> list[dict[str, Any]]:
        cypher = """
        MATCH (e:EdicaoVadeMecum)
        OPTIONAL MATCH (e)-[:CONSTA_NA_EDICAO]->(v:VersaoDispositivo)
        RETURN e.id_edicao AS id_edicao,
               e.descricao AS descricao,
               e.data_corte AS data_corte,
               e.origem AS origem,
               count(v) AS total_dispositivos
        ORDER BY e.data_corte DESC, e.id_edicao DESC
        """
        with self._driver.session(database=self._database) as session:
            return [dict(r) for r in session.run(cypher)]

    def get_latest_edicao_id(self) -> str | None:
        edicoes = self.list_edicoes()
        return edicoes[0]["id_edicao"] if edicoes else None

    def upsert_norma(self, spec: NormaSpec) -> None:
        cypher = """
        MERGE (n:Norma {urn_lex: $urn_lex})
        SET n.codigo = $codigo,
            n.nome = $nome,
            n.apelidos = $apelidos,
            n.tipo = $tipo,
            n.numero = $numero,
            n.ano = $ano,
            n.data_publicacao = $data_publicacao,
            n.url_planalto = $url_planalto,
            n.categoria = $categoria,
            n.ementa = $ementa
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                urn_lex=spec.urn_lex,
                codigo=spec.codigo,
                nome=spec.nome,
                apelidos=spec.apelidos,
                tipo=spec.tipo,
                numero=spec.numero,
                ano=spec.ano,
                data_publicacao=spec.data_publicacao.isoformat(),
                url_planalto=spec.url_planalto,
                categoria=spec.categoria,
                ementa=spec.ementa,
            )

    def get_edition_version_map(
        self, edicao_id: str, norma_urn: str | None = None
    ) -> dict[str, dict[str, Any]]:
        cypher = """
        MATCH (e:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(v:VersaoDispositivo)
        WHERE $norma_urn IS NULL OR v.norma_urn = $norma_urn
        RETURN v.urn_fragmento AS urn_fragmento,
               v.id_versao AS id_versao,
               v.hash_conteudo AS hash_conteudo,
               v.status AS status,
               v.rotulo AS rotulo,
               v.texto_integral AS texto_integral,
               v.norma_urn AS norma_urn
        """
        with self._driver.session(database=self._database) as session:
            rows = session.run(cypher, edicao_id=edicao_id, norma_urn=norma_urn)
            return {r["urn_fragmento"]: dict(r) for r in rows}

    def upsert_dispositivo_versao(
        self,
        edicao_id: str,
        spec: NormaSpec,
        disp: DispositivoParseado,
        id_versao: str,
        vigencia_inicio: str,
        embedding: list[float] | None = None,
        previous_id_versao: str | None = None,
    ) -> None:
        cypher = """
        MATCH (n:Norma {urn_lex: $norma_urn})
        MATCH (e:EdicaoVadeMecum {id_edicao: $edicao_id})
        MERGE (d:Dispositivo {urn_fragmento: $urn_fragmento})
        SET d.norma_urn = $norma_urn,
            d.tipo = $tipo,
            d.rotulo = $rotulo,
            d.numero_normalizado = $numero_normalizado,
            d.ordem_sequencial = $ordem_sequencial,
            d.pai_urn = $pai_urn
        MERGE (n)-[:POSSUI]->(d)
        MERGE (v:VersaoDispositivo {id_versao: $id_versao})
        SET v.urn_fragmento = $urn_fragmento,
            v.norma_urn = $norma_urn,
            v.norma_codigo = $norma_codigo,
            v.norma_nome = $norma_nome,
            v.rotulo = $rotulo,
            v.texto_integral = $texto_integral,
            v.texto_contextualizado = $texto_contextualizado,
            v.caminho_hierarquico = $caminho_hierarquico,
            v.hash_conteudo = $hash_conteudo,
            v.status = $status,
            v.nota_legislativa = $nota_legislativa,
            v.vigencia_inicio = $vigencia_inicio
        MERGE (d)-[:TEM_VERSAO]->(v)
        MERGE (e)-[:CONSTA_NA_EDICAO]->(v)
        WITH d, v
        FOREACH (_ IN CASE WHEN $embedding IS NOT NULL THEN [1] ELSE [] END |
            SET v.embedding = $embedding
        )
        WITH d, v
        OPTIONAL MATCH (pai:Dispositivo {urn_fragmento: $pai_urn})
        FOREACH (_ IN CASE WHEN pai IS NOT NULL THEN [1] ELSE [] END |
            MERGE (pai)-[:PAI_DE]->(d)
        )
        WITH v
        OPTIONAL MATCH (prev:VersaoDispositivo {id_versao: $previous_id_versao})
        FOREACH (_ IN CASE WHEN prev IS NOT NULL THEN [1] ELSE [] END |
            MERGE (v)-[:SUCEDE_VERSAO]->(prev)
        )
        """
        with self._driver.session(database=self._database) as session:
            session.run(
                cypher,
                norma_urn=spec.urn_lex,
                edicao_id=edicao_id,
                urn_fragmento=disp.urn_fragmento,
                tipo=disp.tipo.value,
                rotulo=disp.rotulo,
                numero_normalizado=disp.numero_normalizado,
                ordem_sequencial=disp.ordem_sequencial,
                pai_urn=disp.pai_urn,
                id_versao=id_versao,
                norma_codigo=spec.codigo,
                norma_nome=spec.nome,
                texto_integral=disp.texto_integral,
                texto_contextualizado=disp.texto_contextualizado,
                caminho_hierarquico=disp.caminho_hierarquico,
                hash_conteudo=disp.hash_conteudo,
                status=disp.status.value,
                nota_legislativa=disp.nota_legislativa,
                vigencia_inicio=vigencia_inicio,
                embedding=embedding,
                previous_id_versao=previous_id_versao,
            )

    def link_existing_versao_to_edicao(self, edicao_id: str, id_versao: str) -> None:
        cypher = """
        MATCH (e:EdicaoVadeMecum {id_edicao: $edicao_id})
        MATCH (v:VersaoDispositivo {id_versao: $id_versao})
        MERGE (e)-[:CONSTA_NA_EDICAO]->(v)
        """
        with self._driver.session(database=self._database) as session:
            session.run(cypher, edicao_id=edicao_id, id_versao=id_versao)

    def mark_versao_ended(self, id_versao: str, vigencia_fim: str) -> None:
        cypher = """
        MATCH (v:VersaoDispositivo {id_versao: $id_versao})
        SET v.vigencia_fim = $vigencia_fim
        """
        with self._driver.session(database=self._database) as session:
            session.run(cypher, id_versao=id_versao, vigencia_fim=vigencia_fim)

    def upsert_remissoes(self, remissoes: list[RemissaoExtraida]) -> None:
        if not remissoes:
            return
        # Agrupa por (tipo_relacao, tipo_origem, tipo_destino) para gravação rápida em lote (UNWIND)
        buckets: dict[tuple[str, bool, bool], list[dict[str, Any]]] = {}
        for r in remissoes:
            orig_is_disp = "!" in r.origem_urn
            dest_is_disp = "!" in r.destino_urn
            key = (r.tipo.value, orig_is_disp, dest_is_disp)
            buckets.setdefault(key, []).append(
                {
                    "origem": r.origem_urn,
                    "destino": r.destino_urn,
                    "trecho": r.trecho_evidencia,
                    "confianca": r.confianca,
                }
            )

        with self._driver.session(database=self._database) as session:
            for (rel_type, orig_is_disp, dest_is_disp), rows in buckets.items():
                orig_pat = (
                    "MERGE (orig:Dispositivo {urn_fragmento: row.origem})"
                    if orig_is_disp
                    else "MERGE (orig:Norma {urn_lex: row.origem})"
                )
                dest_pat = (
                    "MERGE (dest:Dispositivo {urn_fragmento: row.destino})"
                    if dest_is_disp
                    else "MERGE (dest:Norma {urn_lex: row.destino})"
                )
                cypher = f"""
                UNWIND $rows AS row
                {orig_pat}
                {dest_pat}
                MERGE (orig)-[rel:{rel_type}]->(dest)
                SET rel.trecho = row.trecho, rel.confianca = row.confianca
                """
                for i in range(0, len(rows), 250):
                    session.run(cypher, rows=rows[i : i + 250])

    def upsert_sumulas(self, sumulas: list[Sumula]) -> None:
        cypher = """
        MERGE (s:Sumula {id_sumula: $id_sumula})
        SET s.tribunal = $tribunal,
            s.numero = $numero,
            s.vinculante = $vinculante,
            s.enunciado = $enunciado,
            s.status = $status,
            s.hash_conteudo = $hash_conteudo
        WITH s
        UNWIND $dispositivos AS disp_urn
        MERGE (d:Dispositivo {urn_fragmento: disp_urn})
        MERGE (s)-[:INTERPRETA]->(d)
        """
        with self._driver.session(database=self._database) as session:
            for s in sumulas:
                session.run(
                    cypher,
                    id_sumula=s.id_sumula,
                    tribunal=s.tribunal,
                    numero=s.numero,
                    vinculante=s.vinculante,
                    enunciado=s.enunciado,
                    status=s.status,
                    hash_conteudo=s.hash_conteudo,
                    dispositivos=s.dispositivos_relacionados,
                )

    @staticmethod
    def _escape_lucene(query: str) -> str:
        # Escapa operadores especiais do Lucene preservando aspas e termos alfanuméricos
        special = r'([\+\-\&\|\!\(\)\{\}\[\]\^"~\*\?:\\/])'
        tokens = [re.sub(special, r"\\\1", t) for t in query.split() if t.strip()]
        return " ".join(tokens) or "*"

    def lexical_search(
        self,
        query: str,
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]:
        lucene_q = self._escape_lucene(query)
        cypher = """
        CALL db.index.fulltext.queryNodes('dispositivo_fulltext_idx', $q)
        YIELD node AS v, score
        MATCH (:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(v)
        WHERE ($norma_codigo IS NULL OR toLower(v.norma_codigo) = toLower($norma_codigo))
          AND ($include_revoked OR v.status <> 'REVOGADO')
        RETURN v.urn_fragmento AS urn_fragmento,
               v.norma_urn AS norma_urn,
               v.norma_codigo AS norma_codigo,
               v.norma_nome AS norma_nome,
               v.rotulo AS rotulo,
               v.texto_integral AS texto_integral,
               v.caminho_hierarquico AS caminho_hierarquico,
               v.status AS status,
               v.nota_legislativa AS nota_legislativa,
               score
        ORDER BY score DESC
        LIMIT $limit
        """
        with self._driver.session(database=self._database) as session:
            return [
                dict(r)
                for r in session.run(
                    cypher,
                    q=lucene_q,
                    edicao_id=edicao_id,
                    norma_codigo=norma_codigo,
                    include_revoked=include_revoked,
                    limit=limit,
                )
            ]

    def vector_search(
        self,
        query_embedding: list[float],
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]:
        # Pede oversampling ao índice HNSW para filtrar por edição e norma
        k_candidates = max(limit * 4, 40)
        cypher = """
        CALL db.index.vector.queryNodes('dispositivo_vector_idx', $k, $embedding)
        YIELD node AS v, score
        MATCH (:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(v)
        WHERE ($norma_codigo IS NULL OR toLower(v.norma_codigo) = toLower($norma_codigo))
          AND ($include_revoked OR v.status <> 'REVOGADO')
        RETURN v.urn_fragmento AS urn_fragmento,
               v.norma_urn AS norma_urn,
               v.norma_codigo AS norma_codigo,
               v.norma_nome AS norma_nome,
               v.rotulo AS rotulo,
               v.texto_integral AS texto_integral,
               v.caminho_hierarquico AS caminho_hierarquico,
               v.status AS status,
               v.nota_legislativa AS nota_legislativa,
               score
        ORDER BY score DESC
        LIMIT $limit
        """
        with self._driver.session(database=self._database) as session:
            return [
                dict(r)
                for r in session.run(
                    cypher,
                    k=k_candidates,
                    embedding=query_embedding,
                    edicao_id=edicao_id,
                    norma_codigo=norma_codigo,
                    include_revoked=include_revoked,
                    limit=limit,
                )
            ]

    def get_dispositivo(
        self, urn_fragmento: str, edicao_id: str
    ) -> dict[str, Any] | None:
        cypher = """
        MATCH (:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(v:VersaoDispositivo {urn_fragmento: $urn})
        RETURN v.urn_fragmento AS urn_fragmento,
               v.id_versao AS id_versao,
               v.norma_urn AS norma_urn,
               v.norma_codigo AS norma_codigo,
               v.norma_nome AS norma_nome,
               v.rotulo AS rotulo,
               v.texto_integral AS texto_integral,
               v.caminho_hierarquico AS caminho_hierarquico,
               v.status AS status,
               v.nota_legislativa AS nota_legislativa,
               v.vigencia_inicio AS vigencia_inicio,
               v.vigencia_fim AS vigencia_fim
        LIMIT 1
        """
        with self._driver.session(database=self._database) as session:
            rec = session.run(cypher, edicao_id=edicao_id, urn=urn_fragmento).single()
            return dict(rec) if rec else None

    def expand_context(
        self, urn_fragmento: str, edicao_id: str, depth: int = 1
    ) -> dict[str, Any]:
        # 1. Contexto ascendente (pai / caput)
        cypher_pai = """
        MATCH (pai:Dispositivo)-[:PAI_DE*1..3]->(d:Dispositivo {urn_fragmento: $urn})
        MATCH (:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(vp:VersaoDispositivo {urn_fragmento: pai.urn_fragmento})
        RETURN pai.urn_fragmento AS urn, vp.rotulo AS rotulo, vp.texto_integral AS texto
        LIMIT 3
        """
        # 1b. Contexto descendente (parágrafos / incisos filhos diretos do artigo)
        cypher_filhos = """
        MATCH (d:Dispositivo {urn_fragmento: $urn})-[:PAI_DE]->(filho:Dispositivo)
        MATCH (:EdicaoVadeMecum {id_edicao: $edicao_id})-[:CONSTA_NA_EDICAO]->(vf:VersaoDispositivo {urn_fragmento: filho.urn_fragmento})
        RETURN filho.urn_fragmento AS urn,
               vf.rotulo AS rotulo,
               vf.texto_integral AS texto,
               vf.status AS status
        ORDER BY filho.ordem_sequencial ASC
        LIMIT 16
        """
        # 2. Remissões de saída (1..depth hops)
        max_h = max(1, min(depth, 2))
        cypher_rem = f"""
        MATCH (d:Dispositivo {{urn_fragmento: $urn}})-[r:REMITE_A|CITA*1..{max_h}]->(alvo)
        OPTIONAL MATCH (:EdicaoVadeMecum {{id_edicao: $edicao_id}})-[:CONSTA_NA_EDICAO]->(va:VersaoDispositivo {{urn_fragmento: alvo.urn_fragmento}})
        RETURN DISTINCT
               coalesce(alvo.urn_fragmento, alvo.urn_lex) AS destino_urn,
               coalesce(va.rotulo, alvo.codigo, alvo.urn_lex) AS rotulo,
               coalesce(va.texto_integral, alvo.nome, '') AS texto,
               coalesce(va.status, 'REFERENCIA_EXTERNA') AS status
        LIMIT 10
        """
        # 3. Súmulas que interpretam o dispositivo ou seu artigo pai
        cypher_sum = """
        MATCH (d:Dispositivo {urn_fragmento: $urn})
        OPTIONAL MATCH (pai:Dispositivo)-[:PAI_DE*0..3]->(d)
        WITH collect(DISTINCT d) + collect(DISTINCT pai) AS alvos
        UNWIND alvos AS alvo
        MATCH (s:Sumula)-[:INTERPRETA]->(alvo)
        RETURN DISTINCT s.id_sumula AS id_sumula,
               s.tribunal AS tribunal,
               s.vinculante AS vinculante,
               s.enunciado AS enunciado,
               s.status AS status
        LIMIT 8
        """
        with self._driver.session(database=self._database) as session:
            pais = [dict(r) for r in session.run(cypher_pai, urn=urn_fragmento, edicao_id=edicao_id)]
            filhos = [dict(r) for r in session.run(cypher_filhos, urn=urn_fragmento, edicao_id=edicao_id)]
            remissoes = [dict(r) for r in session.run(cypher_rem, urn=urn_fragmento, edicao_id=edicao_id)]
            sumulas = [dict(r) for r in session.run(cypher_sum, urn=urn_fragmento)]
        return {"pais": pais, "filhos": filhos, "remissoes": remissoes, "sumulas": sumulas}

    def compare_editions(
        self, urn_fragmento: str, edicao_a: str, edicao_b: str
    ) -> dict[str, Any]:
        va = self.get_dispositivo(urn_fragmento, edicao_a)
        vb = self.get_dispositivo(urn_fragmento, edicao_b)
        return {
            "urn_fragmento": urn_fragmento,
            "edicao_a": edicao_a,
            "edicao_b": edicao_b,
            "versao_a": va,
            "versao_b": vb,
            "alterado": (va.get("texto_integral") if va else None)
            != (vb.get("texto_integral") if vb else None)
            or (va.get("status") if va else None) != (vb.get("status") if vb else None),
        }


class InMemoryGraphStore(GraphStore):
    """Implementação em memória com Okapi BM25, similaridade de cosseno e grafo temporal."""

    def __init__(self) -> None:
        self.edicoes: dict[str, EdicaoVadeMecum] = {}
        self.normas: dict[str, NormaSpec] = {}
        self.dispositivos: dict[str, dict[str, Any]] = {}
        self.versoes: dict[str, dict[str, Any]] = {}
        self.edicao_versoes: dict[str, set[str]] = {}
        self.remissoes: list[RemissaoExtraida] = []
        self.sumulas: dict[str, Sumula] = {}

    def init_schema(self, embedding_dim: int = 768) -> None:
        return None

    def close(self) -> None:
        return None

    def upsert_edicao(self, edicao: EdicaoVadeMecum) -> None:
        self.edicoes[edicao.id_edicao] = edicao
        self.edicao_versoes.setdefault(edicao.id_edicao, set())

    def list_edicoes(self) -> list[dict[str, Any]]:
        out = []
        for ed_id, ed in self.edicoes.items():
            out.append(
                {
                    "id_edicao": ed_id,
                    "descricao": ed.descricao,
                    "data_corte": ed.data_corte.isoformat(),
                    "origem": ed.origem,
                    "total_dispositivos": len(self.edicao_versoes.get(ed_id, set())),
                }
            )
        return sorted(out, key=lambda x: (x["data_corte"], x["id_edicao"]), reverse=True)

    def get_latest_edicao_id(self) -> str | None:
        eds = self.list_edicoes()
        return eds[0]["id_edicao"] if eds else None

    def upsert_norma(self, spec: NormaSpec) -> None:
        self.normas[spec.urn_lex] = spec

    def get_edition_version_map(
        self, edicao_id: str, norma_urn: str | None = None
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for vid in self.edicao_versoes.get(edicao_id, set()):
            v = self.versoes[vid]
            if norma_urn is None or v["norma_urn"] == norma_urn:
                result[v["urn_fragmento"]] = v
        return result

    def upsert_dispositivo_versao(
        self,
        edicao_id: str,
        spec: NormaSpec,
        disp: DispositivoParseado,
        id_versao: str,
        vigencia_inicio: str,
        embedding: list[float] | None = None,
        previous_id_versao: str | None = None,
    ) -> None:
        self.dispositivos[disp.urn_fragmento] = {
            "urn_fragmento": disp.urn_fragmento,
            "norma_urn": spec.urn_lex,
            "tipo": disp.tipo.value,
            "rotulo": disp.rotulo,
            "pai_urn": disp.pai_urn,
            "ordem_sequencial": disp.ordem_sequencial,
        }
        self.versoes[id_versao] = {
            "id_versao": id_versao,
            "urn_fragmento": disp.urn_fragmento,
            "norma_urn": spec.urn_lex,
            "norma_codigo": spec.codigo,
            "norma_nome": spec.nome,
            "rotulo": disp.rotulo,
            "texto_integral": disp.texto_integral,
            "texto_contextualizado": disp.texto_contextualizado,
            "caminho_hierarquico": list(disp.caminho_hierarquico),
            "hash_conteudo": disp.hash_conteudo,
            "status": disp.status.value,
            "nota_legislativa": disp.nota_legislativa,
            "vigencia_inicio": vigencia_inicio,
            "vigencia_fim": None,
            "embedding": embedding,
            "previous_id_versao": previous_id_versao,
        }
        self.edicao_versoes.setdefault(edicao_id, set()).add(id_versao)

    def link_existing_versao_to_edicao(self, edicao_id: str, id_versao: str) -> None:
        if id_versao in self.versoes:
            self.edicao_versoes.setdefault(edicao_id, set()).add(id_versao)

    def mark_versao_ended(self, id_versao: str, vigencia_fim: str) -> None:
        if id_versao in self.versoes:
            self.versoes[id_versao]["vigencia_fim"] = vigencia_fim

    def upsert_remissoes(self, remissoes: list[RemissaoExtraida]) -> None:
        existing = {(r.origem_urn, r.destino_urn, r.tipo) for r in self.remissoes}
        for r in remissoes:
            k = (r.origem_urn, r.destino_urn, r.tipo)
            if k not in existing:
                existing.add(k)
                self.remissoes.append(r)

    def upsert_sumulas(self, sumulas: list[Sumula]) -> None:
        for s in sumulas:
            self.sumulas[s.id_sumula] = s

    def _candidates(
        self, edicao_id: str, norma_codigo: str | None, include_revoked: bool
    ) -> list[dict[str, Any]]:
        out = []
        for vid in self.edicao_versoes.get(edicao_id, set()):
            v = self.versoes[vid]
            if norma_codigo and v["norma_codigo"].lower() != norma_codigo.lower():
                continue
            if not include_revoked and v["status"] == StatusVigencia.REVOGADO.value:
                continue
            out.append(v)
        return out

    def lexical_search(
        self,
        query: str,
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]:
        """Okapi BM25 puro em Python para busca léxica local/offline."""
        q_tokens = _tokenize_pt(query)
        if not q_tokens:
            return []
        docs = self._candidates(edicao_id, norma_codigo, include_revoked)
        if not docs:
            return []

        tokenized = [
            _tokenize_pt(
                f"{d['norma_codigo']} {d['norma_nome']} {d['rotulo']} {d['texto_integral']}"
            )
            for d in docs
        ]
        n_docs = len(docs)
        avgdl = sum(len(t) for t in tokenized) / max(n_docs, 1)
        df: Counter[str] = Counter()
        for toks in tokenized:
            for term in set(toks):
                df[term] += 1

        k1 = 1.5
        b = 0.75
        scored: list[tuple[float, dict[str, Any]]] = []
        for doc, toks in zip(docs, tokenized):
            tf = Counter(toks)
            dl = len(toks)
            score = 0.0
            for term in q_tokens:
                if tf[term] == 0:
                    continue
                idf = math.log(1 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                denom = tf[term] + k1 * (1 - b + b * (dl / max(avgdl, 1.0)))
                score += idf * ((tf[term] * (k1 + 1)) / denom)
            if score > 0:
                item = dict(doc)
                item["score"] = score
                scored.append((score, item))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def vector_search(
        self,
        query_embedding: list[float],
        edicao_id: str,
        limit: int = 15,
        norma_codigo: str | None = None,
        include_revoked: bool = False,
    ) -> list[dict[str, Any]]:
        docs = self._candidates(edicao_id, norma_codigo, include_revoked)
        scored: list[tuple[float, dict[str, Any]]] = []
        for doc in docs:
            emb = doc.get("embedding")
            if not emb:
                continue
            sim = _cosine_similarity(query_embedding, emb)
            if sim > 0:
                item = dict(doc)
                item["score"] = sim
                scored.append((sim, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def get_dispositivo(
        self, urn_fragmento: str, edicao_id: str
    ) -> dict[str, Any] | None:
        for vid in self.edicao_versoes.get(edicao_id, set()):
            v = self.versoes[vid]
            if v["urn_fragmento"] == urn_fragmento:
                return dict(v)
        return None

    def expand_context(
        self, urn_fragmento: str, edicao_id: str, depth: int = 1
    ) -> dict[str, Any]:
        # 1. Cadeia ascendente
        pais: list[dict[str, Any]] = []
        curr = self.dispositivos.get(urn_fragmento)
        ancestors = {urn_fragmento}
        while curr and curr.get("pai_urn"):
            pai_urn = curr["pai_urn"]
            ancestors.add(pai_urn)
            vp = self.get_dispositivo(pai_urn, edicao_id)
            if vp:
                pais.append(
                    {"urn": pai_urn, "rotulo": vp["rotulo"], "texto": vp["texto_integral"]}
                )
            curr = self.dispositivos.get(pai_urn)

        # 1b. Filhos diretos (parágrafos / incisos subordinados)
        filhos_raw = [
            d for d in self.dispositivos.values() if d.get("pai_urn") == urn_fragmento
        ]
        filhos_raw.sort(key=lambda d: int(d.get("ordem_sequencial") or 0))
        filhos: list[dict[str, Any]] = []
        for fd in filhos_raw[:16]:
            vf = self.get_dispositivo(fd["urn_fragmento"], edicao_id)
            if vf:
                filhos.append(
                    {
                        "urn": fd["urn_fragmento"],
                        "rotulo": vf["rotulo"],
                        "texto": vf["texto_integral"],
                        "status": vf["status"],
                    }
                )

        # 2. Remissões (BFS até depth)
        remissoes_out: list[dict[str, Any]] = []
        visited = {urn_fragmento}
        frontier = {urn_fragmento}
        for _ in range(max(1, min(depth, 2))):
            next_frontier: set[str] = set()
            for r in self.remissoes:
                if r.origem_urn in frontier and r.destino_urn not in visited:
                    visited.add(r.destino_urn)
                    next_frontier.add(r.destino_urn)
                    vd = self.get_dispositivo(r.destino_urn, edicao_id)
                    if vd:
                        remissoes_out.append(
                            {
                                "destino_urn": r.destino_urn,
                                "rotulo": f"{vd['norma_codigo']} - {vd['rotulo']}",
                                "texto": vd["texto_integral"],
                                "status": vd["status"],
                            }
                        )
                    elif r.destino_urn in self.normas:
                        n = self.normas[r.destino_urn]
                        remissoes_out.append(
                            {
                                "destino_urn": r.destino_urn,
                                "rotulo": n.codigo,
                                "texto": n.nome,
                                "status": "NORMA_REFERENCIADA",
                            }
                        )
            frontier = next_frontier

        # 3. Súmulas ligadas ao dispositivo ou a seus pais
        sumulas_out: list[dict[str, Any]] = []
        for s in self.sumulas.values():
            if any(u in ancestors for u in s.dispositivos_relacionados):
                sumulas_out.append(
                    {
                        "id_sumula": s.id_sumula,
                        "tribunal": s.tribunal,
                        "vinculante": s.vinculante,
                        "enunciado": s.enunciado,
                        "status": s.status,
                    }
                )

        return {"pais": pais, "filhos": filhos, "remissoes": remissoes_out, "sumulas": sumulas_out}

    def compare_editions(
        self, urn_fragmento: str, edicao_a: str, edicao_b: str
    ) -> dict[str, Any]:
        va = self.get_dispositivo(urn_fragmento, edicao_a)
        vb = self.get_dispositivo(urn_fragmento, edicao_b)
        return {
            "urn_fragmento": urn_fragmento,
            "edicao_a": edicao_a,
            "edicao_b": edicao_b,
            "versao_a": va,
            "versao_b": vb,
            "alterado": (va.get("texto_integral") if va else None)
            != (vb.get("texto_integral") if vb else None)
            or (va.get("status") if va else None) != (vb.get("status") if vb else None),
        }
