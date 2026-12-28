"""Integração com a API v3 do Asaas (Pix + Cartão de Crédito + Assinaturas Mensais + Webhook)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from vade_mecum.saas.database import PLANOS


class AsaasClient:
    """Cliente leve para gestão de clientes e assinaturas recorrentes no Asaas."""

    def __init__(self, api_key: str, env: str = "sandbox", timeout: float = 20.0) -> None:
        self.api_key = api_key.strip()
        self.env = env.lower().strip()
        self.base_url = (
            "https://api.asaas.com/v3"
            if self.env == "production"
            else "https://sandbox.asaas.com/api/v3"
        )
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "access_token": self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "VadeMecumPro/1.0",
        }

    def ensure_customer(
        self,
        *,
        nome: str,
        email: str,
        cpf_cnpj: str = "",
        existing_customer_id: str | None = None,
    ) -> str:
        """Retorna customer_id existente ou cria cliente no Asaas."""
        if existing_customer_id:
            return existing_customer_id
        if not self.api_key:
            raise ValueError("ASAAS_API_KEY não configurada no Painel Administrativo.")

        with httpx.Client(timeout=self.timeout) as client:
            # Tenta localizar por e-mail antes de criar duplicado
            resp_find = client.get(
                f"{self.base_url}/customers",
                headers=self._headers(),
                params={"email": email},
            )
            if resp_find.status_code == 200:
                items = resp_find.json().get("data") or []
                if items:
                    return str(items[0]["id"])

            payload: dict[str, Any] = {"name": nome, "email": email}
            clean_doc = "".join(ch for ch in cpf_cnpj if ch.isdigit())
            if clean_doc:
                payload["cpfCnpj"] = clean_doc

            resp = client.post(
                f"{self.base_url}/customers",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            return str(resp.json()["id"])

    def create_monthly_subscription(
        self,
        *,
        customer_id: str,
        plan_tier: str,
        user_id: str,
        billing_type: str = "UNDEFINED",
    ) -> dict[str, Any]:
        """Cria assinatura mensal recorrente no Asaas (UNDEFINED permite Pix, Cartão ou Boleto na fatura)."""
        if plan_tier not in {"pro", "premium"}:
            raise ValueError("Plano inválido para cobrança (use 'pro' ou 'premium').")
        spec = PLANOS[plan_tier]
        next_due = (date.today() + timedelta(days=1)).isoformat()

        payload = {
            "customer": customer_id,
            "billingType": billing_type,
            "value": spec.preco_brl,
            "nextDueDate": next_due,
            "cycle": "MONTHLY",
            "description": f"Vade Mecum Pro — Plano {spec.nome}",
            "externalReference": f"vm:{user_id}:{plan_tier}",
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.base_url}/subscriptions",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            sub = resp.json()
            sub_id = str(sub["id"])

            # Busca a primeira cobrança gerada pela assinatura para obter a URL de pagamento (Pix/Cartão)
            invoice_url = ""
            p_resp = client.get(
                f"{self.base_url}/subscriptions/{sub_id}/payments",
                headers=self._headers(),
                params={"limit": 1},
            )
            if p_resp.status_code == 200:
                payments = p_resp.json().get("data") or []
                if payments:
                    invoice_url = str(payments[0].get("invoiceUrl") or "")

            return {
                "subscription_id": sub_id,
                "status": str(sub.get("status") or "ACTIVE"),
                "value": spec.preco_brl,
                "plan_tier": plan_tier,
                "invoice_url": invoice_url,
            }
