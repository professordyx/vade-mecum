"""Conjunto de ferramentas (Function Calling) expostas ao agente Gemini."""

from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import Any

from vade_mecum.catalog import CATALOGO_NORMAS
from vade_mecum.graph.store import GraphStore
from vade_mecum.graph.taxonomy import resolve_category
from vade_mecum.models import StatusVigencia
from vade_mecum.search.hybrid import HybridLegalRetriever

_NORMAS_BY_URN = {n.urn_lex: n for n in CATALOGO_NORMAS}
_NORMAS_BY_CODE = {n.codigo.upper(): n for n in CATALOGO_NORMAS}


def _lexml_url(urn: str) -> str:
    return f"https://www.lexml.gov.br/urn/{urn.split('!')[0]}"


def _sumula_official_url(tribunal: str, numero: int, vinculante: bool = False) -> str:
    if tribunal.upper() == "STF":
        if vinculante:
            return f"https://jurisprudencia.stf.jus.br/pages/search/seq-sumula{numero}/false"
        return "https://jurisprudencia.stf.jus.br/"
    return f"https://scon.stj.jus.br/SCON/sumstj/toc.jsp?livre={numero}"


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
        self.retrieved_devices: dict[str, dict[str, Any]] = {}
        self.retrieved_relations: list[dict[str, str]] = []
        self.retrieved_sumulas: dict[str, dict[str, Any]] = {}

    def reset_tracking(self) -> None:
        self.retrieved_urns.clear()
        self.revoked_or_vetoed_urns.clear()
        self.used_editions.clear()
        self.retrieved_devices.clear()
        self.retrieved_relations.clear()
        self.retrieved_sumulas.clear()

    def _track_device(
        self,
        urn: str,
        status: str,
        edicao: str,
        *,
        norma_urn: str = "",
        norma_codigo: str = "",
        norma_nome: str = "",
        rotulo: str = "",
        texto: str = "",
    ) -> None:
        self.retrieved_urns.add(urn)
        self.used_editions.add(edicao)
        if status in {StatusVigencia.REVOGADO.value, StatusVigencia.VETADO.value}:
            self.revoked_or_vetoed_urns[urn] = status
        base_urn = norma_urn or urn.split("!")[0]
        spec = _NORMAS_BY_URN.get(base_urn) or _NORMAS_BY_CODE.get(norma_codigo.upper())
        self.retrieved_devices[urn] = {
            "urn_fragmento": urn,
            "norma_urn": base_urn,
            "norma_codigo": norma_codigo or (spec.codigo if spec else "NORMA"),
            "norma_nome": norma_nome or (spec.nome if spec else base_urn),
            "rotulo": rotulo or urn.split("!")[-1],
            "status": status,
            "snippet": texto[:220],
            "url_planalto": spec.url_planalto if spec else "",
            "url_lexml": _lexml_url(base_urn),
        }

    def _track_relation(
        self,
        source_id: str,
        source_label: str,
        target_id: str,
        target_label: str,
        rel_type: str,
        target_group: str = "remissao",
        target_snippet: str = "",
    ) -> None:
        key = (source_id, target_id, rel_type)
        if any(
            (r["source_id"], r["target_id"], r["rel_type"]) == key
            for r in self.retrieved_relations
        ):
            return
        self.retrieved_relations.append(
            {
                "source_id": source_id,
                "source_label": source_label,
                "target_id": target_id,
                "target_label": target_label,
                "rel_type": rel_type,
                "target_group": target_group,
                "target_snippet": target_snippet[:200],
            }
        )

    def build_sources_and_graph(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Consolida fontes oficiais com links (Planalto/LexML/Tribunais) e subgrafo de conexões entre leis."""
        fontes_by_norm: dict[str, dict[str, Any]] = {}
        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, str]] = []
        edge_keys: set[tuple[str, str, str]] = set()

        def _add_edge(src: str, dst: str, label: str) -> None:
            k = (src, dst, label)
            if src != dst and k not in edge_keys:
                edge_keys.add(k)
                edges.append({"source": src, "target": dst, "label": label})

        # 1. Agrupa dispositivos recuperados por Norma com links oficiais
        for urn, dev in self.retrieved_devices.items():
            n_urn = dev["norma_urn"]
            n_code = dev["norma_codigo"]
            if n_urn not in fontes_by_norm:
                fontes_by_norm[n_urn] = {
                    "tipo": "legislacao",
                    "codigo": n_code,
                    "nome": dev["norma_nome"],
                    "urn_lex": n_urn,
                    "url_oficial": dev["url_planalto"] or dev["url_lexml"],
                    "url_lexml": dev["url_lexml"],
                    "dispositivos": [],
                }
            fontes_by_norm[n_urn]["dispositivos"].append(
                {
                    "urn_fragmento": urn,
                    "rotulo": dev["rotulo"],
                    "status": dev["status"],
                }
            )
            nodes[urn] = {
                "id": urn,
                "label": f"{n_code} {dev['rotulo']}",
                "group": "center",
                "category": resolve_category(n_code),
                "norma_codigo": n_code,
                "status": dev["status"],
                "snippet": dev["snippet"],
                "url": dev["url_planalto"] or dev["url_lexml"],
            }

        # 2. Adiciona conexões de remissão, hierarquia e súmulas no grafo consolidado
        resumo_relacoes: list[dict[str, str]] = []
        for rel in self.retrieved_relations:
            src = rel["source_id"]
            dst = rel["target_id"]
            rtype = rel["rel_type"]
            tgroup = rel["target_group"]

            if src not in nodes:
                is_sum = rtype == "INTERPRETA"
                src_base = src.split("!")[0]
                spec_src = _NORMAS_BY_URN.get(src_base)
                nodes[src] = {
                    "id": src,
                    "label": rel["source_label"],
                    "group": "sumula" if is_sum else "parent",
                    "category": resolve_category(spec_src.codigo if spec_src else "", is_sumula=is_sum),
                    "status": "ATIVA",
                    "snippet": "",
                    "url": "",
                }
            if dst not in nodes:
                base_dst = dst.split("!")[0]
                spec_dst = _NORMAS_BY_URN.get(base_dst)
                dst_code = spec_dst.codigo if spec_dst else ""
                raw_lbl = rel["target_label"]
                pretty_lbl = (
                    f"{dst_code} {raw_lbl}"
                    if dst_code and not raw_lbl.upper().startswith(dst_code.upper())
                    else raw_lbl
                )
                nodes[dst] = {
                    "id": dst,
                    "label": pretty_lbl,
                    "group": tgroup,
                    "category": resolve_category(dst_code, is_sumula=(tgroup == "sumula")),
                    "norma_codigo": dst_code,
                    "status": "VIGENTE",
                    "snippet": rel["target_snippet"],
                    "url": spec_dst.url_planalto if spec_dst else (_lexml_url(base_dst) if dst.startswith("urn:") else ""),
                }
                # Também inclui norma referenciada na lista de fontes se estiver no catálogo
                if spec_dst and spec_dst.urn_lex not in fontes_by_norm:
                    fontes_by_norm[spec_dst.urn_lex] = {
                        "tipo": "legislacao_conectada",
                        "codigo": spec_dst.codigo,
                        "nome": spec_dst.nome,
                        "urn_lex": spec_dst.urn_lex,
                        "url_oficial": spec_dst.url_planalto,
                        "url_lexml": _lexml_url(spec_dst.urn_lex),
                        "dispositivos": [],
                    }
            _add_edge(src, dst, rtype)
            resumo_relacoes.append(
                {
                    "origem": rel["source_label"],
                    "origem_id": src,
                    "relacao": rtype,
                    "destino": rel["target_label"],
                    "destino_id": dst,
                }
            )

        # 3. Inclui Súmulas como fontes oficiais com links dos tribunais
        fontes = list(fontes_by_norm.values())
        for sid, sdata in self.retrieved_sumulas.items():
            tribunal = sdata.get("tribunal", "STF")
            is_sv = "-SV-" in sid.upper()
            num_part = sid.split("-")[-1]
            numero = int(num_part) if num_part.isdigit() else 0
            fontes.append(
                {
                    "tipo": "sumula",
                    "codigo": sid,
                    "nome": f"Súmula {'Vinculante ' if is_sv else ''}{numero} ({tribunal})",
                    "urn_lex": sid,
                    "url_oficial": _sumula_official_url(tribunal, numero, is_sv),
                    "url_lexml": "",
                    "dispositivos": [],
                    "enunciado": sdata.get("enunciado", ""),
                }
            )

        # 4. Conexões de alto nível entre Normas (visão macro lei <-> lei)
        normas_edges: list[dict[str, str]] = []
        seen_norm_edges: set[tuple[str, str, str]] = set()
        for rel in self.retrieved_relations:
            src_code = (
                self.retrieved_devices.get(rel["source_id"], {}).get("norma_codigo")
                or rel["source_label"].split()[0]
            )
            dst_base = rel["target_id"].split("!")[0]
            dst_spec = _NORMAS_BY_URN.get(dst_base)
            dst_code = (
                self.retrieved_devices.get(rel["target_id"], {}).get("norma_codigo")
                or (dst_spec.codigo if dst_spec else rel["target_label"].split()[0])
            )
            nk = (src_code, rel["rel_type"], dst_code)
            if src_code and dst_code and nk not in seen_norm_edges:
                seen_norm_edges.add(nk)
                normas_edges.append(
                    {"origem": src_code, "relacao": rel["rel_type"], "destino": dst_code}
                )

        grafo_conexoes = {
            "nodes": list(nodes.values())[:24],
            "edges": edges[:36],
            "resumo_relacoes": resumo_relacoes[:14],
            "conexoes_entre_leis": normas_edges[:12],
        }
        return fontes, grafo_conexoes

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
            self._track_device(
                h.urn_fragmento,
                h.status.value,
                h.edicao,
                norma_urn=h.norma_urn,
                norma_codigo=h.norma_codigo,
                norma_nome=h.norma_nome,
                rotulo=h.rotulo,
                texto=h.texto_integral,
            )
            src_label = f"{h.norma_codigo} {h.rotulo}"
            for rem in h.remissoes:
                dest_urn = rem.get("destino_urn")
                if dest_urn:
                    self.retrieved_urns.add(dest_urn)
                    self._track_relation(
                        h.urn_fragmento,
                        src_label,
                        dest_urn,
                        rem.get("rotulo") or dest_urn,
                        "REMITE_A" if "!" in dest_urn else "CITA",
                        target_group="remissao" if "!" in dest_urn else "norma",
                        target_snippet=rem.get("texto", ""),
                    )
            for s in h.sumulas:
                sid = s.get("id_sumula")
                if sid:
                    self.retrieved_sumulas[sid] = s
                    self._track_relation(
                        sid,
                        sid,
                        h.urn_fragmento,
                        src_label,
                        "INTERPRETA",
                        target_group="center",
                        target_snippet=s.get("enunciado", ""),
                    )
            spec_h = _NORMAS_BY_URN.get(h.norma_urn)
            resultados.append(
                {
                    "urn_fragmento": h.urn_fragmento,
                    "norma": f"{h.norma_codigo} - {h.norma_nome}",
                    "url_oficial": spec_h.url_planalto if spec_h else _lexml_url(h.norma_urn),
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
        self._track_device(
            urn_fragmento,
            doc["status"],
            resolved,
            norma_urn=doc.get("norma_urn", ""),
            norma_codigo=doc.get("norma_codigo", ""),
            norma_nome=doc.get("norma_nome", ""),
            rotulo=doc.get("rotulo", ""),
            texto=doc.get("texto_integral", ""),
        )
        ctx = self.store.expand_context(urn_fragmento, resolved, depth=1)
        filhos = ctx.get("filhos", [])
        for f in filhos:
            if f.get("urn"):
                self._track_device(
                    f["urn"],
                    f.get("status", "VIGENTE"),
                    resolved,
                    norma_urn=doc.get("norma_urn", ""),
                    norma_codigo=doc.get("norma_codigo", ""),
                    norma_nome=doc.get("norma_nome", ""),
                    rotulo=f.get("rotulo", ""),
                    texto=f.get("texto", ""),
                )
        return {"encontrado": True, "edicao": resolved, "dispositivo": doc, "filhos": filhos}

    def navegar_grafo_remissoes(
        self, urn_fragmento: str, edicao: str = "live", profundidade: int = 1
    ) -> dict[str, Any]:
        """Navega no grafo de conhecimento a partir de um dispositivo para obter caput pai, remissões e súmulas."""
        resolved = self.retriever.resolve_edicao(edicao or self.default_edition)
        prof = max(1, min(int(profundidade), 2))
        ctx = self.store.expand_context(urn_fragmento, resolved, depth=prof)
        self.retrieved_urns.add(urn_fragmento)
        self.used_editions.add(resolved)
        dev_orig = self.retrieved_devices.get(urn_fragmento)
        orig_label = (
            f"{dev_orig['norma_codigo']} {dev_orig['rotulo']}"
            if dev_orig
            else urn_fragmento.split("!")[-1]
        )
        for p in ctx.get("pais", []):
            if p.get("urn"):
                self._track_relation(
                    p["urn"],
                    p.get("rotulo") or p["urn"],
                    urn_fragmento,
                    orig_label,
                    "PAI_DE",
                    target_group="center",
                    target_snippet=p.get("texto", ""),
                )
        for f in ctx.get("filhos", []):
            if f.get("urn"):
                self.retrieved_urns.add(f["urn"])
                self._track_relation(
                    urn_fragmento,
                    orig_label,
                    f["urn"],
                    f.get("rotulo") or f["urn"],
                    "PAI_DE",
                    target_group="remissao",
                    target_snippet=f.get("texto", ""),
                )
        for r in ctx.get("remissoes", []):
            dest_urn = r.get("destino_urn")
            if dest_urn:
                self.retrieved_urns.add(dest_urn)
                self._track_relation(
                    urn_fragmento,
                    orig_label,
                    dest_urn,
                    r.get("rotulo") or dest_urn,
                    "REMITE_A" if "!" in dest_urn else "CITA",
                    target_group="remissao" if "!" in dest_urn else "norma",
                    target_snippet=r.get("texto", ""),
                )
        for s in ctx.get("sumulas", []):
            sid = s.get("id_sumula")
            if sid:
                self.retrieved_sumulas[sid] = s
                self._track_relation(
                    sid,
                    sid,
                    urn_fragmento,
                    orig_label,
                    "INTERPRETA",
                    target_group="center",
                    target_snippet=s.get("enunciado", ""),
                )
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
