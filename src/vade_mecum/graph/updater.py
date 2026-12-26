"""Motor de versionamento temporal e atualização incremental por URN + SHA-256.

Permite publicar novas versões do Vade Mecum (ex.: v2026.2 -> v2027.1-fev ou snapshots semanais)
calculando o delta exato por dispositivo:
- INALTERADO: reaproveita o nó VersaoDispositivo existente (ZERO re-embedding!).
- ALTERADO: encerra vigência da versão anterior, cria nova VersaoDispositivo com aresta SUCEDE_VERSAO e reindexa apenas o delta.
- ADICIONADO: cria novo Dispositivo + VersaoDispositivo e gera embedding.
- REVOGADO: preserva o histórico no grafo com status REVOGADO para consultas temporais e alertas.
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable
from typing import Protocol

from vade_mecum.graph.store import GraphStore
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.models import (
    DiffItem,
    DiffReport,
    DispositivoParseado,
    EdicaoVadeMecum,
    NormaParseada,
    StatusVigencia,
    Sumula,
)


class EmbeddingProvider(Protocol):
    """Protocolo mínimo para provedores de embeddings (Gemini ou mock em testes)."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class VadeMecumUpdater:
    """Orquestra ingestão inicial e atualizações incrementais de novas versões do Vade Mecum."""

    def __init__(
        self,
        store: GraphStore,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self.store = store
        self.embedder = embedder

    @staticmethod
    def _build_version_id(urn_fragmento: str, hash_conteudo: str) -> str:
        return f"{urn_fragmento}@{hash_conteudo[:12]}"

    def apply_edition(
        self,
        edicao: EdicaoVadeMecum,
        normas: list[NormaParseada],
        previous_edition_id: str | None = None,
        sumulas: list[Sumula] | None = None,
        on_progress: Callable[[str, int, int, str], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> DiffReport:
        """Publica uma nova edição do Vade Mecum de forma incremental e retorna o DiffReport."""
        if previous_edition_id is None:
            latest = self.store.get_latest_edicao_id()
            if latest and latest != edicao.id_edicao:
                previous_edition_id = latest

        # Calcula hash do snapshot consolidado
        snapshot_hash = hashlib.sha256(
            "|".join(sorted(f"{n.spec.urn_lex}:{n.hash_norma}" for n in normas)).encode("utf-8")
        ).hexdigest()
        edicao.hash_snapshot = snapshot_hash
        self.store.upsert_edicao(edicao)

        report = DiffReport(
            edicao_anterior=previous_edition_id,
            edicao_nova=edicao.id_edicao,
        )

        # Fila de dispositivos novos/alterados que precisam de embedding
        to_upsert: list[tuple[NormaParseada, DispositivoParseado, str, str | None]] = []

        for norma in normas:
            self.store.upsert_norma(norma.spec)
            prev_map = (
                self.store.get_edition_version_map(previous_edition_id, norma_urn=norma.spec.urn_lex)
                if previous_edition_id
                else {}
            )
            seen_in_new: set[str] = set()

            for disp in norma.dispositivos:
                seen_in_new.add(disp.urn_fragmento)
                report.total_processados += 1
                prev = prev_map.get(disp.urn_fragmento)

                if prev and prev["hash_conteudo"] == disp.hash_conteudo:
                    # INALTERADO -> vincula nó existente sem gerar novo embedding
                    self.store.link_existing_versao_to_edicao(edicao.id_edicao, prev["id_versao"])
                    report.inalterados += 1
                    continue

                new_vid = self._build_version_id(disp.urn_fragmento, disp.hash_conteudo)

                if prev is None:
                    report.adicionados += 1
                    report.itens.append(
                        DiffItem(
                            urn_fragmento=disp.urn_fragmento,
                            norma_urn=norma.spec.urn_lex,
                            rotulo=f"{norma.spec.codigo} {disp.rotulo}",
                            mudanca="ADICIONADO",
                            texto_novo=disp.texto_integral,
                            nota_legislativa=disp.nota_legislativa,
                        )
                    )
                    to_upsert.append((norma, disp, new_vid, None))
                else:
                    # Encerra vigência da versão anterior
                    self.store.mark_versao_ended(prev["id_versao"], edicao.data_corte.isoformat())
                    if (
                        disp.status == StatusVigencia.REVOGADO
                        and prev["status"] != StatusVigencia.REVOGADO.value
                    ):
                        mudanca = "REVOGADO"
                        report.revogados += 1
                    else:
                        mudanca = "ALTERADO"
                        report.alterados += 1
                    report.itens.append(
                        DiffItem(
                            urn_fragmento=disp.urn_fragmento,
                            norma_urn=norma.spec.urn_lex,
                            rotulo=f"{norma.spec.codigo} {disp.rotulo}",
                            mudanca=mudanca,
                            texto_anterior=prev["texto_integral"],
                            texto_novo=disp.texto_integral,
                            nota_legislativa=disp.nota_legislativa,
                        )
                    )
                    to_upsert.append((norma, disp, new_vid, prev["id_versao"]))

            # Detecta dispositivos que existiam na edição anterior e desapareceram (revogação/supressão)
            for urn_old, prev in prev_map.items():
                if urn_old not in seen_in_new and prev["status"] != StatusVigencia.REVOGADO.value:
                    self.store.mark_versao_ended(prev["id_versao"], edicao.data_corte.isoformat())
                    report.revogados += 1
                    report.itens.append(
                        DiffItem(
                            urn_fragmento=urn_old,
                            norma_urn=norma.spec.urn_lex,
                            rotulo=f"{norma.spec.codigo} {prev['rotulo']}",
                            mudanca="REVOGADO",
                            texto_anterior=prev["texto_integral"],
                            texto_novo=None,
                            nota_legislativa="Suprimido/Revogado na nova edição",
                        )
                    )

        # Gera embeddings em lote APENAS para o delta (novos/alterados)
        report.reembeddings_necessarios = len(to_upsert)
        embeddings: list[list[float] | None] = [None] * len(to_upsert)
        if self.embedder is not None and to_upsert:
            texts = [disp.texto_contextualizado or disp.texto_integral for _, disp, _, _ in to_upsert]
            sig = inspect.signature(self.embedder.embed_documents)
            if "on_progress" in sig.parameters:

                def _emb_cb(done: int, total: int, msg: str) -> None:
                    if should_cancel and should_cancel():
                        raise InterruptedError("Ingestão cancelada pelo usuário.")
                    if on_progress:
                        on_progress("embeddings", done, total, msg)

                embeddings = self.embedder.embed_documents(texts, on_progress=_emb_cb)  # type: ignore[call-arg]
            else:
                if on_progress:
                    on_progress("embeddings", 0, len(texts), f"Gerando {len(texts)} embeddings...")
                embeddings = self.embedder.embed_documents(texts)
                if on_progress:
                    on_progress("embeddings", len(texts), len(texts), "Embeddings gerados.")

        total_persist = len(to_upsert)
        for idx, ((norma, disp, new_vid, prev_vid), emb) in enumerate(
            zip(to_upsert, embeddings), start=1
        ):
            if should_cancel and should_cancel():
                raise InterruptedError("Ingestão cancelada pelo usuário.")
            self.store.upsert_dispositivo_versao(
                edicao_id=edicao.id_edicao,
                spec=norma.spec,
                disp=disp,
                id_versao=new_vid,
                vigencia_inicio=edicao.data_corte.isoformat(),
                embedding=emb,
                previous_id_versao=prev_vid,
            )
            if on_progress and (idx % 50 == 0 or idx == total_persist):
                on_progress(
                    "persist",
                    idx,
                    total_persist,
                    f"Gravando nós no grafo: {idx}/{total_persist} dispositivos...",
                )

        # Atualiza arestas de remissão para dispositivos novos/alterados (ou norma inteira na carga inicial)
        for n_idx, norma in enumerate(normas, start=1):
            remissoes = norma.remissoes or extrair_remissoes(norma.dispositivos, norma.spec)
            if on_progress:
                on_progress(
                    "remissoes",
                    n_idx,
                    len(normas),
                    f"Conectando {len(remissoes)} remissões de {norma.spec.codigo}...",
                )
            self.store.upsert_remissoes(remissoes)

        if sumulas:
            self.store.upsert_sumulas(sumulas)

        return report
