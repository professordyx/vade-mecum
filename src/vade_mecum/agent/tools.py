"""Conjunto de ferramentas (Function Calling) expostas ao agente Gemini."""

from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import Any

from vade_mecum.graph.store import GraphStore
from vade_mecum.models import StatusVigencia
from vade_mecum.search.hybrid import HybridLegalRetriever


class LegalAgentToolkit:
    """Ferramentas determinísticas de consulta ao grafo e rastreamento de grounding."""

    def __init__(
        self,
        store: GraphStore,
        retriever: HybridLegalRetriever,
        default_edition: str = "live",
    ) -> None:
        self.store = store
        self.retriever = retriever
        self.default_edition = default_edition
        self.retrieved_urns: set[str] = set()
        self.revoked_or_vetoed_urns: dict[str, str] = {}
        self.used_editions: set[str] = set()

    def reset_tracking(self) -> None:
        self.retrieved_urns.clear()
        self.revoked_or_vetoed_urns.clear()
        self.used_editions.clear()

    def _track_device(self, urn: str, status: str, edicao: str) -> None:
        self.retrieved_urns.add(urn)
        self.used_editions.add(edicao)
        if status in {StatusVigencia.REVOGADO.value, StatusVigencia.VETADO.value}:
            self.revoked_or_vetoed_urns[urn] = status

    def buscar_legislacao_hibrida(
        self,
        consulta: str,
        edicao: str = "live",
        norma_codigo: str = "",
        incluir_revogados: bool = False,
        limite: int = 6,
    ) -> dict[str, Any]:
        """Executa busca híbrida (léxica BM25 + semântica Gemini + expansão em grafo) no Vade Mecum.

        Args:
            consulta: Pergunta jurídica, termo técnico ou citação de artigo/lei.
            edicao: Identificador da edição do Vade Mecum (use 'live' para a mais atual).
            norma_codigo: Filtro opcional de código (ex.: CF88, CTN, LC214, LC227, CC, CPC).
            incluir_revogados: Se True, inclui dispositivos revogados na busca.
            limite: Número máximo de dispositivos retornados (1 a 12).
        """
        ed = edicao or self.default_edition
        lim = max(1, min(int(limite), 12))
        analysis, hits = self.retriever.search(
            query=consulta,
            edicao_id=ed,
            top_k=lim,
            norma_codigo=norma_codigo.strip() or None,
            include_revoked=incluir_revogados,
            expand_graph=True,
            graph_depth=1,
        )
        resultados = []
        for h in hits:
            self._track_device(h.urn_fragmento, h.status.value, h.edicao)
            for rem in h.remissoes:
                if rem.get("destino_urn"):
                    self.retrieved_urns.add(rem["destino_urn"])
            resultados.append(
                {
                    "urn_fragmento": h.urn_fragmento,
                    "norma": f"{h.norma_codigo} - {h.norma_nome}",
                    "rotulo": h.rotulo,
                    "texto_integral": h.texto_integral,
                    "status": h.status.value,
                    "nota_legislativa": h.nota_legislativa,
                    "caminho_hierarquico": h.caminho_hierarquico,
                    "contexto_pai": h.contexto_pai,
                    "remissoes": h.remissoes[:5],
                    "sumulas": h.sumulas[:4],
                    "edicao": h.edicao,
                    "scores": {
                        "final": h.score_final,
                        "lexico": h.score_lexico,
                        "semantico": h.score_semantico,
                        "grafo": h.score_grafo,
                    },
                }
            )
        return {
            "edicao_consultada": hits[0].edicao if hits else ed,
            "intencao_detectada": analysis.intent,
            "total_encontrado": len(resultados),
            "resultados": resultados,
        }

    def obter_dispositivo_exato(
        self, urn_fragmento: str, edicao: str = "live"
    ) -> dict[str, Any]:
        """Recupera o texto integral e metadados exatos de um dispositivo pela sua URN LexML."""
        resolved = self.retriever.resolve_edicao(edicao or self.default_edition)
        doc = self.store.get_dispositivo(urn_fragmento, resolved)
        if not doc:
            return {
                "encontrado": False,
                "urn_fragmento": urn_fragmento,
                "edicao": resolved,
                "mensagem": "Dispositivo não encontrado na edição especificada.",
            }
        self._track_device(urn_fragmento, doc["status"], resolved)
        return {"encontrado": True, "edicao": resolved, "dispositivo": doc}

    def navegar_grafo_remissoes(
        self, urn_fragmento: str, edicao: str = "live", profundidade: int = 1
    ) -> dict[str, Any]:
        """Navega no grafo de conhecimento a partir de um dispositivo para obter caput pai, remissões e súmulas."""
        resolved = self.retriever.resolve_edicao(edicao or self.default_edition)
        prof = max(1, min(int(profundidade), 2))
        ctx = self.store.expand_context(urn_fragmento, resolved, depth=prof)
        self.retrieved_urns.add(urn_fragmento)
        self.used_editions.add(resolved)
        for r in ctx.get("remissoes", []):
            if r.get("destino_urn"):
                self.retrieved_urns.add(r["destino_urn"])
        return {
            "urn_origem": urn_fragmento,
            "edicao": resolved,
            "profundidade": prof,
            **ctx,
        }

    def comparar_versoes_dispositivo(
        self, urn_fragmento: str, edicao_a: str, edicao_b: str
    ) -> dict[str, Any]:
        """Compara lado a lado a redação e o status de um dispositivo entre duas edições do Vade Mecum."""
        comp = self.store.compare_editions(urn_fragmento, edicao_a, edicao_b)
        va = comp.get("versao_a")
        vb = comp.get("versao_b")
        if va:
            self._track_device(urn_fragmento, va["status"], edicao_a)
        if vb:
            self._track_device(urn_fragmento, vb["status"], edicao_b)

        txt_a = (va or {}).get("texto_integral", "")
        txt_b = (vb or {}).get("texto_integral", "")
        diff_lines = list(
            difflib.unified_diff(
                txt_a.splitlines(),
                txt_b.splitlines(),
                fromfile=edicao_a,
                tofile=edicao_b,
                lineterm="",
            )
        )
        return {
            **comp,
            "diff_unificado": "\n".join(diff_lines),
        }

    def listar_edicoes_vade_mecum(self) -> dict[str, Any]:
        """Lista todas as versões/snapshots do Vade Mecum disponíveis no grafo."""
        return {"edicoes": self.store.list_edicoes()}

    def verificar_vigencia_dispositivo(
        self, urn_fragmento: str, edicao: str = "live"
    ) -> dict[str, Any]:
        """Verifica o status de vigência (VIGENTE, REVOGADO, VETADO) e notas legislativas de um dispositivo."""
        resolved = self.retriever.resolve_edicao(edicao or self.default_edition)
        doc = self.store.get_dispositivo(urn_fragmento, resolved)
        if not doc:
            return {
                "urn_fragmento": urn_fragmento,
                "edicao": resolved,
                "status": "NAO_ENCONTRADO",
            }
        self._track_device(urn_fragmento, doc["status"], resolved)
        return {
            "urn_fragmento": urn_fragmento,
            "edicao": resolved,
            "norma": f"{doc['norma_codigo']} - {doc['norma_nome']}",
            "rotulo": doc["rotulo"],
            "status": doc["status"],
            "nota_legislativa": doc.get("nota_legislativa", ""),
            "vigencia_inicio": doc.get("vigencia_inicio"),
            "vigencia_fim": doc.get("vigencia_fim"),
        }

    def as_callable_map(self) -> dict[str, Callable[..., Any]]:
        """Retorna mapa nome -> função para despacho de function calls do Gemini."""
        return {
            "buscar_legislacao_hibrida": self.buscar_legislacao_hibrida,
            "obter_dispositivo_exato": self.obter_dispositivo_exato,
            "navegar_grafo_remissoes": self.navegar_grafo_remissoes,
            "comparar_versoes_dispositivo": self.comparar_versoes_dispositivo,
            "listar_edicoes_vade_mecum": self.listar_edicoes_vade_mecum,
            "verificar_vigencia_dispositivo": self.verificar_vigencia_dispositivo,
        }

    def as_tool_list(self) -> list[Callable[..., Any]]:
        return list(self.as_callable_map().values())
