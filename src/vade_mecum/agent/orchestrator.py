"""Orquestrador Agentic Legal GraphRAG usando o SDK oficial `google-genai`."""

from __future__ import annotations

import json
import re
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from vade_mecum.agent.tools import LegalAgentToolkit

SYSTEM_INSTRUCTION = """Você é um Agente Especialista em Pesquisa Jurídica Brasileira baseado em Grafo de Conhecimento (Vade Mecum Legal GraphRAG).

REGRAS OBRIGATÓRIAS DE PRECISÃO, ESTRUTURA E ANTI-ALUCINAÇÃO:
1. SEMPRE utilize as ferramentas disponíveis antes de responder qualquer pergunta sobre artigos, leis, prazos, tributos, Reforma Tributária (EC 132/2023, LC 214/2025, LC 227/2026) ou súmulas.
2. NUNCA cite números de artigos, incisos, alíneas ou redações de memória sem tê-los recuperado via ferramenta nesta sessão.
3. Estruture SEMPRE a resposta de forma clara e organizada com as seguintes seções:
   ## Síntese Direta
   (resposta objetiva e direta em 1 parágrafo)
   ## Fundamentação Legal
   (liste cada artigo recuperado em tópicos limpos, citando o nome da lei, o número do artigo/parágrafo/inciso e o link oficial retornado em `url_oficial`, no formato `[Nome da Lei - Art. X](url_oficial)`)
   ## Conexões no Grafo de Conhecimento e Súmulas
   (explique explicitamente como as leis recuperadas se relacionam entre si — remissões `REMITE_A`/`CITA`, alterações e súmulas `INTERPRETA` — destacando o impacto prático dessas conexões)
   ## Vigência e Edição Consultada
   (informe a edição do Vade Mecum consultada e destaque alertas de revogação ou veto, se houver)
4. Se um dispositivo recuperado tiver status `REVOGADO` ou `VETADO`, destaque o alerta explicitamente ao usuário e busque a redação ou norma substituta via `navegar_grafo_remissoes`.
5. Quando o usuário perguntar sobre mudanças entre edições ou atualizações legislativas, use `listar_edicoes_vade_mecum` e `comparar_versoes_dispositivo`.
6. NÃO invente URLs nem URNs — utilize exclusivamente os links e identificadores retornados pelas ferramentas. Se a informação não constar na base recuperada, declare a lacuna de forma transparente.
"""

RE_URN_IN_TEXT = re.compile(r"urn:lex:[a-z0-9:;\.\-_!]+", re.IGNORECASE)


class AgentResponse(BaseModel):
    answer: str
    edicoes_consultadas: list[str] = Field(default_factory=list)
    tool_calls_used: list[str] = Field(default_factory=list)
    urns_citadas: list[str] = Field(default_factory=list)
    urns_nao_verificadas: list[str] = Field(default_factory=list)
    alertas_vigencia: list[str] = Field(default_factory=list)
    fontes: list[dict[str, Any]] = Field(default_factory=list)
    grafo_conexoes: dict[str, Any] = Field(default_factory=dict)


def verify_grounding(answer: str, toolkit: LegalAgentToolkit) -> tuple[list[str], list[str], list[str]]:
    """Guardrail pós-geração que valida URNs citadas e gera alertas de dispositivos revogados/vetados."""
    cited = list(dict.fromkeys(RE_URN_IN_TEXT.findall(answer)))
    unverified = [u for u in cited if u not in toolkit.retrieved_urns]
    alerts = [
        f"ATENÇÃO: O dispositivo `{urn}` possui status `{status}` na edição consultada."
        for urn, status in toolkit.revoked_or_vetoed_urns.items()
    ]
    return cited, unverified, alerts


class LegalGraphRAGAgent:
    """Executa ciclo raciocínio -> ferramentas -> resposta verificada com Gemini API."""

    def __init__(
        self,
        toolkit: LegalAgentToolkit,
        api_key: str | None = None,
        model: str = "gemini-3.5-flash-lite",
        max_tool_rounds: int = 8,
    ) -> None:
        self.toolkit = toolkit
        self.model = model
        self.max_tool_rounds = max_tool_rounds
        self._client = genai.Client(api_key=api_key) if api_key else genai.Client()

    def ask(self, question: str, edicao: str | None = None) -> AgentResponse:
        self.toolkit.reset_tracking()
        callable_map = self.toolkit.as_callable_map()
        tools = self.toolkit.as_tool_list()

        user_prompt = question
        if edicao:
            user_prompt = f"[Edição alvo do Vade Mecum: {edicao}]\n{question}"

        contents: list[Any] = [user_prompt]
        tool_calls_log: list[str] = []
        called_signatures: set[tuple[str, str]] = set()

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            tools=tools,
            temperature=0.1,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

        final_text = ""
        for _ in range(self.max_tool_rounds):
            response = self._client.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )

            function_calls = response.function_calls or []
            if not function_calls:
                final_text = (response.text or "").strip()
                break

            # Anexa a resposta do modelo (com function_call parts) ao histórico
            if response.candidates and response.candidates[0].content:
                contents.append(response.candidates[0].content)

            fn_response_parts: list[types.Part] = []
            for fc in function_calls:
                fn_name = fc.name
                fn_args = dict(fc.args or {})
                sig = (fn_name, json.dumps(fn_args, sort_keys=True, ensure_ascii=False))
                tool_calls_log.append(f"{fn_name}({fn_args})")
                if sig in called_signatures:
                    result: dict[str, Any] = {
                        "aviso": (
                            "Esta consulta exata já foi executada nesta sessão. "
                            "Não repita a mesma ferramenta; elabore agora a síntese final com os dados já obtidos."
                        )
                    }
                else:
                    called_signatures.add(sig)
                    func = callable_map.get(fn_name)
                    if func is None:
                        result = {"erro": f"Ferramenta desconhecida: {fn_name}"}
                    else:
                        try:
                            result = func(**fn_args)
                        except Exception as exc:  # noqa: BLE001
                            result = {"erro": str(exc)}
                fn_response_parts.append(
                    types.Part.from_function_response(name=fn_name, response=result)
                )

            contents.append(types.Content(role="user", parts=fn_response_parts))
        else:
            # Rodada final forçada SEM ferramentas para garantir síntese estruturada
            # com tudo que já foi recuperado (evita erro seco de limite de ferramentas).
            contents.append(
                "Limite de ferramentas atingido. Agora redija imediatamente a resposta final "
                "estruturada usando exclusivamente os dispositivos e fontes já retornados acima, "
                "indicando com transparência se algum trecho específico não constar na base."
            )
            synth_config = types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.1,
            )
            synth_resp = self._client.models.generate_content(
                model=self.model,
                contents=contents,
                config=synth_config,
            )
            final_text = (synth_resp.text or "").strip() or (
                "Não foi possível gerar a síntese final com os dispositivos recuperados. "
                "Tente especificar o código da norma e o número exato do artigo."
            )

        cited, unverified, alerts = verify_grounding(final_text, self.toolkit)

        if alerts:
            final_text += "\n\n---\n**Alertas de Vigência (Verificação Automática do Grafo):**\n"
            for alert in alerts:
                final_text += f"- {alert}\n"
        if unverified:
            final_text += (
                "\n**Aviso de Auditoria:** As seguintes URNs citadas não constam nos nós "
                f"recuperados diretamente nesta consulta: {', '.join(unverified)}\n"
            )

        fontes, grafo_conexoes = self.toolkit.build_sources_and_graph()
        return AgentResponse(
            answer=final_text,
            edicoes_consultadas=sorted(self.toolkit.used_editions),
            tool_calls_used=tool_calls_log,
            urns_citadas=cited,
            urns_nao_verificadas=unverified,
            alertas_vigencia=alerts,
            fontes=fontes,
            grafo_conexoes=grafo_conexoes,
        )
