"""Extrator determinístico de remissões jurídicas e alterações legislativas.

Identifica automaticamente:
1. Remissões externas para normas conhecidas do catálogo (ex.: "art. 156-A da Constituição Federal",
   "Lei Complementar nº 214, de 2025", "art. 173 do CTN") -> aresta REMITE_A / CITA.
2. Remissões internas dentro da mesma norma (ex.: "nos termos do art. 150", "previsto no art. 5º, § 1º")
   -> aresta REMITE_A.
3. Notas de alteração/revogação legislativa (ex.: "(Redação dada pela EC nº 132/2023)",
   "(Revogado pela Lei Complementar nº 227/2026)") -> aresta ALTERA / REVOGA_PARCIAL.
"""

from __future__ import annotations

import re

from vade_mecum.catalog import CATALOGO_NORMAS, mapa_urn_por_numero
from vade_mecum.models import DispositivoParseado, NormaSpec, RemissaoExtraida, TipoRelacao

# Padrão: "art. 156-A da Constituição Federal" / "art. 173 do CTN" / "art. 12 da Lei Complementar nº 214"
RE_EXT_ART_NORM = re.compile(
    r"art\.?\s*(\d+(?:\.\d+)?(?:\-[A-Za-z]+)?)[º°o]?"
    r"(?:,?\s*§\s*(\d+(?:\-[A-Za-z]+)?)[º°o]?)?"
    r"\s+(?:da|do|de)\s+"
    r"(Constitui[çc][ãa]o(?:\s+Federal)?|CF(?:/88)?|CTN|C[óo]digo\s+Tribut[áa]rio\s+Nacional|"
    r"C[óo]digo\s+Civil|CC(?:/02|/2002)?|CPC(?:/15|/2015)?|C[óo]digo\s+de\s+Processo\s+Civil|"
    r"CLT|CDC|ECA|LINDB|"
    r"(?:Lei\s+Complementar|LC|LCP|Lei|Emenda\s+Constitucional|EC|Decreto\-Lei)\s*(?:n[º°o]\s*)?(\d+(?:\.\d+)?))",
    re.IGNORECASE,
)

# Padrão: citação direta de norma sem artigo específico ("Lei Complementar nº 214, de 2025")
RE_NORM_DIRECT = re.compile(
    r"\b(Lei\s+Complementar|LC|LCP|Emenda\s+Constitucional|EC|Decreto\-Lei|Lei)\s*"
    r"(?:n[º°o]\s*)?(\d+(?:\.\d+)?)(?:\s*(?:/|,?\s*de\s*)\s*(\d{4}))?",
    re.IGNORECASE,
)

# Padrão: remissão interna simples ("art. 150", "art. 156-A, § 1º")
RE_INT_ART = re.compile(
    r"\barts?\.?\s*(\d+(?:\.\d+)?(?:\-[A-Za-z]+)?)[º°o]?"
    r"(?:,?\s*§\s*(\d+(?:\-[A-Za-z]+)?)[º°o]?)?",
    re.IGNORECASE,
)

# Notas de alteração/revogação
RE_NOTA_MOD = re.compile(
    r"\((Reda[çc][ãa]o dada|Inclu[íi]d[oa]|Acrescid[oa]|Alterad[oa]|Revogad[oa])\s+pel[oa]\s+"
    r"(Emenda\s+Constitucional|EC|Lei\s+Complementar|LC|Lei|Decreto\-Lei)\s*(?:n[º°o]\s*)?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _normalize_tipo_norma(raw_tipo: str) -> str:
    t = raw_tipo.lower().strip()
    if "complementar" in t or t in {"lc", "lcp"}:
        return "lc"
    if "emenda" in t or t == "ec":
        return "ec"
    if "decreto" in t:
        return "decreto-lei"
    return "lei"


def _resolve_norma_by_label(label: str, numero: str | None = None) -> NormaSpec | None:
    lbl = label.lower().strip()
    if "constitui" in lbl or lbl.startswith("cf"):
        return next((n for n in CATALOGO_NORMAS if n.codigo == "CF88"), None)
    if "tribut" in lbl or lbl == "ctn":
        return next((n for n in CATALOGO_NORMAS if n.codigo == "CTN"), None)
    if "processo civil" in lbl or lbl.startswith("cpc"):
        return next((n for n in CATALOGO_NORMAS if n.codigo == "CPC"), None)
    if "civil" in lbl or lbl.startswith("cc"):
        return next((n for n in CATALOGO_NORMAS if n.codigo == "CC"), None)
    if lbl in {"clt", "cdc", "eca", "lindb"}:
        return next((n for n in CATALOGO_NORMAS if n.codigo.lower() == lbl), None)

    if numero:
        tipo = _normalize_tipo_norma(label)
        num_clean = numero.replace(".", "")
        return mapa_urn_por_numero().get((tipo, num_clean))
    return None


def _build_fragment_urn(norma_urn: str, art_num: str, par_num: str | None = None) -> str:
    art_clean = art_num.replace(".", "").lower()
    frag = f"{norma_urn}!art{art_clean}"
    if par_num:
        frag = f"{frag}_par{par_num.lower()}"
    return frag


def extrair_remissoes(
    dispositivos: list[DispositivoParseado],
    norma_atual: NormaSpec,
) -> list[RemissaoExtraida]:
    """Extrai arestas de remissão, citação e alteração legislativa para todos os dispositivos."""
    remissoes: list[RemissaoExtraida] = []
    seen: set[tuple[str, str, TipoRelacao]] = set()
    urns_internas = {d.urn_fragmento for d in dispositivos}

    def _add(origem: str, destino: str, tipo: TipoRelacao, trecho: str, confianca: float = 1.0) -> None:
        if origem == destino:
            return
        key = (origem, destino, tipo)
        if key not in seen:
            seen.add(key)
            remissoes.append(
                RemissaoExtraida(
                    origem_urn=origem,
                    destino_urn=destino,
                    tipo=tipo,
                    trecho_evidencia=trecho[:160],
                    confianca=confianca,
                )
            )

    for disp in dispositivos:
        texto = disp.texto_integral
        matched_spans: list[tuple[int, int]] = []

        # 1. Notas legislativas de alteração/revogação
        for m in RE_NOTA_MOD.finditer(texto):
            acao = m.group(1).lower()
            tipo_raw = m.group(2)
            num_raw = m.group(3)
            norma_mod = _resolve_norma_by_label(tipo_raw, num_raw)
            if norma_mod:
                rel = TipoRelacao.REVOGA_PARCIAL if "revog" in acao else TipoRelacao.ALTERA
                _add(norma_mod.urn_lex, disp.urn_fragmento, rel, m.group(0), confianca=0.98)
            matched_spans.append(m.span())

        # 2. Remissões explícitas a artigos de outras normas
        for m in RE_EXT_ART_NORM.finditer(texto):
            art_num = m.group(1)
            par_num = m.group(2)
            norma_label = m.group(3)
            norma_num = m.group(4)
            alvo_norma = _resolve_norma_by_label(norma_label, norma_num)
            if alvo_norma:
                destino = _build_fragment_urn(alvo_norma.urn_lex, art_num, par_num)
                _add(disp.urn_fragmento, destino, TipoRelacao.REMITE_A, m.group(0), confianca=0.95)
            matched_spans.append(m.span())

        # 3. Citações diretas a normas do catálogo (sem artigo específico)
        for m in RE_NORM_DIRECT.finditer(texto):
            if any(s <= m.start() < e for s, e in matched_spans):
                continue
            alvo_norma = _resolve_norma_by_label(m.group(1), m.group(2))
            if alvo_norma and alvo_norma.urn_lex != norma_atual.urn_lex:
                _add(disp.urn_fragmento, alvo_norma.urn_lex, TipoRelacao.CITA, m.group(0), confianca=0.9)

        # 4. Remissões internas dentro da própria norma
        for m in RE_INT_ART.finditer(texto):
            if any(s <= m.start() < e for s, e in matched_spans):
                continue
            art_num = m.group(1)
            par_num = m.group(2)
            destino = _build_fragment_urn(norma_atual.urn_lex, art_num, par_num)
            # Valida se o artigo existe na própria norma (evita falsos positivos de citações externas não mapeadas)
            art_base = _build_fragment_urn(norma_atual.urn_lex, art_num, None)
            if destino in urns_internas:
                _add(disp.urn_fragmento, destino, TipoRelacao.REMITE_A, m.group(0), confianca=0.9)
            elif art_base in urns_internas:
                _add(disp.urn_fragmento, art_base, TipoRelacao.REMITE_A, m.group(0), confianca=0.85)

    return remissoes
