"""Testes da camada SaaS Multi-Usuários (SQLite WAL, Auth JWT, Quotas Freemium/PRO/Premium, Asaas Webhook e Taxonomia)."""

from pathlib import Path

from fastapi.testclient import TestClient

from vade_mecum.graph.store import InMemoryGraphStore
from vade_mecum.saas.database import SaaSDatabase
from vade_mecum.search.embeddings import LocalHashEmbedder
from vade_mecum.web.app import create_app


def _make_saas_client(tmp_path: Path) -> tuple[TestClient, Path]:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "JWT_SECRET=segredo_super_teste_123456\nASAAS_WEBHOOK_TOKEN=wh_tok_123\n",
        encoding="utf-8",
    )
    app = create_app(
        env_path=env_file,
        store_override=InMemoryGraphStore(),
        embedder_override=LocalHashEmbedder(output_dimensionality=128),
        db_path_override=tmp_path / "saas.db",
        require_auth=True,
    )
    return TestClient(app), tmp_path / "saas.db"


def test_multiuser_auth_role_guard_and_asaas_webhook(tmp_path: Path):
    client, db_path = _make_saas_client(tmp_path)

    # 1. Taxonomia categórica e planos são públicos
    tax = client.get("/api/graph/taxonomy")
    assert tax.status_code == 200
    assert len(tax.json()["categories"]) == 7
    assert len(tax.json()["relations"]) == 7

    plans = client.get("/api/plans")
    assert plans.status_code == 200
    tiers = {p["tier"]: p["preco_brl"] for p in plans.json()["planos"]}
    assert tiers == {"free": 0.0, "pro": 20.0, "premium": 50.0}

    # 2. Sem login, /api/admin/config retorna 401
    assert client.get("/api/admin/config").status_code == 401

    # 3. Primeiro usuário comum cadastrado NÃO vira admin (trava exclusiva para diocelio@bluestars.com.br)
    r_usr = client.post(
        "/api/auth/register",
        json={"nome": "Dra. Ana", "email": "ana@adv.br", "password": "senha123"},
    )
    assert r_usr.status_code == 200
    user_data = r_usr.json()["user"]
    assert user_data["role"] == "user"
    assert user_data["is_admin"] is False
    assert user_data["plan_tier"] == "free"
    assert r_usr.json()["quota"]["limit"] == 2
    assert client.get("/api/admin/config").status_code == 403

    # Logout da usuária comum
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/admin/config").status_code == 401

    # 4. Administrador exclusivo (diocelio@bluestars.com.br) recebe acesso admin automaticamente
    r_adm = client.post(
        "/api/auth/register",
        json={
            "nome": "Diocélio Dornela Goulart",
            "email": "diocelio@bluestars.com.br",
            "password": "senha123",
        },
    )
    assert r_adm.status_code == 200
    assert r_adm.json()["user"]["role"] == "admin"
    assert r_adm.json()["user"]["is_admin"] is True
    cfg_resp = client.get("/api/admin/config")
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["admin_email"] == "diocelio@bluestars.com.br"

    # Tentativa de promover outro usuário a admin é bloqueada com 403
    r_promote = client.patch(
        f"/api/admin/users/{user_data['id']}",
        json={"role": "admin"},
    )
    assert r_promote.status_code == 403

    # Carrega demo como admin para testar histórico de buscas híbridas + histórico de chats
    assert client.post("/api/admin/load-demo").status_code == 200

    # Logout do admin e login como Dra. Ana para testar cotas, histórico e webhook
    assert client.post("/api/auth/logout").status_code == 200
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "ana@adv.br", "password": "senha123"},
        ).status_code
        == 200
    )

    # 4b. Histórico de busca híbrida (salva automaticamente, lista, reabre e deleta)
    r_srch = client.post(
        "/api/search",
        json={"query": "split payment IBS", "edicao": "live", "top_k": 5},
    )
    assert r_srch.status_code == 200
    search_id = r_srch.json().get("search_id")
    assert search_id
    r_slist = client.get("/api/searches")
    assert r_slist.status_code == 200
    assert len(r_slist.json()["searches"]) == 1
    r_sget = client.get(f"/api/searches/{search_id}")
    assert r_sget.status_code == 200
    assert r_sget.json()["query"] == "split payment IBS"
    assert len(r_sget.json()["resultado"]["hits"]) >= 1
    assert client.delete(f"/api/searches/{search_id}").status_code == 200
    assert client.get("/api/searches").json()["searches"] == []

    # 4c. Histórico de chats (salva, lista resumo, reabre completo sem gastar cota e deleta)
    db = SaaSDatabase(db_path)
    chat_id = db.save_chat_entry(
        user_data["id"],
        "v2027.1-fev",
        "Qual o prazo do art. 173 do CTN?",
        {"answer": "Prazo decadencial de 5 anos.", "fontes": [], "grafo_conexoes": {}},
    )
    r_clist = client.get("/api/chats?summary=true")
    assert r_clist.status_code == 200
    assert len(r_clist.json()["chats"]) == 1
    assert r_clist.json()["chats"][0]["id"] == chat_id
    r_cget = client.get(f"/api/chats/{chat_id}")
    assert r_cget.status_code == 200
    assert r_cget.json()["resposta"]["answer"] == "Prazo decadencial de 5 anos."
    assert client.delete(f"/api/chats/{chat_id}").status_code == 200
    assert client.get("/api/chats").json()["chats"] == []

    # 5. Valida motor de cotas Freemium (2/dia): 1ª e 2ª OK, 3ª bloqueada!
    u_row = db.get_user_by_id(user_data["id"])
    assert u_row is not None
    q1 = db.check_and_record_ask(u_row, "v2027.1-fev", "Pergunta 1")
    assert q1["used"] == 1 and q1["remaining"] == 1
    q2 = db.check_and_record_ask(u_row, "v2027.1-fev", "Pergunta 2")
    assert q2["used"] == 2 and q2["remaining"] == 0 and q2["allowed"] is False

    # 6. Webhook Asaas rejeita token inválido e ativa plano PRO com token válido
    r_bad_wh = client.post("/api/webhooks/asaas", json={"event": "PAYMENT_CONFIRMED"})
    assert r_bad_wh.status_code == 401

    r_ok_wh = client.post(
        "/api/webhooks/asaas",
        headers={"asaas-access-token": "wh_tok_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "subscription": "sub_asaas_001",
                "externalReference": f"vm:{user_data['id']}:pro",
                "invoiceUrl": "https://sandbox.asaas.com/i/001",
            },
        },
    )
    assert r_ok_wh.status_code == 200
    assert r_ok_wh.json()["activated_plan"] == "pro"

    # Agora a conta tem 100 consultas/mês liberadas!
    me_after = client.get("/api/auth/me").json()
    assert me_after["user"]["plan_tier"] == "pro"
    assert me_after["quota"]["limit"] == 100
    assert me_after["quota"]["allowed"] is True

    # 7. Cancelamento via webhook volta para 'free'
    r_cancel = client.post(
        "/api/webhooks/asaas",
        headers={"asaas-access-token": "wh_tok_123"},
        json={
            "event": "SUBSCRIPTION_DELETED",
            "subscription": {"id": "sub_asaas_001"},
        },
    )
    assert r_cancel.status_code == 200
    assert client.get("/api/auth/me").json()["user"]["plan_tier"] == "free"


def test_admin_guard_enforced_even_with_root_path(tmp_path: Path, monkeypatch):
    """Regressão: /api/admin/* deve exigir admin exclusivo mesmo quando ROOT_PATH está preenchido."""
    monkeypatch.setenv("ROOT_PATH", "/vade-mecum")
    env_file = tmp_path / ".env"
    env_file.write_text("JWT_SECRET=segredo_root_path_123456\n", encoding="utf-8")
    app = create_app(
        env_path=env_file,
        store_override=InMemoryGraphStore(),
        embedder_override=LocalHashEmbedder(output_dimensionality=128),
        db_path_override=tmp_path / "saas_rp.db",
        require_auth=True,
    )
    client = TestClient(app)
    assert client.get("/api/admin/config").status_code == 401
    assert client.get("/api/admin/users").status_code == 401

    r_usr = client.post(
        "/api/auth/register",
        json={"nome": "Comum", "email": "comum@exemplo.com", "password": "senha123"},
    )
    assert r_usr.status_code == 200
    assert client.get("/api/admin/config").status_code == 403
    assert client.get("/api/admin/users").status_code == 403

    # Manual público oculta capítulo administrativo para usuários comuns
    m_usr = client.get("/api/manual").json()
    assert m_usr["includes_admin_guide"] is False
    assert all(not c["admin_only"] for c in m_usr["chapters"])
    assert m_usr["total"] == 8

    # Assistente do Manual responde via fallback sem consumir cota jurídica
    h_resp = client.post("/api/help/ask", json={"pergunta": "Como exportar resposta para PDF?"})
    assert h_resp.status_code == 200
    h_data = h_resp.json()
    assert "PDF" in h_data["answer"]
    assert h_data["capitulos_relacionados"][0]["id"] == "agente-graphrag"
    assert h_data["tab_sugerida"] == "chat"
    assert client.get("/api/auth/me").json()["quota"]["used"] == 0

    # Administrador exclusivo recebe também o capítulo 9 (Guia Administrativo)
    client.post("/api/auth/logout")
    r_adm = client.post(
        "/api/auth/register",
        json={"nome": "Diocélio", "email": "diocelio@bluestars.com.br", "password": "senha123"},
    )
    assert r_adm.status_code == 200
    m_adm = client.get("/api/manual").json()
    assert m_adm["includes_admin_guide"] is True
    assert m_adm["total"] == 9
    assert any(c["id"] == "painel-admin" for c in m_adm["chapters"])
