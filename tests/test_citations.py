"""Testes do extrator determinístico de remissões jurídicas e alterações legislativas."""

from vade_mecum.catalog import buscar_norma_por_codigo
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.parser import parse_norma_text
from vade_mecum.models import TipoRelacao


def test_cross_norm_and_intra_norm_citations():
    lc227 = buscar_norma_por_codigo("LC227")
    cf88 = buscar_norma_por_codigo("CF88")
    lc214 = buscar_norma_por_codigo("LC214")
    assert lc227 and cf88 and lc214

    texto = """
    Art. 1º Fica instituído o Comitê Gestor do IBS (CGIBS), nos termos do art. 156-B da Constituição Federal.
    Art. 2º Aplicam-se ao processo administrativo tributário as regras previstas no art. 1º e na Lei Complementar nº 214, de 2025.
    Art. 3º Regra anterior alterada. (Redação dada pela Lei Complementar nº 214, de 2025)
    """
    parsed = parse_norma_text(lc227, texto)
    remissoes = extrair_remissoes(parsed.dispositivos, lc227)

    triples = {(r.origem_urn, r.tipo, r.destino_urn) for r in remissoes}

    # Remissão externa para Art. 156-B da CF/88
    assert (f"{lc227.urn_lex}!art1", TipoRelacao.REMITE_A, f"{cf88.urn_lex}!art156-b") in triples
    # Remissão interna do art. 2º para o art. 1º da própria LC 227
    assert (f"{lc227.urn_lex}!art2", TipoRelacao.REMITE_A, f"{lc227.urn_lex}!art1") in triples
    # Citação direta à LC 214/2025
    assert (f"{lc227.urn_lex}!art2", TipoRelacao.CITA, lc214.urn_lex) in triples
    # Alteração legislativa registrada na nota
    assert (lc214.urn_lex, TipoRelacao.ALTERA, f"{lc227.urn_lex}!art3") in triples
