"""Testes das ferramentas do agente Gemini e dos guardrails anti-alucinação."""

from tests.test_updater_and_search import _seed_two_editions
from vade_mecum.agent.orchestrator import verify_grounding
from vade_mecum.agent.tools import LegalAgentToolkit
from vade_mecum.search.hybrid import HybridLegalRetriever


def test_agent_toolkit_and_grounding_guardrails():
    store, embedder, _, _ = _seed_two_editions()
    retriever = HybridLegalRetriever(store=store, embedder=embedder)
    toolkit = LegalAgentToolkit(store=store, retriever=retriever, default_edition="v2027.1-fev")

    # Lista edições
    eds = toolkit.listar_edicoes_vade_mecum()
    assert len(eds["edicoes"]) == 2

    # Busca híbrida via ferramenta do agente
    res = toolkit.buscar_legislacao_hibrida("alíquota de referência IBS", edicao="v2027.1-fev")
    assert res["total_encontrado"] >= 1
    urn_156a = "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-a"
    assert urn_156a in toolkit.retrieved_urns

    # Verificação de dispositivo revogado dispara rastreamento de alerta
    urn_156b = "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-b"
    vig = toolkit.verificar_vigencia_dispositivo(urn_156b, edicao="v2027.1-fev")
    assert vig["status"] == "REVOGADO"

    # Guardrail detecta URN alucinada e alerta de revogação
    resposta_simulada = (
        f"Conforme [{urn_156a}] e o dispositivo revogado [{urn_156b}], "
        "além de uma citação inventada [urn:lex:br:federal:lei:2099-01-01;9999!art999]."
    )
    cited, unverified, alerts = verify_grounding(resposta_simulada, toolkit)

    assert urn_156a in cited
    assert "urn:lex:br:federal:lei:2099-01-01;9999!art999" in unverified
    assert urn_156a not in unverified
    assert any(urn_156b in a and "REVOGADO" in a for a in alerts)

    # Diff lado a lado via ferramenta
    diff_res = toolkit.comparar_versoes_dispositivo(urn_156a, "v2026.2", "v2027.1-fev")
    assert diff_res["alterado"] is True
    assert "--- v2026.2" in diff_res["diff_unificado"]
    assert "+++ v2027.1-fev" in diff_res["diff_unificado"]


def test_agent_toolkit_builds_official_links_and_graph_connections():
    store, embedder, _, _ = _seed_two_editions()
    retriever = HybridLegalRetriever(store=store, embedder=embedder)
    toolkit = LegalAgentToolkit(store=store, retriever=retriever, default_edition="v2027.1-fev")

    # Busca CGIBS (LC 227 -> remete à CF88 art. 156-A) e CTN art. 173 (Súmulas STF-SV-8 + STJ-555)
    toolkit.buscar_legislacao_hibrida("Comitê Gestor do IBS CGIBS", edicao="v2027.1-fev")
    toolkit.buscar_legislacao_hibrida("art. 173 do CTN prazo decadencial", edicao="v2027.1-fev")

    fontes, grafo = toolkit.build_sources_and_graph()
    codigos_fontes = {f["codigo"] for f in fontes}
    assert "LC227" in codigos_fontes
    assert "CTN" in codigos_fontes
    assert "CF88" in codigos_fontes
    assert "STF-SV-8" in codigos_fontes

    lc227_fonte = next(f for f in fontes if f["codigo"] == "LC227")
    assert lc227_fonte["url_oficial"].startswith("https://www.planalto.gov.br/")
    assert lc227_fonte["url_lexml"].startswith("https://www.lexml.gov.br/urn/")

    # Grafo de conexões contém relação LC227 -> CF88 e Súmula -> CTN
    assert len(grafo["nodes"]) >= 3
    assert len(grafo["edges"]) >= 2
    rel_pairs = {(r["origem"], r["relacao"], r["destino"]) for r in grafo["conexoes_entre_leis"]}
    assert ("LC227", "REMITE_A", "CF88") in rel_pairs
    assert any(r[1] == "INTERPRETA" and r[2] == "CTN" for r in rel_pairs)
