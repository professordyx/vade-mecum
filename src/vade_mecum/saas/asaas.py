"""Integração com a API v3 do Asaas (Pix + Cartão na fatura hospedada + Assinaturas Mensais + Webhook)."""

from __future__ import annotations

from contextlib import suppress
from datetime import date, timedelta
from typing import Any

import httpx

from vade_mecum.saas.database import PLANOS


class AsaasAPIError(ValueError):
    """Erro retornado pela API do Asaas com a descrição detalhada extraída do JSON."""


def _extract_asaas_error(resp: httpx.Response) -> str:
    with suppress(ValueError, KeyError, TypeError):
        data = resp.json()
        errors = data.get("errors")
        if isinstance(errors, list) and errors:
            msgs = [
                str(e.get("description") or e.get("code") or e)
                for e in errors
                if isinstance(e, dict)
            ]
            if msgs:
                return " | ".join(msgs)
        if isinstance(data, dict) and data.get("message"):
            return str(data["message"])
    text = (resp.text or "").strip()
    return text[:300] if text else f"HTTP {resp.status_code}"


def _check_response(resp: httpx.Response, context: str) -> dict[str, Any]:
    if resp.status_code >= 400:
        detail = _extract_asaas_error(resp)
        raise AsaasAPIError(f"Asaas ({context} — HTTP {resp.status_code}): {detail}")
    return resp.json() if resp.content else {}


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
        """Retorna customer_id válido no ambiente ativo, atualizando CPF/CNPJ quando necessário."""
        if not self.api_key:
            raise AsaasAPIError("ASAAS_API_KEY não configurada no Painel Administrativo.")

        clean_doc = "".join(ch for ch in cpf_cnpj if ch.isdigit())
        if clean_doc and len(clean_doc) not in {11, 14}:
            raise AsaasAPIError("CPF ou CNPJ inválido: informe 11 dígitos (CPF) ou 14 dígitos (CNPJ).")

        with httpx.Client(timeout=self.timeout) as client:
            customer_obj: dict[str, Any] | None = None

            # 1. Valida customer_id já salvo (evita falha ao trocar Sandbox <-> Produção)
            if existing_customer_id:
                r_get = client.get(
                    f"{self.base_url}/customers/{existing_customer_id}",
                    headers=self._headers(),
                )
                if r_get.status_code == 200:
                    data = r_get.json()
                    if not data.get("deleted"):
                        customer_obj = data

            # 2. Se não encontrado, procura por e-mail no ambiente ativo
            if customer_obj is None:
                resp_find = client.get(
                    f"{self.base_url}/customers",
                    headers=self._headers(),
                    params={"email": email},
                )
                if resp_find.status_code == 200:
                    items = [
                        it for it in (resp_find.json().get("data") or []) if not it.get("deleted")
                    ]
                    if items:
                        customer_obj = items[0]

            # 3. Se já existe no Asaas, garante que o CPF/CNPJ está preenchido/atualizado
            if customer_obj is not None:
                cid = str(customer_obj["id"])
                existing_doc = "".join(
                    ch for ch in str(customer_obj.get("cpfCnpj") or "") if ch.isdigit()
                )
                if clean_doc and clean_doc != existing_doc:
                    r_upd = client.put(
                        f"{self.base_url}/customers/{cid}",
                        headers=self._headers(),
                        json={"name": nome, "email": email, "cpfCnpj": clean_doc},
                    )
                    _check_response(r_upd, "atualizar CPF/CNPJ do cliente")
                elif not existing_doc and not clean_doc:
                    raise AsaasAPIError(
                        "Informe um CPF (11 dígitos) ou CNPJ (14 dígitos) válido para gerar a assinatura no Asaas."
                    )
                return cid

            # 4. Cria novo cliente no Asaas (exige CPF/CNPJ para emissão de assinaturas)
            if not clean_doc:
                raise AsaasAPIError(
                    "Informe um CPF (11 dígitos) ou CNPJ (14 dígitos) válido para gerar a assinatura no Asaas."
                )

            payload: dict[str, Any] = {
                "name": nome,
                "email": email,
                "cpfCnpj": clean_doc,
            }
            resp = client.post(
                f"{self.base_url}/customers",
                headers=self._headers(),
                json=payload,
            )
            created = _check_response(resp, "criar cliente")
            return str(created["id"])

    def create_monthly_subscription(
        self,
        *,
        customer_id: str,
        plan_tier: str,
        user_id: str,
        billing_type: str = "UNDEFINED",
    ) -> dict[str, Any]:
        """Cria assinatura mensal recorrente no Asaas com fatura hospedada (Pix/Cartão/Boleto)."""
        if plan_tier not in {"pro", "premium"}:
            raise AsaasAPIError("Plano inválido para cobrança (use 'pro' ou 'premium').")
        spec = PLANOS[plan_tier]
        next_due = (date.today() + timedelta(days=1)).isoformat()

        # No Asaas v3, CREDIT_CARD direto em /subscriptions exige dados brutos do cartão + remoteIp.
        # Para checkout hospedado seguro (invoiceUrl) onde o cliente paga com Cartão ou Pix, usa-se UNDEFINED.
        effective_billing = (
            "UNDEFINED" if billing_type == "CREDIT_CARD" else billing_type
        )
        if effective_billing not in {"UNDEFINED", "PIX", "BOLETO"}:
            effective_billing = "UNDEFINED"

        payload = {
            "customer": customer_id,
            "billingType": effective_billing,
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
            sub = _check_response(resp, "criar assinatura")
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
                "billing_type": effective_billing,
                "invoice_url": invoice_url,
            }
