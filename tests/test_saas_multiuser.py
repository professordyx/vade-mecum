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

    # 3. Primeiro usuário cadastrado vira admin automaticamente
    r_adm = client.post(
        "/api/auth/register",
        json={"nome": "Admin Chefe", "email": "admin@vade-mecum.pro", "password": "senha123"},
    )
    assert r_adm.status_code == 200
    assert r_adm.json()["user"]["role"] == "admin"
    assert client.get("/api/admin/config").status_code == 200

    # Logout do admin
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/admin/config").status_code == 401

    # 4. Segundo usuário cadastrado é 'user' no plano 'free' (2 consultas/dia) e NÃO acessa /api/admin
    r_usr = client.post(
        "/api/auth/register",
        json={"nome": "Dra. Ana", "email": "ana@adv.br", "password": "senha123"},
    )
    assert r_usr.status_code == 200
    user_data = r_usr.json()["user"]
    assert user_data["role"] == "user"
    assert user_data["plan_tier"] == "free"
    assert r_usr.json()["quota"]["limit"] == 2
    assert client.get("/api/admin/config").status_code == 403

    # 5. Valida motor de cotas Freemium (2/dia): 1ª e 2ª OK, 3ª bloqueada!
    db = SaaSDatabase(db_path)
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
