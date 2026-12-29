"""Testes da Interface Web FastAPI, Subgrafo Visual e Painel Administrativo de Chaves."""

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from vade_mecum.graph.store import InMemoryGraphStore
from vade_mecum.search.embeddings import LocalHashEmbedder
from vade_mecum.web.app import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    env_file = tmp_path / ".env"
    store = InMemoryGraphStore()
    embedder = LocalHashEmbedder(output_dimensionality=128)
    app = create_app(
        env_path=env_file,
        store_override=store,
        embedder_override=embedder,
    )
    return TestClient(app), env_file


def test_web_ui_and_admin_api_key_masking(tmp_path: Path):
    client, env_file = _make_client(tmp_path)

    # 1. Serve Landing Page em / e App Workspace em /app (Design System + tema claro/escuro)
    res_landing = client.get("/")
    assert res_landing.status_code == 200
    assert "Vade Mecum Pro" in res_landing.text
    assert 'href="static/landing.css?v=6"' in res_landing.text
    assert 'href="static/help-widget.css?v=1"' in res_landing.text
    assert 'src="static/help-widget.js?v=1"' in res_landing.text
    assert 'href="static/favicon.svg?v=1"' in res_landing.text
    assert "Diocélio Dornela Goulart" in res_landing.text
    assert "https://dioceliogoulart.com.br" in res_landing.text

    res_fav = client.get("/favicon.ico")
    assert res_fav.status_code == 200

    res_home = client.get("/app")
    assert res_home.status_code == 200
    assert "Vade Mecum Pro" in res_home.text
    assert "Painel Admin" in res_home.text
    assert 'data-tab="manual"' in res_home.text
    assert 'id="tab-manual"' in res_home.text
    assert 'href="static/favicon.svg?v=1"' in res_home.text
    assert 'href="static/theme.css?v=9"' in res_home.text
    assert 'href="static/styles.css?v=9"' in res_home.text
    assert 'href="static/help-widget.css?v=1"' in res_home.text
    assert 'src="static/app.js?v=9"' in res_home.text
    assert 'src="static/help-widget.js?v=1"' in res_home.text
    assert 'id="btn-sub-pro" data-sub-btn disabled' in res_home.text
    assert 'id="btn-sub-premium" data-sub-btn disabled' in res_home.text
    assert "Diocélio Dornela Goulart" in res_home.text
    assert "https://dioceliogoulart.com.br" in res_home.text
    assert "chat-history-pane" in res_home.text
    assert "search-history-pane" in res_home.text
    assert "diocelio@bluestars.com.br" in res_home.text

    # 2. Salva GEMINI_API_KEY via Painel Administrativo e valida mascaramento
    secret_key = "AIzaSyTestSecretKey1234567890wXYZ"
    res_put = client.put(
        "/api/admin/config",
        json={
            "storage_backend": "memory",
            "gemini_api_key": secret_key,
            "gemini_model": "gemini-3.5-flash-lite",
            "gemini_embedding_dim": 768,
        },
    )
    assert res_put.status_code == 200
    body = res_put.json()
    assert body["gemini_api_key_configured"] is True
    assert body["gemini_api_key_masked"] == "AIza••••••••wXYZ"
    # Jamais retorna a chave bruta na resposta HTTP
    assert secret_key not in res_put.text
    assert env_file.exists()
    assert f"GEMINI_API_KEY={secret_key}" in env_file.read_text(encoding="utf-8")

    # 3. GET /api/admin/config também mantém segredo mascarado
    res_get = client.get("/api/admin/config")
    assert res_get.status_code == 200
    assert secret_key not in res_get.text
    assert res_get.json()["gemini_model"] == "gemini-3.5-flash-lite"

    # 4. Limpar chave via admin
    res_clear = client.put("/api/admin/config", json={"clear_gemini_api_key": True})
    assert res_clear.status_code == 200
    assert res_clear.json()["gemini_api_key_configured"] is False


def test_admin_config_saves_inplace_on_docker_bind_mount_ebusy(tmp_path: Path, monkeypatch):
    """Regressão: salvar GOOGLE_CLIENT_ID funciona mesmo quando Path.replace falha com EBUSY (Docker bind mount)."""
    import errno

    client, env_file = _make_client(tmp_path)
    env_file.write_text("STORAGE_BACKEND=memory\nGOOGLE_CLIENT_ID=\n", encoding="utf-8")

    def _raise_ebusy(self, target):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(Path, "replace", _raise_ebusy)

    gid = "1234567890-abcdefg.apps.googleusercontent.com"
    res = client.put("/api/admin/config", json={"google_client_id": gid})
    assert res.status_code == 200
    assert res.json()["google_client_id"] == gid
    assert f"GOOGLE_CLIENT_ID={gid}" in env_file.read_text(encoding="utf-8")


def test_demo_load_hybrid_search_subgraph_and_diff(tmp_path: Path):
    client, _ = _make_client(tmp_path)

    # 1. Carrega base demo (v2026.2 + v2027.1-fev)
    res_demo = client.post("/api/admin/load-demo")
    assert res_demo.status_code == 200
    demo_data = res_demo.json()
    assert demo_data["edicao_2"]["inalterados"] > 0
    assert demo_data["edicao_2"]["alterados"] == 1

    # 2. Health reflete 2 edições
    res_health = client.get("/api/health")
    assert res_health.status_code == 200
    assert res_health.json()["edicoes_count"] == 2

    # 3. Busca híbrida encontra CGIBS na LC 227/2026
    res_search = client.post(
        "/api/search",
        json={"query": "Comitê Gestor do IBS CGIBS", "edicao": "v2027.1-fev", "top_k": 5},
    )
    assert res_search.status_code == 200
    hits = res_search.json()["hits"]
    assert len(hits) >= 1
    assert hits[0]["norma_codigo"] == "LC227"

    # 4. Subgrafo visual para LC 227 Art. 1º contém aresta REMITE_A -> CF88 Art. 156-B
    urn_cgibs = "urn:lex:br:federal:lei.complementar:2026-01-13;227!art1"
    res_graph = client.get(f"/api/graph/subgraph?urn={urn_cgibs}&edicao=v2027.1-fev&depth=1")
    assert res_graph.status_code == 200
    graph_data = res_graph.json()
    node_ids = {n["id"] for n in graph_data["nodes"]}
    assert urn_cgibs in node_ids
    assert "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-b" in node_ids

    # 5. Diff temporal do Art. 47 da LC 214 entre v2026.2 e v2027.1-fev
    urn_art47 = "urn:lex:br:federal:lei.complementar:2025-01-16;214!art47"
    res_diff = client.post(
        "/api/diff",
        json={"urn_fragmento": urn_art47, "edicao_a": "v2026.2", "edicao_b": "v2027.1-fev"},
    )
    assert res_diff.status_code == 200
    diff_data = res_diff.json()
    assert diff_data["alterado"] is True
    assert "Lei Complementar nº 227" in diff_data["versao_b"]["texto_integral"]


def test_admin_curated_sumulas_and_file_uploads(tmp_path: Path):
    client, _ = _make_client(tmp_path)

    # 1. Carga da base curada expandida (35+ súmulas STF/STJ)
    res_cur = client.post("/api/admin/load-curated-sumulas")
    assert res_cur.status_code == 200
    cur = res_cur.json()
    assert cur["total_persistidas"] >= 35
    assert cur["stf_vinculantes"] >= 18
    assert cur["stj_sumulas"] >= 17
    assert cur["vinculos_interpreta"] >= 40

    # 2. Upload de Súmulas em texto colado
    res_up_sum = client.post(
        "/api/admin/upload-sumulas",
        json={
            "tribunal": "STJ",
            "vinculante": False,
            "filename": "sumulas_stj.txt",
            "content_text": (
                "Súmula 612: O certificado de entidade beneficente de assistência social "
                "possui efeito declaratório nos termos do art. 150 da Constituição Federal.\n"
                "Súmula 625: O pedido administrativo de compensação não interrompe o prazo do art. 168 do CTN."
            ),
        },
    )
    assert res_up_sum.status_code == 200
    up_sum = res_up_sum.json()
    assert up_sum["total_importadas"] == 2
    assert up_sum["vinculos_interpreta"] >= 2

    # 3. Upload de Norma em HTML cp1252 (padrão clássico do Planalto) + diff incremental
    html_v1 = (
        '<html><head><meta charset="windows-1252"></head><body>'
        "<p>Art. 1º Ficam instituídos o IBS e a CBS sobre operações com bens e serviços.</p>"
        "<p>Art. 2º A alíquota de referência será fixada pelo Senado Federal.</p>"
        "</body></html>"
    )
    b64_v1 = base64.b64encode(html_v1.encode("cp1252")).decode("ascii")
    res_up1 = client.post(
        "/api/admin/upload-norma",
        json={
            "codigo_norma": "LC214",
            "edicao": "v2026.2-upload",
            "filename": "lcp214.htm",
            "content_base64": b64_v1,
        },
    )
    assert res_up1.status_code == 200
    assert res_up1.json()["report"]["adicionados"] == 2

    # Segunda versão altera apenas Art. 2º -> Art. 1º fica INALTERADO (zero re-embedding)
    html_v2 = (
        '<html><head><meta charset="windows-1252"></head><body>'
        "<p>Art. 1º Ficam instituídos o IBS e a CBS sobre operações com bens e serviços.</p>"
        "<p>Art. 2º A alíquota de referência observará a transição prevista na Lei Complementar nº 227, de 2026.</p>"
        "</body></html>"
    )
    b64_v2 = base64.b64encode(html_v2.encode("cp1252")).decode("ascii")
    res_up2 = client.post(
        "/api/admin/upload-norma",
        json={
            "codigo_norma": "LC214",
            "edicao": "v2027.1-upload",
            "anterior": "v2026.2-upload",
            "filename": "lcp214.htm",
            "content_base64": b64_v2,
        },
    )
    assert res_up2.status_code == 200
    rep2 = res_up2.json()["report"]
    assert rep2["inalterados"] == 1
    assert rep2["alterados"] == 1
    assert rep2["reembeddings_necessarios"] == 1
    assert res_up2.json()["remissoes_extraidas"] >= 1


def test_ingest_job_manager_progress_and_checkpoint(tmp_path: Path):
    import time
    from types import SimpleNamespace

    from vade_mecum.ingestion.fetcher import PlanaltoFetcher
    from vade_mecum.web.jobs import IngestJobManager

    store = InMemoryGraphStore()
    embedder = LocalHashEmbedder(output_dimensionality=128)
    fetcher = PlanaltoFetcher(cache_dir=tmp_path)
    manager = IngestJobManager()

    def fake_fetch(spec, force_refresh=False):
        if spec.codigo == "CTN":
            return SimpleNamespace(
                html="<p>Art. 173. Prazo decadencial de cinco anos.</p>",
                etag="e1",
                last_modified=None,
            )
        return SimpleNamespace(
            html="<p>Art. 156-A. Institui o IBS.</p>",
            etag="e2",
            last_modified=None,
        )

    started = manager.start_batch_job(
        edicao="v2027.1-job",
        anterior=None,
        descricao="Teste job progresso",
        codigos=["CF88", "CTN"],
        force_refresh=False,
        skip_embeddings=False,
        fetcher=fetcher,
        store=store,
        embedder=embedder,
        embedding_dim=128,
        fetch_fn=fake_fetch,
    )
    job_id = started["job_id"]

    final_state = started
    for _ in range(50):
        cur = manager.get_job(job_id)
        assert cur is not None
        final_state = cur
        if cur["status"] != "running":
            break
        time.sleep(0.05)

    assert final_state["status"] == "completed"
    assert final_state["percent"] == 100.0
    assert final_state["totals"]["normas_ok"] == 2
    assert final_state["totals"]["adicionados"] == 2
    assert all(n["status"] == "concluida" for n in final_state["normas"])
    assert len(final_state["logs"]) >= 4


def test_ingest_job_graceful_fallback_on_daily_quota(tmp_path: Path):
    import time
    from types import SimpleNamespace

    from vade_mecum.ingestion.fetcher import PlanaltoFetcher
    from vade_mecum.search.embeddings import DailyQuotaExceededError, _is_daily_quota_error
    from vade_mecum.web.jobs import IngestJobManager

    assert _is_daily_quota_error("EmbedContentRequestsPerDayPerUserPerProjectPerModel-FreeTier")
    assert _is_daily_quota_error("Please retry in 17h11m51s")
    assert not _is_daily_quota_error("Please retry in 45.2s")

    class ExhaustedEmbedder(LocalHashEmbedder):
        def embed_documents(self, texts: list[str], on_progress=None):
            raise DailyQuotaExceededError("Cota diária esgotada")

    store = InMemoryGraphStore()
    manager = IngestJobManager()
    fetcher = PlanaltoFetcher(cache_dir=tmp_path)

    started = manager.start_batch_job(
        edicao="v2027.1-quota",
        anterior=None,
        descricao="Teste degradação cota diária",
        codigos=["CF88", "CTN"],
        force_refresh=False,
        skip_embeddings=False,
        fetcher=fetcher,
        store=store,
        embedder=ExhaustedEmbedder(),
        embedding_dim=128,
        fetch_fn=lambda spec, force: SimpleNamespace(
            html="<p>Art. 1º Dispositivo de teste vigente.</p>", etag=None, last_modified=None
        ),
    )

    final_state = started
    for _ in range(50):
        cur = manager.get_job(started["job_id"])
        assert cur is not None
        final_state = cur
        if cur["status"] != "running":
            break
        time.sleep(0.05)

    # Ambas as normas foram salvas no grafo + BM25 mesmo com cota diária esgotada!
    assert final_state["status"] == "completed"
    assert final_state["totals"]["normas_ok"] == 2
    assert final_state["totals"]["adicionados"] == 2
    assert len(final_state["erros_parciais"]) == 1
