"""Assistente de Ajuda do Manual alimentado pela mesma API do Gemini (google-genai).

Características:
- Usa a mesma `GEMINI_API_KEY` e modelo (`gemini-3.5-flash-lite`) configurados no sistema.
- Ancorado estritamente no Manual Oficial (`manual_data.py`) — sem alucinar recursos inexistentes.
- Guardrail anti-burla de cota: não responde mérito jurídico (redireciona para a aba Agente Legal GraphRAG).
- Rate limit próprio em memória por usuário/IP (proteção anti-abuso sem gastar cota jurídica).
- Fallback léxico automático sobre os capítulos do manual caso a chave Gemini não esteja configurada ou falhe.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from google import genai
from google.genai import types

from vade_mecum.web.manual_data import (
    ManualChapter,
    build_manual_context_text,
    search_manual_chapters,
)

HELP_SYSTEM_PROMPT_TEMPLATE = """Você é o Assistente Oficial de Ajuda do sistema **Vade Mecum Pro** (`vade-mecum.pro`).
Seu papel é orientar usuários com clareza, simpatia e objetividade sobre **como usar a plataforma**, com base EXCLUSIVA no Manual Oficial abaixo.

REGRAS OBRIGATÓRIAS:
1. Responda sempre em **português do Brasil**, de forma clara, concisa e com passos numerados quando explicar procedimentos.
2. Baseie-se **exclusivamente** no Manual Oficial fornecido abaixo. Não invente botões, preços, planos, integrações ou funcionalidades que não constem no manual.
3. **PROTEÇÃO DE ESCOPO (CRÍTICA):** Você NÃO deve responder consultas de mérito jurídico (ex.: interpretar artigos da CF, CTN, CDC, LC 214, LC 227, calcular prazos legais, analisar casos jurídicos ou explicar leis). Quando o usuário fizer uma pergunta jurídica, recuse educadamente responder o mérito jurídico e oriente-o a fazer essa consulta na aba **💬 Agente Legal GraphRAG** (ou usar a **🔎 Busca Híbrida** para ver o texto literal da lei).
4. Sempre que apropriado, mencione o nome exato da aba/botão da interface (ex.: **💬 Agente GraphRAG**, **🔎 Busca Híbrida**, **🕸️ Explorador de Grafo**, **⚖️ Comparador de Versões**, **👤 Conta & Planos**, **📖 Manual de Uso**).
5. Mantenha as respostas objetivas (idealmente 3 a 10 linhas), fáceis de ler dentro de um widget flutuante.

=== MANUAL OFICIAL DO SISTEMA ===
{manual_text}
"""


class HelpRateLimiter:
    """Rate limiter leve em memória (janela deslizante de 1 hora) por usuário ou IP."""

    def __init__(self, max_requests: int = 20, window_seconds: int = 3600) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._buckets.setdefault(key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False, 0
            q.append(now)
            return True, max(0, self.max_requests - len(q))


def _chapters_to_refs(chapters: list[ManualChapter]) -> list[dict[str, Any]]:
    return [
        {
            "id": ch.id,
            "numero": ch.numero,
            "titulo": ch.titulo,
            "icone": ch.icone,
            "tab_destino": ch.tab_destino,
            "acao_label": ch.acao_label,
        }
        for ch in chapters
    ]


def _build_fallback_answer(question: str, chapters: list[ManualChapter]) -> str:
    if not chapters:
        return (
            "Consulte a aba **📖 Manual de Uso** no menu lateral para ver o passo a passo completo "
            "de todos os recursos do Vade Mecum Pro."
        )
    primary = chapters[0]
    lines = [
        f"Com base no **Capítulo {primary.numero} — {primary.titulo}** do Manual Oficial:",
        "",
        primary.conteudo_markdown.strip(),
    ]
    if len(chapters) > 1:
        others = ", ".join(f"**Cap. {c.numero} ({c.titulo})**" for c in chapters[1:])
        lines.extend(["", f"Veja também no Manual de Uso: {others}."])
    return "\n".join(lines)


class ManualHelpAssistant:
    """Responde dúvidas sobre o uso do Vade Mecum Pro usando Gemini API ancorada no Manual."""

    def __init__(self, api_key: str = "", model: str = "gemini-3.5-flash-lite") -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "gemini-3.5-flash-lite"

    def answer(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        related = search_manual_chapters(question, is_admin=is_admin, top_k=3)
        refs = _chapters_to_refs(related)
        suggested_tab = next((c.tab_destino for c in related if c.tab_destino), None)
        suggested_label = next((c.acao_label for c in related if c.acao_label), None)

        if not self.api_key:
            return {
                "answer": _build_fallback_answer(question, related),
                "capitulos_relacionados": refs,
                "tab_sugerida": suggested_tab,
                "acao_sugerida": suggested_label,
                "modo": "fallback_manual",
                "modelo": None,
            }

        manual_text = build_manual_context_text(is_admin=is_admin)
        system_instruction = HELP_SYSTEM_PROMPT_TEMPLATE.format(manual_text=manual_text)

        contents: list[types.Content] = []
        for turn in (history or [])[-6:]:
            role = "model" if turn.get("role") == "assistant" else "user"
            txt = str(turn.get("content") or "").strip()
            if txt:
                contents.append(
                    types.Content(role=role, parts=[types.Part.from_text(text=txt[:1200])])
                )
        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=question.strip())])
        )

        try:
            client = genai.Client(api_key=self.api_key)
            resp = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.2,
                    max_output_tokens=700,
                ),
            )
            answer_text = (resp.text or "").strip()
            if not answer_text:
                answer_text = _build_fallback_answer(question, related)
                mode = "fallback_manual"
            else:
                mode = "gemini"
        except Exception:  # noqa: BLE001
            answer_text = _build_fallback_answer(question, related)
            mode = "fallback_manual"

        return {
            "answer": answer_text,
            "capitulos_relacionados": refs,
            "tab_sugerida": suggested_tab,
            "acao_sugerida": suggested_label,
            "modo": mode,
            "modelo": self.model if mode == "gemini" else None,
        }
