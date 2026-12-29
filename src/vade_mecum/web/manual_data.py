"""Base única de verdade do Manual Oficial de Uso do Vade Mecum Pro.

Alimenta simultaneamente:
1. A aba interativa `📖 Manual de Uso` no workspace (`/app`) via `GET /api/manual`.
2. O Assistente Suspenso à Direita (Gemini API) via `POST /api/help/ask`.

O capítulo administrativo (`admin_only=True`) só é incluído quando o solicitante
for o administrador exclusivo da plataforma (`ADMIN_EMAIL`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ManualChapter:
    id: str
    numero: int
    titulo: str
    resumo: str
    icone: str
    tab_destino: str | None
    acao_label: str | None
    conteudo_markdown: str
    palavras_chave: tuple[str, ...] = field(default_factory=tuple)
    admin_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "numero": self.numero,
            "titulo": self.titulo,
            "resumo": self.resumo,
            "icone": self.icone,
            "tab_destino": self.tab_destino,
            "acao_label": self.acao_label,
            "conteudo_markdown": self.conteudo_markdown,
            "palavras_chave": list(self.palavras_chave),
            "admin_only": self.admin_only,
        }


MANUAL_CHAPTERS: tuple[ManualChapter, ...] = (
    ManualChapter(
        id="primeiros-passos",
        numero=1,
        titulo="Primeiros Passos, Login e Navegação",
        resumo="Como criar sua conta, entrar com Google, alternar tema claro/escuro e selecionar a edição do Vade Mecum.",
        icone="🚀",
        tab_destino="chat",
        acao_label="Ir para o Agente GraphRAG",
        palavras_chave=(
            "login",
            "entrar",
            "cadastro",
            "google",
            "conta",
            "tema",
            "claro",
            "escuro",
            "dark",
            "edicao",
            "cota",
            "sidebar",
            "menu",
        ),
        conteudo_markdown="""### 1.1 Criando sua conta ou entrando com o Google
1. Acesse **`https://vade-mecum.pro`** e clique em **Acessar a Plataforma** ou **Começar grátis**.
2. No modal de autenticação você pode escolher entre:
   - **Continuar com o Google:** login imediato em 1 clique usando sua conta Google (sem precisar criar senha).
   - **E-mail e senha:** informe seu nome, e-mail e uma senha com no mínimo 6 caracteres.
3. Assim que entrar, sua conta começa automaticamente no plano **Gratuito (Freemium)** com direito a **2 consultas por dia** no Agente Legal GraphRAG.

### 1.2 Barra lateral, Edição Ativa e Tema Claro/Escuro
- **Alternar Tema (🌙 / ☀️):** no topo da barra lateral (e na página inicial), clique no botão de lua/sol para alternar entre o **Tema Claro** e o **Tema Escuro** — sua preferência fica salva no navegador e o grafo adapta automaticamente as cores de contraste.
- **Edição Ativa do Vade Mecum:** no rodapé da barra lateral, o seletor **Edição Ativa** define qual versão temporal da legislação será consultada (`Mais recente (live)` ou uma edição histórica específica, como `v2027.1-fev`).
- **Cartão de Conta e Barra de Cota:** mostra seu nome, plano atual (`FREE`, `PRO` ou `PREMIUM`) e o progresso de consumo em tempo real.
- **Indicadores de Status:** os pontos coloridos no rodapé exibem a saúde do banco de grafos (**Neo4j**) e do modelo de IA (**Gemini**).
""",
    ),
    ManualChapter(
        id="agente-graphrag",
        numero=2,
        titulo="Agente Legal GraphRAG, Histórico, Cópia e PDF",
        resumo="Como fazer perguntas jurídicas, usar o painel lateral estilo ChatGPT sem gastar cota, copiar respostas e exportar em PDF vetorial.",
        icone="💬",
        tab_destino="chat",
        acao_label="Abrir Agente GraphRAG",
        palavras_chave=(
            "agente",
            "chat",
            "graphrag",
            "pergunta",
            "historico",
            "chatgpt",
            "copiar",
            "markdown",
            "pdf",
            "exportar",
            "imprimir",
            "reabrir",
            "cota",
            "nova consulta",
            "excluir",
        ),
        conteudo_markdown="""### 2.1 Como fazer uma consulta ao Agente Legal GraphRAG
1. Abra a aba **💬 Agente GraphRAG**.
2. Digite sua dúvida jurídica em linguagem natural ou citando dispositivos exatos — por exemplo:
   - *"Como funciona a não cumulatividade do IBS no art. 156-A da CF e na LC 214/2025?"*
   - *"Qual o prazo decadencial e prescricional no CTN (arts. 173 e 174) e quais súmulas se aplicam?"*
   - *"O que o CDC dispõe no art. 42 sobre exposição do consumidor inadimplente?"*
3. Você também pode clicar nos **prompts rápidos** acima do chat para testar imediatamente.

### 2.2 Estrutura de cada resposta verificada
Toda resposta do agente é ancorada em dispositivos recuperados do grafo (nunca de memória) e apresenta:
- **Síntese Direta e Fundamentação Legal:** texto estruturado com artigos, parágrafos, incisos e links oficiais clicáveis.
- **📚 Fontes Oficiais e Links Diretos:** cartões com acesso direto ao **Portal do Planalto**, **LexML URN** e portais do **STF/STJ**, além de chips clicáveis de cada dispositivo que abrem o artigo diretamente no **Explorador de Grafo**.
- **🕸️ Perspectiva do Grafo de Conhecimento:** minigrafo interativo colorido por categoria jurídica, com setas direcionais saindo da borda dos nós mostrando relações (`REMITE_A`, `CITA`, `ALTERA`, `INTERPRETA`).

### 2.3 Painel Lateral de Histórico (Estilo ChatGPT)
- À esquerda da área de chat fica o painel de **Histórico de Consultas**, agrupado cronologicamente em **Hoje**, **Últimos 7 dias** e **Anteriores**.
- **Retomar sem gastar cota:** clique em qualquer consulta salva para restaurar instantaneamente a pergunta, a resposta formatada, os links oficiais e o minigrafo SVG — **reabrir consultas salvas NÃO consome sua cota**.
- **Filtrar e organizar:** use a caixa **Filtrar histórico...** para localizar consultas por palavra-chave, clique em **`+ Nova Consulta`** para limpar a tela, use o botão **🗑️** para remover um item ou **🕘 Histórico / ◧** para recolher/expandir o painel lateral.

### 2.4 Copiar Resultado e Exportar para PDF Vetorial
No rodapé de qualquer resposta do Agente (nova ou reaberta do histórico), há três botões:
- **📋 Copiar texto:** copia um parecer limpo (sem caracteres Markdown) já contendo as **Fontes Oficiais com URLs** e as **Conexões no Grafo**, pronto para colar no Word, Google Docs ou e-mail.
- **📝 Copiar Markdown:** copia em formato Markdown com links `[Norma](URL)` para Notion, Obsidian ou editores técnicos.
- **📄 Exportar PDF:** abre uma pré-visualização A4 formatada com cabeçalho institucional, pergunta, parecer, links clicáveis, **grafo SVG colorido em alta definição vetorial** (adaptado automaticamente para papel branco mesmo se você estiver no tema escuro) e rodapé. No diálogo de impressão do navegador, escolha **Salvar como PDF**.
""",
    ),
    ManualChapter(
        id="busca-hibrida",
        numero=3,
        titulo="Busca Híbrida (Léxica BM25 + Semântica + Grafo)",
        resumo="Como pesquisar artigos exatos e conceitos combinando BM25, embeddings semânticos, filtros e histórico lateral de buscas.",
        icone="🔎",
        tab_destino="search",
        acao_label="Abrir Busca Híbrida",
        palavras_chave=(
            "busca",
            "hibrida",
            "lexica",
            "bm25",
            "semantica",
            "filtro",
            "norma",
            "revogados",
            "score",
            "historico de buscas",
            "reexecutar",
            "artigo",
        ),
        conteudo_markdown="""### 3.1 Quando usar a Busca Híbrida em vez do Agente
- Use a **🔎 Busca Híbrida** quando quiser inspecionar diretamente os **dispositivos literais da lei** (caput, parágrafos, incisos e alíneas), comparar pontuações de relevância ou filtrar por uma norma específica — **a Busca Híbrida não consome sua cota de consultas do Agente GraphRAG**.
- Use o **💬 Agente GraphRAG** quando quiser uma análise jurídica sintetizada, cruzando múltiplas leis e súmulas com explicação estruturada.

### 3.2 Como pesquisar e interpretar os resultados
1. Digite termos jurídicos ou citações exatas (ex.: `art. 173 CTN decadência` ou `split payment IBS CBS`).
2. Opcionalmente, filtre por **Norma** (ex.: `CF88`, `CTN`, `LC214`, `LC227`, `CDC`, `CPC`) e marque **Incluir revogados** se quiser visualizar redações históricas revogadas ou vetadas.
3. O sistema detecta automaticamente a intenção da busca e combina:
   - **BM25 (Léxico):** precisão exata em números de artigos, siglas e termos técnicos;
   - **Semântico:** compreensão por significado e sinônimos;
   - **Grafo:** bônus de contexto por remissões e súmulas vinculadas.
4. Cada cartão de resultado traz os botões **Ver no Grafo** (abre a rede visual do artigo) e **Diff Versões** (abre o comparador temporal).

### 3.3 Histórico Lateral de Buscas Híbridas
- Todas as buscas feitas enquanto você está logado ficam salvas no painel lateral esquerdo (**Hoje**, **Últimos 7 dias**, **Anteriores**).
- Clique em qualquer busca anterior para restaurar filtros e resultados instantaneamente; se quiser atualizar os resultados contra uma nova edição do Vade Mecum, clique em **🔄 Reexecutar na edição atual**.
""",
    ),
    ManualChapter(
        id="explorador-grafo",
        numero=4,
        titulo="Explorador Visual de Grafo (Cores, Categorias e Setas)",
        resumo="Entenda o significado de cada cor, formato de nó, seta direcional, profundidade de saltos e filtros no grafo jurídico.",
        icone="🕸️",
        tab_destino="graph",
        acao_label="Abrir Explorador de Grafo",
        palavras_chave=(
            "grafo",
            "cores",
            "categoria",
            "categorias",
            "setas",
            "relacoes",
            "remite",
            "cita",
            "altera",
            "revoga",
            "interpreta",
            "losango",
            "sumula",
            "profundidade",
            "saltos",
            "urn",
            "inspetor",
        ),
        conteudo_markdown="""### 4.1 Como navegar pelo Explorador de Grafo
1. Você pode abrir o grafo clicando em **Ver no Grafo** em qualquer resultado de busca, clicando no chip de um artigo nas fontes do Agente ou colando uma **URN LexML** diretamente na aba **🕸️ Explorador de Grafo** (ex.: `urn:lex:br:federal:lei.complementar:2026-01-13;227!art1`).
2. Escolha a **profundidade**: **1 salto (direto)** mostra vizinhos imediatos; **2 saltos (expandido)** revela conexões indiretas entre leis.
3. Clique em qualquer nó do desenho para abrir o texto completo no **Inspetor de Nó** à direita e clique em **Centralizar Grafo Neste Nó** para continuar navegando pela rede.

### 4.2 Sistema de Cores por Categoria Jurídica
Cada nó é colorido segundo o ramo jurídico da norma:
- **Azul (`Constitucional`):** Constituição Federal (`CF88`) e `LINDB`.
- **Verde-Teal (`Reforma Tributária`):** `EC132`, `LC214` (IBS/CBS) e `LC227` (CGIBS/ITCMD).
- **Verde Esmeralda (`Tributário Clássico`):** `CTN`, `LEF`, `LC87`, `LC116` e `LC123`.
- **Índigo (`Civil, Processo e Consumo`):** `CC`, `CPC` e `CDC`.
- **Vermelho (`Penal e Processo Penal`):** `CP` e `CPP`.
- **Âmbar (`Trabalho e Social`):** `CLT` e `ECA`.
- **Violeta em formato de Losango (`Súmulas STF / STJ`):** Súmulas Vinculantes e Comuns.
- *Borda tracejada vermelha:* indica dispositivo **REVOGADO** ou **VETADO**.

### 4.3 Setas Direcionais e Tipos de Relação
As setas curvas saem exatamente da borda do nó de origem e apontam para o nó de destino:
- **`REMITE_A` / `CITA`:** o dispositivo faz remissão ou referência expressa a outro artigo/lei.
- **`ALTERA`:** nova lei ou emenda modificou a redação do dispositivo alvo.
- **`REVOGA`:** revogação expressa ou parcial.
- **`INTERPRETA`:** Súmula do STF ou STJ que consolida interpretação sobre o artigo.
- **`PAI_DE`:** relação hierárquica estrutural (Artigo → Parágrafo → Inciso → Alínea).

Use os checkboxes no topo do grafo para filtrar quais **Categorias** e **Tipos de Relação** deseja exibir.
""",
    ),
    ManualChapter(
        id="comparador-diff",
        numero=5,
        titulo="Comparador Temporal de Versões (Diff do Vade Mecum)",
        resumo="Compare redações e status de vigência de um mesmo dispositivo entre duas edições do Vade Mecum.",
        icone="⚖️",
        tab_destino="diff",
        acao_label="Abrir Comparador de Versões",
        palavras_chave=(
            "diff",
            "versao",
            "versoes",
            "comparador",
            "temporal",
            "edicoes",
            "alteracao",
            "vigencia",
            "redacao",
            "historico legislativo",
        ),
        conteudo_markdown="""### 5.1 Para que serve o Comparador de Versões
O Vade Mecum Pro versiona cada dispositivo com identificador **URN LexML + hash SHA-256** por edição. Assim, quando uma nova lei altera um artigo (por exemplo, alterações da Reforma Tributária entre edições), você consegue auditar exatamente o que mudou.

### 5.2 Como comparar duas edições
1. Clique em **Diff Versões** em qualquer card da Busca Híbrida (a URN já vai preenchida) ou abra a aba **⚖️ Comparador de Versões** e informe a URN do dispositivo.
2. Selecione a **Edição A** (mais antiga) e a **Edição B** (mais recente).
3. Clique em **Comparar**: o sistema mostra lado a lado a redação e o status (`VIGENTE`, `REVOGADO`, `VETADO`, `AUSENTE`) em cada edição, além do **diff unificado** destacando exatamente as palavras inseridas ou removidas.
""",
    ),
    ManualChapter(
        id="planos-asaas",
        numero=6,
        titulo="Planos, Cotas e Pagamento Seguro (Asaas)",
        resumo="Diferenças entre Freemium, PRO e Premium, preenchimento obrigatório de CPF/CNPJ e ativação automática via Pix ou Cartão.",
        icone="💳",
        tab_destino="account",
        acao_label="Ver Planos e Minha Conta",
        palavras_chave=(
            "plano",
            "planos",
            "preco",
            "valor",
            "pro",
            "premium",
            "gratuito",
            "freemium",
            "cota",
            "limite",
            "asaas",
            "pix",
            "cartao",
            "boleto",
            "cpf",
            "cnpj",
            "assinatura",
            "pagar",
            "upgrade",
            "cancelar",
        ),
        conteudo_markdown="""### 6.1 Comparativo dos Planos
| Plano | Valor | Limite no Agente GraphRAG | Recursos Incluídos |
|---|---|---|---|
| **Gratuito (Freemium)** | **R$ 0/mês** | **2 consultas por dia** | Agente GraphRAG, Busca Híbrida, links oficiais, grafo inline, PDF e histórico |
| **Plano PRO** | **R$ 20/mês** | **100 consultas por mês** | Tudo do Gratuito + maior volume mensal e até 2 sessões simultâneas |
| **Plano Premium** | **R$ 50/mês** | **Ilimitado** *(uso individual justo)* | Tudo do PRO + uso contínuo para advogados, tributaristas e escritórios |

> **Importante:** reabrir consultas salvas no histórico, usar a **Busca Híbrida**, explorar o **Grafo Visual**, usar o **Comparador de Versões** e tirar dúvidas no **Assistente do Manual** **NÃO descontam** da sua cota de consultas ao Agente.

### 6.2 Como assinar o Plano PRO ou Premium (Passo a Passo)
1. Acesse a aba **👤 Conta & Planos** (estando logado na sua conta).
2. Preencha seu **CPF (11 dígitos)** ou **CNPJ (14 dígitos)** no campo indicado — a máscara é aplicada automaticamente e o sistema valida os dígitos verificadores.
   - *Por exigência do banco/Asaas, os botões **Assinar PRO** e **Assinar Premium** ficam desabilitados até que um CPF ou CNPJ válido seja informado.*
3. Escolha sua forma preferencial (**Pix ou Cartão na fatura segura Asaas**, **Somente Pix** ou **Boleto Bancário**).
4. Clique no botão do plano desejado: o link da fatura segura do Asaas abrirá automaticamente.
5. Assim que o pagamento via Pix ou Cartão é confirmado pelo Asaas, o **webhook automático ativa seu plano em segundos** — basta atualizar a página para ver seu novo limite liberado.
""",
    ),
    ManualChapter(
        id="fontes-privacidade",
        numero=7,
        titulo="Fontes Oficiais, Vigência e Privacidade",
        resumo="Origem pública das normas (Planalto, LexML, STF/STJ), alertas de revogação e isolamento dos seus dados.",
        icone="🛡️",
        tab_destino="chat",
        acao_label="Consultar Base Oficial",
        palavras_chave=(
            "fontes",
            "oficiais",
            "planalto",
            "lexml",
            "stf",
            "stj",
            "sumulas",
            "revogado",
            "vetado",
            "vigencia",
            "privacidade",
            "seguranca",
            "dados",
            "lgpd",
        ),
        conteudo_markdown="""### 7.1 Base Legislativa Oficial Aberta
O Vade Mecum Pro indexa textos públicos oficiais do **Portal da Legislação do Planalto**, identificadores **LexML Brasil** e **Súmulas Oficiais do STF e STJ**, cobrindo:
- **Constitucional:** Constituição Federal de 1988 (`CF88`) e `LINDB`.
- **Códigos Fundamentais:** `CC`, `CPC`, `CP`, `CPP`, `CLT`, `CDC` e `ECA`.
- **Tributário e Reforma Tributária:** `CTN`, `LEF`, `LC 87/96`, `LC 116/03`, `LC 123/06`, **`EC 132/2023`**, **`LC 214/2025`** e **`LC 227/2026`**.
- **Jurisprudência Vinculante e Consolidada:** Súmulas Vinculantes e Comuns do STF e STJ conectadas diretamente aos artigos interpretados.

### 7.2 Guardrails de Vigência e Privacidade
- **Detecção de revogações e vetos:** o parser identifica automaticamente redações riscadas (`<strike>`), dispositivos revogados e vetos, emitindo alertas visuais vermelhos sempre que um artigo citado estiver `REVOGADO` ou `VETADO`.
- **Isolamento por conta:** suas consultas salvas, buscas híbridas e histórico ficam isolados exclusivamente na sua conta de usuário.
- **Aviso profissional:** o Vade Mecum Pro é uma ferramenta de pesquisa e apoio técnico; confira sempre os links oficiais exibidos em cada resposta antes de protocolar peças ou emitir pareceres finais.
""",
    ),
    ManualChapter(
        id="faq-solucoes",
        numero=8,
        titulo="Perguntas Frequentes (FAQ) e Solução de Problemas",
        resumo="Respostas rápidas para dúvidas comuns sobre cotas, PDF, CPF, histórico, cache do navegador e buscas.",
        icone="❓",
        tab_destino=None,
        acao_label=None,
        palavras_chave=(
            "faq",
            "duvidas",
            "ajuda",
            "erro",
            "problema",
            "popup",
            "bloqueado",
            "cache",
            "atualizar",
            "cota atingida",
            "cpf invalido",
            "lento",
            "suporte",
        ),
        conteudo_markdown="""### 8.1 Reabrir uma consulta do histórico consome minha cota?
**Não.** Reabrir qualquer consulta salva no painel lateral do Agente GraphRAG restaura instantaneamente a resposta, as fontes e o minigrafo diretamente do banco de dados, sem chamar a IA novamente e sem consumir sua cota.

### 8.2 Cliquei em "Exportar PDF" e nada abriu — o que fazer?
Verifique se o navegador bloqueou popups para `vade-mecum.pro`. Caso o popup seja bloqueado, o sistema aciona automaticamente o modo de impressão interna em segundo plano. No diálogo de impressão, selecione **Salvar como PDF** e certifique-se de manter a opção **"Gráficos de plano de fundo"** ativada para preservar o cabeçalho e as cores do grafo.

### 8.3 O botão "Assinar PRO / Premium" está desabilitado
Por exigência do gateway de pagamentos Asaas, é obrigatório informar um **CPF (11 dígitos)** ou **CNPJ (14 dígitos)** matematicamente válido. Assim que você concluir a digitação de um documento válido, o aviso abaixo do campo fica verde e os botões são liberados na hora.

### 8.4 Atingi minhas 2 consultas gratuitas do dia — e agora?
- A cota gratuita renova automaticamente à **meia-noite (horário de Brasília)**.
- Enquanto isso, você continua podendo usar livremente a **🔎 Busca Híbrida**, o **🕸️ Explorador de Grafo**, o **⚖️ Comparador de Versões** e consultar todo o seu **histórico salvo**.
- Se precisar continuar consultando o Agente imediatamente, faça upgrade em **👤 Conta & Planos** (PRO R$ 20/mês ou Premium R$ 50/mês).

### 8.5 A interface parece desatualizada após uma novidade
Faça um recarregamento forçado para limpar o cache do navegador:
- **Mac:** `Cmd + Shift + R`
- **Windows / Linux:** `Ctrl + Shift + R`
""",
    ),
    ManualChapter(
        id="painel-admin",
        numero=9,
        titulo="Guia Exclusivo do Administrador",
        resumo="Operação do Painel Admin exclusivo (diocelio@bluestars.com.br): APIs, usuários, ingestão Planalto e Súmulas.",
        icone="⚙️",
        tab_destino="admin",
        acao_label="Abrir Painel Admin",
        admin_only=True,
        palavras_chave=(
            "admin",
            "administrador",
            "chave",
            "api",
            "gemini",
            "neo4j",
            "google oauth",
            "asaas",
            "usuarios",
            "ingestao",
            "planalto",
            "sumulas",
            "upload",
            "env",
            "webhook",
        ),
        conteudo_markdown="""### 9.1 Acesso Exclusivo e Segurança
- O **Painel Administrativo** é travado por dupla verificação no servidor (`role == 'admin'` **E** `email == ADMIN_EMAIL`, configurado para `diocelio@bluestars.com.br`).
- Usuários comuns não veem o botão no menu, não podem acessar `/api/admin/*` (HTTP 403) e não podem ser promovidos a administrador.

### 9.2 Credenciais e Integrações (`.env` persistente na VPS)
No card **Credenciais** você configura sem reiniciar o servidor:
- **Gemini API Key + Modelo Generativo:** alimenta o Agente Legal GraphRAG e este Assistente do Manual (`gemini-3.5-flash-lite` recomendado).
- **Google OAuth Client ID:** habilita o botão **Continuar com o Google** no login.
- **Asaas (Sandbox / Produção + API Key + Token Webhook):** habilita checkout recorrente e ativação automática via `POST /api/webhooks/asaas`.
- Use **Testar Conexões** para validar Neo4j e Gemini API em tempo real.

### 9.3 Gestão de Usuários e Planos
Na tabela **Usuários Cadastrados**, você pode:
- Alterar manualmente o plano de qualquer usuário (`Free`, `PRO`, `Premium`) — útil para cortesias, parceiros ou suporte.
- Ativar ou suspender contas comuns em 1 clique (a conta do administrador exclusivo é protegida contra desativação acidental).

### 9.4 Atualização Incremental do Vade Mecum e Súmulas
- **Ingestão Online em Lote (Planalto):** selecione as normas desejadas, defina o ID da nova edição (ex.: `v2027.2`) e acompanhe o progresso em tempo real. Dispositivos inalterados têm hash SHA-256 preservado e **zero re-embedding**.
- **Importação Manual de Normas e Súmulas:** permite subir arquivos `.html`, `.txt` ou `.json` salvos oficialmente quando algum tribunal bloquear requisições automatizadas.
""",
    ),
)


def get_manual_chapters(*, is_admin: bool = False) -> list[dict[str, Any]]:
    """Retorna os capítulos do manual filtrados segundo o perfil do usuário."""
    return [c.to_dict() for c in MANUAL_CHAPTERS if (is_admin or not c.admin_only)]


def build_manual_context_text(*, is_admin: bool = False) -> str:
    """Constrói o documento consolidado do manual para grounding da Gemini API."""
    parts: list[str] = [
        "# MANUAL OFICIAL DE USO — VADE MECUM PRO (vade-mecum.pro)",
        "Copyright © 2026 Diocélio Dornela Goulart (dioceliogoulart.com.br).",
        "",
    ]
    for c in MANUAL_CHAPTERS:
        if c.admin_only and not is_admin:
            continue
        parts.append(f"## Capítulo {c.numero} [{c.id}]: {c.titulo}")
        parts.append(f"Resumo: {c.resumo}")
        parts.append(c.conteudo_markdown.strip())
        parts.append("")
    return "\n".join(parts)


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    clean = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\s]", " ", clean)


def search_manual_chapters(
    query: str, *, is_admin: bool = False, top_k: int = 3
) -> list[ManualChapter]:
    """Localiza os capítulos do manual mais relevantes por pontuação léxica (também usado no fallback)."""
    tokens = [t for t in _norm(query).split() if len(t) >= 2]
    candidates = [c for c in MANUAL_CHAPTERS if (is_admin or not c.admin_only)]
    if not tokens:
        return candidates[:top_k]

    scored: list[tuple[float, ManualChapter]] = []
    for ch in candidates:
        title_norm = _norm(ch.titulo)
        kw_norm = " ".join(_norm(k) for k in ch.palavras_chave)
        body_norm = _norm(ch.resumo + " " + ch.conteudo_markdown)
        score = 0.0
        for tok in tokens:
            if tok in kw_norm:
                score += 4.0
            if tok in title_norm:
                score += 3.0
            if tok in body_norm:
                score += 1.0
        if score > 0:
            scored.append((score, ch))

    scored.sort(key=lambda item: (-item[0], item[1].numero))
    if not scored:
        return candidates[: min(2, top_k)]
    return [ch for _, ch in scored[:top_k]]
