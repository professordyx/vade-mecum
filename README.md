# Vade Mecum Legal GraphRAG (Neo4j + Gemini API)

Agente de pesquisa jurídica baseado em **Grafo de Conhecimento Temporal**, combinando **busca léxica (BM25/Lucene)**, **busca semântica (`gemini-embedding-001`)**, **navegação visual em grafo de remissões e súmulas**, **painel administrativo seguro** e **atualização incremental de novas versões do Vade Mecum** a partir de fontes oficiais abertas.

## Bases Oficiais Já Incluídas neste Repositório (`data/`)
Este repositório já inclui o snapshot completo das **17 legislações federais oficiais baixadas do Planalto** (`data/planalto/`, **29.132 dispositivos** e **4.593 remissões cruzadas**) + **35 Súmulas oficiais curadas STF/STJ** (`data/sumulas/`):

- **Núcleo Vade Mecum:** `CF88` (3.434), `LINDB` (83), `CC` (3.858), `CPC` (4.008), `CP` (1.344), `CPP` (2.124), `CLT` (2.632), `CDC` (474), `ECA` (1.256).
- **Direito Tributário:** `CTN` (787), `LEF` (167), `LC87` (347), `LC116` (93), `LC123` (1.193).
- **Reforma Tributária sobre o Consumo:** `EC132` (482), `LC214` (4.690), `LC227` (2.160).
- **Súmulas STF / STJ:** 18 Súmulas Vinculantes do STF + 17 Súmulas do STJ mapeadas com arestas `INTERPRETA`.

---

## Como Subir a Stack Completa (Web Server + Neo4j)

### Opção 1 — Docker Compose (Neo4j + Web Server juntos)
```bash
cp .env.example .env
# (Opcional) Preencha GEMINI_API_KEY no .env ou configure depois pelo Painel Admin web
docker compose up -d --build
```
- **Interface Web & Painel Admin:** `http://localhost:8000`
- **Neo4j Browser:** `http://localhost:7474` (usuário `neo4j`, senha `vademecum123`)

Para carregar instantaneamente no Neo4j todas as 17 bases já baixadas em `data/planalto/`:
```bash
docker compose exec web uv run python scripts/load_cached_bases.py --edicao v2027.1-fev --skip-embeddings
# Ou sem --skip-embeddings para gerar também os embeddings Gemini
```

### Opção 2 — Desenvolvimento Local com `uv`
```bash
docker compose up -d neo4j
cp .env.example .env
uv sync --extra dev
uv run vademecum serve --port 8000
```
Acesse `http://127.0.0.1:8000`, abra o **Painel Admin** para informar sua `GEMINI_API_KEY` (salva localmente no `.env` com permissão `0600` e mascarada na interface), clique em **Inicializar Schema Neo4j** e execute a ingestão incremental (com barra de progresso ao vivo e retry/degradação automática para cotas do Free Tier) ou faça upload de arquivos `.html`/`.txt`/`.json`.

---

## Recursos da Interface Web (`http://127.0.0.1:8000`)
- **Agente GraphRAG (Chat):** respostas fundamentadas via `google-genai` (`gemini-3.5-flash-lite` e família Gemini 3.x), function calling em 6 ferramentas de grafo e auditoria automática de URNs/revogações.
- **Busca Híbrida:** lookup exato de URN + BM25 (Lucene) + busca vetorial HNSW (`768d`) + fusão RRF + expansão de remissões e súmulas.
- **Explorador Visual de Grafo (SVG):** visualização interativa das conexões `PAI_DE`, `REMITE_A`, `CITA` e `INTERPRETA`.
- **Comparador de Versões (Diff):** comparação temporal lado a lado e diff unificado entre edições do Vade Mecum.
- **Painel Administrativo:** gestão segura de chaves API, ingestão em segundo plano com progresso em tempo real, base curada expandida e upload de leis/súmulas salvas no navegador.

---

## Comandos Úteis via CLI
```bash
uv run vademecum catalog
uv run vademecum init-db
uv run vademecum ingest --edicao v2027.1-fev --codigos CF88,CTN,EC132,LC214,LC227
uv run vademecum import-sumulas --tribunal ALL
uv run vademecum search "art. 156-A IBS CBS não cumulatividade"
uv run vademecum ask "Quais são as competências do CGIBS na LC 227/2026?"
uv run vademecum serve --port 8000
uv run pytest -v
```
