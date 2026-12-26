"""Testes ponta a ponta de versionamento incremental, diff por URN/hash e busca híbrida + GraphRAG."""

from datetime import date

from vade_mecum.catalog import buscar_norma_por_codigo
from vade_mecum.graph.store import InMemoryGraphStore
from vade_mecum.graph.updater import VadeMecumUpdater
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.fetcher import sumulas_oficiais_seed
from vade_mecum.ingestion.parser import parse_norma_text
from vade_mecum.models import EdicaoVadeMecum, StatusVigencia
from vade_mecum.search.embeddings import LocalHashEmbedder
from vade_mecum.search.hybrid import HybridLegalRetriever


class CountingEmbedder(LocalHashEmbedder):
    """Subclasse que contabiliza quantos textos realmente passaram por embedding."""

    def __init__(self) -> None:
        super().__init__(output_dimensionality=128)
        self.embedded_docs_count = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.embedded_docs_count += len(texts)
        return super().embed_documents(texts)


def _seed_two_editions():
    cf = buscar_norma_por_codigo("CF88")
    ctn = buscar_norma_por_codigo("CTN")
    lc227 = buscar_norma_por_codigo("LC227")
    assert cf and ctn and lc227

    cf_v1 = parse_norma_text(
        cf,
        """
        Art. 150. Sem prejuízo de outras garantias asseguradas ao contribuinte, é vedado à União, aos Estados, ao Distrito Federal e aos Municípios exigir ou aumentar tributo sem lei que o estabeleça.
        Art. 156-A. Lei complementar instituirá imposto sobre bens e serviços (IBS) de competência compartilhada entre Estados, Distrito Federal e Municípios.
        Art. 156-B. Os Estados, o Distrito Federal e os Municípios exercerão de forma integrada as competências administrativas relativas ao IBS.
        """,
    )
    ctn_v1 = parse_norma_text(
        ctn,
        """
        Art. 173. O direito de a Fazenda Pública constituir o crédito tributário extingue-se após 5 (cinco) anos, contados do primeiro dia do exercício seguinte.
        Art. 174. A ação para a cobrança do crédito tributário prescreve em cinco anos, contados da data da sua constituição definitiva.
        """,
    )
    for n in (cf_v1, ctn_v1):
        n.remissoes = extrair_remissoes(n.dispositivos, n.spec)

    store = InMemoryGraphStore()
    embedder = CountingEmbedder()
    updater = VadeMecumUpdater(store=store, embedder=embedder)

    rep1 = updater.apply_edition(
        edicao=EdicaoVadeMecum(
            id_edicao="v2026.2",
            descricao="Vade Mecum 2026.2",
            data_corte=date(2026, 8, 1),
        ),
        normas=[cf_v1, ctn_v1],
        sumulas=sumulas_oficiais_seed(),
    )

    # Edição 2 (v2027.1):
    # - Art. 150 e Art. 173 e Art. 174 INALTERADOS
    # - Art. 156-A ALTERADO (novo texto sobre alíquota de referência)
    # - Art. 156-B REVOGADO (simulação para teste de revogação)
    # - LC 227 Art. 1º ADICIONADO (remetendo ao art. 156-A da CF)
    cf_v2 = parse_norma_text(
        cf,
        """
        Art. 150. Sem prejuízo de outras garantias asseguradas ao contribuinte, é vedado à União, aos Estados, ao Distrito Federal e aos Municípios exigir ou aumentar tributo sem lei que o estabeleça.
        Art. 156-A. Lei complementar instituirá imposto sobre bens e serviços (IBS) com alíquota de referência definida pelo Senado Federal e não cumulatividade plena.
        Art. 156-B. (Revogado pela Emenda Constitucional nº 141, de 2026)
        """,
    )
    lc227_v2 = parse_norma_text(
        lc227,
        """
        Art. 1º Fica instituído o Comitê Gestor do IBS (CGIBS) com autonomia técnica, administrativa e financeira, nos termos do art. 156-A da Constituição Federal.
        """,
    )
    for n in (cf_v2, ctn_v1, lc227_v2):
        n.remissoes = extrair_remissoes(n.dispositivos, n.spec)

    embedder.embedded_docs_count = 0
    rep2 = updater.apply_edition(
        edicao=EdicaoVadeMecum(
            id_edicao="v2027.1-fev",
            descricao="Vade Mecum 2027.1",
            data_corte=date(2027, 2, 1),
        ),
        normas=[cf_v2, ctn_v1, lc227_v2],
        previous_edition_id="v2026.2",
    )

    return store, embedder, rep1, rep2


def test_incremental_diff_zero_reembedding_on_unchanged():
    _, embedder, rep1, rep2 = _seed_two_editions()

    assert rep1.adicionados == 5
    assert rep1.reembeddings_necessarios == 5

    # Na atualização v2027.1-fev:
    # 3 inalterados (CF 150, CTN 173, CTN 174), 1 alterado (CF 156-A), 1 revogado (CF 156-B), 1 adicionado (LC227 art1)
    assert rep2.inalterados == 3
    assert rep2.alterados == 1
    assert rep2.revogados == 1
    assert rep2.adicionados == 1
    # Somente os 3 modificados/novos/revogados passaram por re-embedding (3 inalterados pulados!)
    assert rep2.reembeddings_necessarios == 3
    assert embedder.embedded_docs_count == 3


def test_hybrid_search_graph_expansion_and_time_travel():
    store, embedder, _, _ = _seed_two_editions()
    retriever = HybridLegalRetriever(store=store, embedder=embedder)

    # 1. Busca exata por artigo + súmula vinculada via grafo (CTN art. 173 -> STF SV 8 + STJ 555)
    analysis, hits = retriever.search("art. 173 do CTN prazo decadencial", edicao_id="v2027.1-fev")
    assert analysis.intent == "EXACT_URN"
    assert hits[0].norma_codigo == "CTN"
    assert "173" in hits[0].rotulo
    sumula_ids = {s["id_sumula"] for s in hits[0].sumulas}
    assert "STF-SV-8" in sumula_ids
    assert "STJ-555" in sumula_ids

    # 2. Busca por CGIBS deve expandir remissão da LC 227 -> CF88 art. 156-A
    _, hits_cg = retriever.search("Comitê Gestor do IBS CGIBS", edicao_id="v2027.1-fev")
    assert hits_cg[0].norma_codigo == "LC227"
    rem_dests = {r["destino_urn"] for r in hits_cg[0].remissoes}
    assert "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-a" in rem_dests

    # 3. Consulta Time-Travel: Art. 156-A mudou entre v2026.2 e v2027.1-fev
    comp = store.compare_editions(
        "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-a",
        "v2026.2",
        "v2027.1-fev",
    )
    assert comp["alterado"] is True
    assert "alíquota de referência" not in comp["versao_a"]["texto_integral"]
    assert "alíquota de referência" in comp["versao_b"]["texto_integral"]

    # 4. Revogação preservada: Art. 156-B vigente em v2026.2 e REVOGADO em v2027.1-fev
    v_old = store.get_dispositivo("urn:lex:br:federal:constituicao:1988-10-05;1988!art156-b", "v2026.2")
    v_new = store.get_dispositivo("urn:lex:br:federal:constituicao:1988-10-05;1988!art156-b", "v2027.1-fev")
    assert v_old["status"] == StatusVigencia.VIGENTE.value
    assert v_new["status"] == StatusVigencia.REVOGADO.value
