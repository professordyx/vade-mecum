"""Normalizador jurídico PT-BR e roteador de consultas (Query Router).

Reconhece siglas, códigos, referências a artigos/parágrafos/incisos (inclusive com letras como Art. 156-A)
e decide os pesos ideais entre busca léxica (BM25) e busca semântica (vetorial).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from vade_mecum.catalog import CATALOGO_NORMAS
from vade_mecum.ingestion.parser import roman_to_int
from vade_mecum.models import NormaSpec

RE_ART_QUERY = re.compile(
    r"\barts?\.?\s*(\d+(?:\.\d+)?(?:\-[A-Za-z]+)?)[º°o]?"
    r"(?:,?\s*§\s*(\d+(?:\-[A-Za-z]+)?)[º°o]?)?"
    r"(?:,?\s*(?:inc(?:iso)?\.?\s*)?([IVXLCDM]+))?",
    re.IGNORECASE,
)

# Expansões semânticas/léxicas para enriquecer consultas jurídicas em PT-BR
LEGAL_SYNONYMS: dict[str, list[str]] = {
    "ibs": ["imposto sobre bens e servicos", "LC214", "reforma tributaria"],
    "cbs": ["contribuicao social sobre bens e servicos", "LC214", "reforma tributaria"],
    "cgibs": ["comite gestor do ibs", "LC227"],
    "cg-ibs": ["comite gestor do ibs", "LC227"],
    "itcmd": ["transmissao causa mortis e doacao", "LC227"],
    "imposto seletivo": ["imposto seletivo", "LC214", "CF88"],
    "prescricao": ["prescricao", "prazo prescricional", "CTN"],
    "decadencia": ["decadencia", "prazo decadencial", "lancamento", "CTN"],
    "execucao fiscal": ["execucao fiscal", "divida ativa", "LEF"],
    "simples nacional": ["simples nacional", "microempresa", "LC123"],
}


@dataclass
class QueryAnalysis:
    raw_query: str
    normalized_lexical: str
    detected_norma: NormaSpec | None = None
    candidate_urns: list[str] = field(default_factory=list)
    intent: str = "HYBRID"  # EXACT_URN | LEXICAL_HEAVY | HYBRID | SEMANTIC_HEAVY
    lexical_weight: float = 0.5
    semantic_weight: float = 0.5


def detect_norma_in_query(query: str) -> NormaSpec | None:
    """Detecta se a consulta menciona explicitamente uma norma do catálogo."""
    q_lower = query.lower()
    # Ordena apelidos do mais específico/longo para o mais curto para evitar match parcial errado
    candidates: list[tuple[int, NormaSpec]] = []
    for norma in CATALOGO_NORMAS:
        aliases = [norma.codigo, norma.nome, *norma.apelidos]
        for alias in aliases:
            pattern = r"(?<![a-z0-9])" + re.escape(alias.lower()) + r"(?![a-z0-9])"
            if re.search(pattern, q_lower):
                candidates.append((len(alias), norma))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def analyze_query(query: str) -> QueryAnalysis:
    """Analisa a consulta do usuário, extrai URNs candidatas e define pesos da busca híbrida."""
    norma = detect_norma_in_query(query)
    candidate_urns: list[str] = []
    has_art_ref = False

    for m in RE_ART_QUERY.finditer(query):
        has_art_ref = True
        art_num = m.group(1).replace(".", "").lower()
        par_num = m.group(2).lower() if m.group(2) else None
        inc_roman = m.group(3) if m.group(3) else None

        if norma is not None:
            urn = f"{norma.urn_lex}!art{art_num}"
            if par_num:
                urn = f"{urn}_par{par_num}"
            if inc_roman:
                urn = f"{urn}_inc{roman_to_int(inc_roman)}"
            if urn not in candidate_urns:
                candidate_urns.append(urn)
            # Também inclui o artigo base como fallback
            base_urn = f"{norma.urn_lex}!art{art_num}"
            if base_urn not in candidate_urns:
                candidate_urns.append(base_urn)

    # Enriquecimento léxico controlado
    q_lower = query.lower()
    extra_terms: list[str] = []
    if norma is not None and norma.codigo.lower() not in q_lower:
        extra_terms.append(norma.codigo)
    for key, expansions in LEGAL_SYNONYMS.items():
        if re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", q_lower):
            extra_terms.extend(expansions)

    normalized_lexical = query
    if extra_terms:
        dedup = list(dict.fromkeys(extra_terms))
        normalized_lexical = f"{query} {' '.join(dedup)}"

    # Roteamento de pesos
    if candidate_urns:
        intent = "EXACT_URN"
        w_lex, w_sem = 0.70, 0.30
    elif has_art_ref or norma is not None or re.search(r"\bs[úu]mula\s+\d+", q_lower):
        intent = "LEXICAL_HEAVY"
        w_lex, w_sem = 0.65, 0.35
    elif len(query.split()) >= 7:
        intent = "SEMANTIC_HEAVY"
        w_lex, w_sem = 0.35, 0.65
    else:
        intent = "HYBRID"
        w_lex, w_sem = 0.50, 0.50

    return QueryAnalysis(
        raw_query=query,
        normalized_lexical=normalized_lexical,
        detected_norma=norma,
        candidate_urns=candidate_urns,
        intent=intent,
        lexical_weight=w_lex,
        semantic_weight=w_sem,
    )
