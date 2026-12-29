"""Persistência relacional SQLite (modo WAL) para usuários, assinaturas, cotas e histórico.

Projetado para consumo quase nulo de RAM na VPS compartilhada, com transações atômicas
para controle de cotas Freemium (2/dia), PRO (100/mês) e PREMIUM (ilimitado com Fair Use).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TZ_BR = ZoneInfo("America/Sao_Paulo")


@dataclass(frozen=True)
class PlanSpec:
    tier: str
    nome: str
    preco_brl: float
    limite_diario: int | None
    limite_mensal: int | None
    limite_hora_fair_use: int | None
    max_sessoes: int
    descricao: str


PLANOS: dict[str, PlanSpec] = {
    "free": PlanSpec(
        tier="free",
        nome="Gratuito",
        preco_brl=0.0,
        limite_diario=2,
        limite_mensal=None,
        limite_hora_fair_use=2,
        max_sessoes=1,
        descricao="Até 2 consultas por dia no Agente GraphRAG sem custo.",
    ),
    "pro": PlanSpec(
        tier="pro",
        nome="PRO",
        preco_brl=20.00,
        limite_diario=None,
        limite_mensal=100,
        limite_hora_fair_use=25,
        max_sessoes=2,
        descricao="Até 100 consultas por mês, explorador de grafo completo, diff de versões e histórico.",
    ),
    "premium": PlanSpec(
        tier="premium",
        nome="Premium",
        preco_brl=50.00,
        limite_diario=80,  # Fair Use anti-bot/anti-compartilhamento (equivalente a ~2.400/mês)
        limite_mensal=None,
        limite_hora_fair_use=20,
        max_sessoes=2,
        descricao="Consultas ilimitadas (uso individual justo), prioridade e atualizações antecipadas.",
    ),
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


class SaaSDatabase:
    """Repositório SQLite WAL thread-safe para o SaaS Vade Mecum Pro."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    nome TEXT NOT NULL,
                    password_hash TEXT,
                    google_sub TEXT UNIQUE,
                    role TEXT NOT NULL DEFAULT 'user',
                    plan_tier TEXT NOT NULL DEFAULT 'free',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    asaas_customer_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS subscriptions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    provider TEXT NOT NULL DEFAULT 'asaas',
                    external_id TEXT,
                    plan_tier TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    invoice_url TEXT,
                    current_period_start TEXT,
                    current_period_end TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS usage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    endpoint TEXT NOT NULL,
                    edicao TEXT,
                    query_preview TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_usage_user_created
                    ON usage_events (user_id, endpoint, created_at);

                CREATE TABLE IF NOT EXISTS saved_chats (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    edicao TEXT NOT NULL,
                    pergunta TEXT NOT NULL,
                    resposta_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_chats_user_created
                    ON saved_chats (user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS saved_searches (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    query TEXT NOT NULL,
                    edicao TEXT NOT NULL,
                    norma_codigo TEXT,
                    incluir_revogados INTEGER NOT NULL DEFAULT 0,
                    total_hits INTEGER NOT NULL DEFAULT 0,
                    resultado_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_searches_user_created
                    ON saved_searches (user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS user_sessions (
                    jti TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    user_agent TEXT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                """
            )

    # === USUÁRIOS ===

    def count_users(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            return int(row["c"]) if row else 0

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE lower(email) = lower(?)", (email.strip(),)
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_google_sub(self, google_sub: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE google_sub = ?", (google_sub,)
            ).fetchone()
            return dict(row) if row else None

    def enforce_exclusive_admin(self, admin_email: str) -> None:
        """Garante que apenas o e-mail administrador exclusivo possua role='admin'."""
        target = admin_email.strip().lower()
        if not target:
            return
        now = _utc_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE users SET role = 'user', updated_at = ? WHERE role = 'admin' AND lower(email) != ?",
                (now, target),
            )
            conn.execute(
                "UPDATE users SET role = 'admin', is_active = 1, updated_at = ? WHERE lower(email) = ?",
                (now, target),
            )

    def create_user(
        self,
        *,
        email: str,
        nome: str,
        password_hash: str | None = None,
        google_sub: str | None = None,
        role: str | None = None,
        plan_tier: str = "free",
        admin_email: str = "diocelio@bluestars.com.br",
    ) -> dict[str, Any]:
        now = _utc_iso()
        uid = uuid.uuid4().hex
        norm_email = email.strip().lower()
        exclusive_admin = admin_email.strip().lower()
        with self._lock, self._connect() as conn:
            # Somente o e-mail do administrador exclusivo recebe role='admin'
            if norm_email == exclusive_admin:
                effective_role = "admin"
            elif role == "admin":
                effective_role = "user"
            else:
                effective_role = role or "user"
            conn.execute(
                """
                INSERT INTO users (id, email, nome, password_hash, google_sub, role, plan_tier, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (uid, norm_email, nome.strip(), password_hash, google_sub, effective_role, plan_tier, now, now),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return dict(row)

    def link_google_sub(self, user_id: str, google_sub: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE users SET google_sub = ?, updated_at = ? WHERE id = ?",
                (google_sub, _utc_iso(), user_id),
            )

    def update_user_admin(
        self,
        user_id: str,
        *,
        plan_tier: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
        admin_email: str = "diocelio@bluestars.com.br",
    ) -> dict[str, Any] | None:
        current = self.get_user_by_id(user_id)
        if not current:
            return None
        exclusive_admin = admin_email.strip().lower()
        is_target_admin = str(current["email"]).strip().lower() == exclusive_admin

        if role is not None:
            if role == "admin" and not is_target_admin:
                raise PermissionError(
                    f"Acesso administrativo é exclusivo de {exclusive_admin}."
                )
            if role != "admin" and is_target_admin:
                raise PermissionError(
                    "Não é permitido remover a permissão do administrador exclusivo."
                )
        if is_active is False and is_target_admin:
            raise PermissionError("Não é permitido desativar a conta do administrador exclusivo.")

        fields: list[str] = []
        values: list[Any] = []
        if plan_tier is not None and plan_tier in PLANOS:
            fields.append("plan_tier = ?")
            values.append(plan_tier)
        if role in {"user", "admin"}:
            fields.append("role = ?")
            values.append(role)
        if is_active is not None:
            fields.append("is_active = ?")
            values.append(1 if is_active else 0)
        if not fields:
            return current
        fields.append("updated_at = ?")
        values.append(_utc_iso())
        values.append(user_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", values)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def set_asaas_customer_id(self, user_id: str, customer_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE users SET asaas_customer_id = ?, updated_at = ? WHERE id = ?",
                (customer_id, _utc_iso(), user_id),
            )

    def list_users_with_usage(self, limit: int = 200) -> list[dict[str, Any]]:
        month_start = _utc_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT u.id, u.email, u.nome, u.role, u.plan_tier, u.is_active, u.created_at,
                       (SELECT COUNT(*) FROM usage_events e
                        WHERE e.user_id = u.id AND e.endpoint = 'ask' AND e.created_at >= ?) AS consultas_mes
                FROM users u
                ORDER BY u.created_at DESC
                LIMIT ?
                """,
                (month_start, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # === SESSÕES (CONTROLE DE SESSÕES SIMULTÂNEAS) ===

    def register_session(
        self, user_id: str, jti: str, expires_at: datetime, plan_tier: str, user_agent: str = ""
    ) -> None:
        spec = PLANOS.get(plan_tier, PLANOS["free"])
        now_iso = _utc_iso()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE expires_at < ?", (now_iso,))
            conn.execute(
                """
                INSERT INTO user_sessions (jti, user_id, user_agent, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (jti, user_id, user_agent[:200], now_iso, expires_at.isoformat()),
            )
            # Mantém no máximo N sessões ativas (Fair Use)
            rows = conn.execute(
                "SELECT jti FROM user_sessions WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            if len(rows) > spec.max_sessoes:
                stale = [r["jti"] for r in rows[spec.max_sessoes :]]
                conn.executemany("DELETE FROM user_sessions WHERE jti = ?", [(x,) for x in stale])

    def is_session_valid(self, jti: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM user_sessions WHERE jti = ?", (jti,)
            ).fetchone()
            if not row:
                return False
            return str(row["expires_at"]) >= _utc_iso()

    def revoke_session(self, jti: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE jti = ?", (jti,))

    # === QUOTAS (FREEMIUM 2/DIA, PRO 100/MÊS, PREMIUM ILIMITADO COM FAIR USE) ===

    def get_quota_status(self, user: dict[str, Any]) -> dict[str, Any]:
        plan_tier = user.get("plan_tier") or "free"
        spec = PLANOS.get(plan_tier, PLANOS["free"])
        is_admin = user.get("role") == "admin"

        now_utc = _utc_now()
        now_br = now_utc.astimezone(TZ_BR)
        start_day_utc = now_br.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        start_month_utc = now_br.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        start_hour_utc = now_utc - timedelta(hours=1)

        with self._connect() as conn:
            used_day = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM usage_events WHERE user_id = ? AND endpoint = 'ask' AND created_at >= ?",
                    (user["id"], start_day_utc.isoformat()),
                ).fetchone()["c"]
            )
            used_month = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM usage_events WHERE user_id = ? AND endpoint = 'ask' AND created_at >= ?",
                    (user["id"], start_month_utc.isoformat()),
                ).fetchone()["c"]
            )
            used_hour = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM usage_events WHERE user_id = ? AND endpoint = 'ask' AND created_at >= ?",
                    (user["id"], start_hour_utc.isoformat()),
                ).fetchone()["c"]
            )

        if is_admin:
            return {
                "allowed": True,
                "plan_tier": plan_tier,
                "plan_nome": f"{spec.nome} (Admin)",
                "window": "ilimitado",
                "used": used_month,
                "limit": None,
                "remaining": None,
                "used_day": used_day,
                "used_month": used_month,
                "reason": "",
            }

        if plan_tier == "free":
            limit = spec.limite_diario or 2
            allowed = used_day < limit
            return {
                "allowed": allowed,
                "plan_tier": "free",
                "plan_nome": spec.nome,
                "window": "dia",
                "used": used_day,
                "limit": limit,
                "remaining": max(0, limit - used_day),
                "used_day": used_day,
                "used_month": used_month,
                "reason": ""
                if allowed
                else "Você atingiu o limite gratuito de 2 consultas por dia. Faça upgrade para o plano PRO (R$ 20/mês) ou Premium (R$ 50/mês).",
            }

        if plan_tier == "pro":
            limit = spec.limite_mensal or 100
            allowed = used_month < limit
            return {
                "allowed": allowed,
                "plan_tier": "pro",
                "plan_nome": spec.nome,
                "window": "mes",
                "used": used_month,
                "limit": limit,
                "remaining": max(0, limit - used_month),
                "used_day": used_day,
                "used_month": used_month,
                "reason": ""
                if allowed
                else "Você atingiu as 100 consultas mensais do plano PRO. Faça upgrade para o plano Premium (R$ 50/mês) para uso ilimitado.",
            }

        # Premium: ilimitado para uso individual justo (proteção anti-bot por hora/dia)
        hour_cap = spec.limite_hora_fair_use or 20
        day_cap = spec.limite_diario or 80
        allowed = used_hour < hour_cap and used_day < day_cap
        reason = ""
        if not allowed:
            reason = (
                "Limite temporário de uso justo (Fair Use) atingido para proteger a estabilidade da plataforma. "
                "Aguarde alguns minutos e tente novamente."
            )
        return {
            "allowed": allowed,
            "plan_tier": "premium",
            "plan_nome": spec.nome,
            "window": "ilimitado",
            "used": used_month,
            "limit": None,
            "remaining": None,
            "used_day": used_day,
            "used_month": used_month,
            "reason": reason,
        }

    def check_and_record_ask(
        self, user: dict[str, Any], edicao: str, pergunta: str
    ) -> dict[str, Any]:
        """Verifica cota de forma atômica (com lock) e registra o consumo quando autorizado."""
        with self._lock:
            status = self.get_quota_status(user)
            if not status["allowed"]:
                return status
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO usage_events (user_id, endpoint, edicao, query_preview, created_at)
                    VALUES (?, 'ask', ?, ?, ?)
                    """,
                    (user["id"], edicao, pergunta[:180], _utc_iso()),
                )
            return self.get_quota_status(user)

    # === ASSINATURAS ASAAS ===

    def create_or_update_subscription(
        self,
        *,
        user_id: str,
        external_id: str,
        plan_tier: str,
        status: str,
        invoice_url: str = "",
        period_days: int = 31,
    ) -> dict[str, Any]:
        now = _utc_now()
        now_iso = now.isoformat()
        end_iso = (now + timedelta(days=period_days)).isoformat()
        sub_id = uuid.uuid4().hex

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM subscriptions WHERE external_id = ?", (external_id,)
            ).fetchone()
            if existing:
                sub_id = str(existing["id"])
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET plan_tier = ?, status = ?, invoice_url = coalesce(nullif(?, ''), invoice_url),
                        current_period_start = ?, current_period_end = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (plan_tier, status, invoice_url, now_iso, end_iso, now_iso, sub_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO subscriptions (
                        id, user_id, provider, external_id, plan_tier, status, invoice_url,
                        current_period_start, current_period_end, created_at, updated_at
                    )
                    VALUES (?, ?, 'asaas', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sub_id, user_id, external_id, plan_tier, status, invoice_url, now_iso, end_iso, now_iso, now_iso),
                )

            if status == "active":
                conn.execute(
                    "UPDATE users SET plan_tier = ?, updated_at = ? WHERE id = ?",
                    (plan_tier, now_iso, user_id),
                )
            elif status in {"canceled", "overdue"}:
                conn.execute(
                    "UPDATE users SET plan_tier = 'free', updated_at = ? WHERE id = ?",
                    (now_iso, user_id),
                )

            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
            return dict(row)

    def find_subscription_by_external_id(self, external_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE external_id = ?", (external_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_user_subscriptions(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM subscriptions WHERE user_id = ? ORDER BY updated_at DESC LIMIT 5",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # === HISTÓRICO DE CONSULTAS (AGENTE GRAPHRAG) E BUSCAS HÍBRIDAS POR USUÁRIO ===

    def save_chat_entry(
        self, user_id: str, edicao: str, pergunta: str, resposta: dict[str, Any]
    ) -> str:
        cid = uuid.uuid4().hex[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO saved_chats (id, user_id, edicao, pergunta, resposta_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, user_id, edicao, pergunta, json.dumps(resposta, ensure_ascii=False), _utc_iso()),
            )
        return cid

    def list_user_chats(
        self, user_id: str, limit: int = 50, q: str = "", include_payload: bool = True
    ) -> list[dict[str, Any]]:
        query_filter = q.strip()
        with self._connect() as conn:
            if query_filter:
                like = f"%{query_filter}%"
                rows = conn.execute(
                    """
                    SELECT id, edicao, pergunta, resposta_json, created_at
                    FROM saved_chats
                    WHERE user_id = ? AND lower(pergunta) LIKE lower(?)
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, edicao, pergunta, resposta_json, created_at
                    FROM saved_chats
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                parsed = json.loads(d.pop("resposta_json"))
                d["fontes_count"] = len(parsed.get("fontes") or [])
                if include_payload:
                    d["resposta"] = parsed
                out.append(d)
            return out

    def get_user_chat(self, user_id: str, chat_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, edicao, pergunta, resposta_json, created_at
                FROM saved_chats
                WHERE id = ? AND user_id = ?
                """,
                (chat_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["resposta"] = json.loads(d.pop("resposta_json"))
            return d

    def delete_user_chat(self, user_id: str, chat_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM saved_chats WHERE id = ? AND user_id = ?",
                (chat_id, user_id),
            )
            return cur.rowcount > 0

    def save_search_entry(
        self,
        *,
        user_id: str,
        query: str,
        edicao: str,
        norma_codigo: str | None,
        incluir_revogados: bool,
        resultado: dict[str, Any],
    ) -> str:
        sid = uuid.uuid4().hex[:12]
        total_hits = int(resultado.get("total") or len(resultado.get("hits") or []))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO saved_searches (
                    id, user_id, query, edicao, norma_codigo, incluir_revogados,
                    total_hits, resultado_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    query.strip(),
                    edicao,
                    (norma_codigo or "").strip() or None,
                    1 if incluir_revogados else 0,
                    total_hits,
                    json.dumps(resultado, ensure_ascii=False),
                    _utc_iso(),
                ),
            )
        return sid

    def list_user_searches(
        self, user_id: str, limit: int = 50, q: str = ""
    ) -> list[dict[str, Any]]:
        query_filter = q.strip()
        with self._connect() as conn:
            if query_filter:
                like = f"%{query_filter}%"
                rows = conn.execute(
                    """
                    SELECT id, query, edicao, norma_codigo, incluir_revogados, total_hits, created_at
                    FROM saved_searches
                    WHERE user_id = ? AND lower(query) LIKE lower(?)
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, query, edicao, norma_codigo, incluir_revogados, total_hits, created_at
                    FROM saved_searches
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["incluir_revogados"] = bool(d["incluir_revogados"])
                out.append(d)
            return out

    def get_user_search(self, user_id: str, search_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, query, edicao, norma_codigo, incluir_revogados, total_hits, resultado_json, created_at
                FROM saved_searches
                WHERE id = ? AND user_id = ?
                """,
                (search_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["incluir_revogados"] = bool(d["incluir_revogados"])
            d["resultado"] = json.loads(d.pop("resultado_json"))
            return d

    def delete_user_search(self, user_id: str, search_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM saved_searches WHERE id = ? AND user_id = ?",
                (search_id, user_id),
            )
            return cur.rowcount > 0
