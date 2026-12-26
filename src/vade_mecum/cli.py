"""CLI principal do Vade Mecum Legal GraphRAG (`vademecum`)."""

from __future__ import annotations

from datetime import date

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from vade_mecum.agent.orchestrator import LegalGraphRAGAgent
from vade_mecum.agent.tools import LegalAgentToolkit
from vade_mecum.catalog import buscar_norma_por_codigo, listar_normas
from vade_mecum.config import get_settings
from vade_mecum.graph.store import GraphStore, Neo4jGraphStore
from vade_mecum.graph.updater import VadeMecumUpdater
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.fetcher import PlanaltoFetcher, sumulas_oficiais_seed
from vade_mecum.ingestion.parser import parse_norma_html
from vade_mecum.ingestion.sumulas import SumulasConnector
from vade_mecum.models import EdicaoVadeMecum, NormaParseada
from vade_mecum.search.embeddings import BaseEmbedder, GeminiEmbedder
from vade_mecum.search.hybrid import HybridLegalRetriever

app = typer.Typer(
    name="vademecum",
    help="Agente de Pesquisa Jurídica por Grafo de Conhecimento (Neo4j + Gemini API).",
    no_args_is_help=True,
)
console = Console()


def _build_neo4j_store() -> GraphStore:
    settings = get_settings()
    return Neo4jGraphStore(
        uri=settings.neo4j_uri,
        user=settings.neo4j_user,
        password=settings.neo4j_password,
        database=settings.neo4j_database,
    )


def _build_embedder(skip_embeddings: bool = False) -> BaseEmbedder | None:
    if skip_embeddings:
        return None
    settings = get_settings()
    if not settings.gemini_api_key:
        console.print(
            "[yellow]Aviso: GEMINI_API_KEY não configurada — executando sem embeddings vetoriais.[/yellow]"
        )
        return None
    return GeminiEmbedder(
        api_key=settings.gemini_api_key,
        model=settings.gemini_embedding_model,
        output_dimensionality=settings.gemini_embedding_dim,
    )


@app.command()
def catalog(
    categoria: str | None = typer.Option(
        None, help="Filtrar categoria: nucleo | tributario | reforma_tributaria"
    )
) -> None:
    """Lista todas as normas oficiais abertas configuradas no catálogo."""
    cats = [c.strip() for c in categoria.split(",")] if categoria else None
    normas = listar_normas(cats)
    table = Table(title="Catálogo Oficial — Vade Mecum GraphRAG")
    table.add_column("Código", style="cyan", no_wrap=True)
    table.add_column("Categoria", style="magenta")
    table.add_column("Norma")
    table.add_column("URN LexML", style="dim")

    for n in normas:
        table.add_row(n.codigo, n.categoria, n.nome, n.urn_lex)
    console.print(table)


@app.command("init-db")
def init_db() -> None:
    """Inicializa constraints, índice Full-Text (BM25) e índice Vetorial HNSW no Neo4j."""
    settings = get_settings()
    store = _build_neo4j_store()
    try:
        store.init_schema(embedding_dim=settings.gemini_embedding_dim)
        console.print(
            f"[green]Schema Neo4j inicializado com sucesso (vector dim={settings.gemini_embedding_dim}).[/green]"
        )
    finally:
        store.close()


@app.command()
def ingest(
    edicao: str = typer.Option("v2026.2", help="Identificador da edição/snapshot (ex: v2026.2)"),
    descricao: str = typer.Option(
        "Carga inicial oficial (Núcleo + Tributário + Reforma Tributária)",
        help="Descrição da edição",
    ),
    categorias: str = typer.Option(
        "nucleo,tributario,reforma_tributaria",
        help="Categorias separadas por vírgula",
    ),
    codigos: str | None = typer.Option(
        None, help="Lista opcional de códigos específicos (ex: CF88,CTN,LC214,LC227)"
    ),
    anterior: str | None = typer.Option(
        None, help="Edição anterior para cálculo de diff incremental"
    ),
    force_refresh: bool = typer.Option(False, help="Ignorar cache HTTP local do Planalto"),
    skip_embeddings: bool = typer.Option(
        False, help="Ingerir sem gerar embeddings (apenas grafo + busca léxica)"
    ),
) -> None:
    """Baixa normas oficiais do Planalto, parseia (LC 95/98) e atualiza o grafo Neo4j de forma incremental."""
    settings = get_settings()
    if codigos:
        specs = []
        for c in codigos.split(","):
            spec = buscar_norma_por_codigo(c)
            if not spec:
                raise typer.BadParameter(f"Código de norma desconhecido: {c}")
            specs.append(spec)
    else:
        specs = listar_normas([c.strip() for c in categorias.split(",") if c.strip()])

    fetcher = PlanaltoFetcher(cache_dir=settings.data_dir, timeout=settings.http_timeout_seconds)
    normas_parseadas: list[NormaParseada] = []

    for spec in specs:
        console.print(f"[cyan]Baixando {spec.codigo}[/cyan] ({spec.url_planalto})...")
        fetched = fetcher.fetch(spec, force_refresh=force_refresh)
        parsed = parse_norma_html(
            spec,
            fetched.html,
            etag=fetched.etag,
            last_modified=fetched.last_modified,
        )
        parsed.remissoes = extrair_remissoes(parsed.dispositivos, spec)
        normas_parseadas.append(parsed)
        cache_tag = "cache 304" if fetched.from_cache else f"HTTP {fetched.status_code}"
        console.print(
            f"  → [green]{len(parsed.dispositivos)} dispositivos[/green], "
            f"{len(parsed.remissoes)} remissões ({cache_tag})"
        )

    store = _build_neo4j_store()
    embedder = _build_embedder(skip_embeddings=skip_embeddings)
    try:
        store.init_schema(embedding_dim=settings.gemini_embedding_dim)
        updater = VadeMecumUpdater(store=store, embedder=embedder)
        ed = EdicaoVadeMecum(
            id_edicao=edicao,
            descricao=descricao,
            data_corte=date.today(),
        )
        report = updater.apply_edition(
            edicao=ed,
            normas=normas_parseadas,
            previous_edition_id=anterior,
            sumulas=sumulas_oficiais_seed(),
        )
    finally:
        store.close()

    table = Table(title=f"Relatório de Atualização — {report.edicao_nova}")
    table.add_column("Métrica", style="bold")
    table.add_column("Valor", justify="right")
    table.add_row("Edição anterior", report.edicao_anterior or "(carga inicial)")
    table.add_row("Total processados", str(report.total_processados))
    table.add_row("Inalterados (zero re-embedding)", str(report.inalterados))
    table.add_row("Adicionados", str(report.adicionados))
    table.add_row("Alterados", str(report.alterados))
    table.add_row("Revogados", str(report.revogados))
    table.add_row("Re-embeddings executados", str(report.reembeddings_necessarios))
    console.print(table)


@app.command()
def editions() -> None:
    """Lista todas as versões/snapshots do Vade Mecum gravados no Neo4j."""
    store = _build_neo4j_store()
    try:
        rows = store.list_edicoes()
    finally:
        store.close()

    table = Table(title="Edições Disponíveis no Grafo")
    table.add_column("ID Edição", style="cyan")
    table.add_column("Data de Corte")
    table.add_column("Dispositivos", justify="right")
    table.add_column("Descrição")
    for r in rows:
        table.add_row(
            str(r["id_edicao"]),
            str(r["data_corte"]),
            str(r["total_dispositivos"]),
            str(r.get("descricao", "")),
        )
    console.print(table)


@app.command()
def search(
    query: str = typer.Argument(..., help="Consulta jurídica (exata ou conceitual)"),
    edicao: str = typer.Option("live", help="Edição do Vade Mecum"),
    norma: str | None = typer.Option(None, help="Filtrar norma (ex: CF88, CTN, LC214)"),
    top_k: int = typer.Option(5, help="Número de resultados"),
    incluir_revogados: bool = typer.Option(False, help="Incluir dispositivos revogados"),
) -> None:
    """Executa busca híbrida (BM25 + Gemini Embeddings + Expansão em Grafo)."""
    store = _build_neo4j_store()
    embedder = _build_embedder()
    try:
        retriever = HybridLegalRetriever(store=store, embedder=embedder)
        analysis, hits = retriever.search(
            query=query,
            edicao_id=edicao,
            top_k=top_k,
            norma_codigo=norma,
            include_revoked=incluir_revogados,
        )
    finally:
        store.close()

    console.print(
        f"[bold]Intenção:[/bold] {analysis.intent} | "
        f"Pesos (Léxico={analysis.lexical_weight:.2f}, Semântico={analysis.semantic_weight:.2f})"
    )
    for idx, h in enumerate(hits, start=1):
        rem_txt = (
            "\n".join(f"  • {r['rotulo']} ({r['destino_urn']})" for r in h.remissoes[:3])
            or "  (nenhuma)"
        )
        sum_txt = (
            "\n".join(f"  • {s['id_sumula']}: {s['enunciado'][:120]}..." for s in h.sumulas[:2])
            or "  (nenhuma)"
        )
        body = (
            f"[bold]{h.norma_codigo} — {h.rotulo}[/bold]  [{h.status.value}]  (score={h.score_final:.4f})\n"
            f"[dim]{h.urn_fragmento}[/dim]\n\n"
            f"{h.texto_integral}\n\n"
            f"[cyan]Remissões no Grafo:[/cyan]\n{rem_txt}\n"
            f"[magenta]Súmulas Vinculadas:[/magenta]\n{sum_txt}"
        )
        console.print(Panel(body, title=f"#{idx} | Edição {h.edicao}"))


@app.command()
def diff(
    urn: str = typer.Argument(..., help="URN completa do dispositivo (ex: urn:lex:...!art156-a)"),
    de: str = typer.Option(..., help="Edição anterior"),
    para: str = typer.Option(..., help="Edição nova"),
) -> None:
    """Compara lado a lado duas versões de um dispositivo entre edições do Vade Mecum."""
    store = _build_neo4j_store()
    try:
        retriever = HybridLegalRetriever(store=store)
        toolkit = LegalAgentToolkit(store=store, retriever=retriever)
        result = toolkit.comparar_versoes_dispositivo(urn, de, para)
    finally:
        store.close()

    console.print(Panel(result.get("diff_unificado") or "(Sem diferenças textuais)", title=f"Diff {de} -> {para}"))


@app.command()
def ask(
    pergunta: str = typer.Argument(..., help="Pergunta jurídica para o agente Gemini GraphRAG"),
    edicao: str = typer.Option("live", help="Edição do Vade Mecum"),
) -> None:
    """Faz uma pergunta ao Agente Jurídico (Gemini API + Ferramentas de Grafo e Busca Híbrida)."""
    settings = get_settings()
    if not settings.gemini_api_key:
        console.print("[red]Erro: defina GEMINI_API_KEY no arquivo .env para usar o agente.[/red]")
        raise typer.Exit(code=1)

    store = _build_neo4j_store()
    embedder = _build_embedder()
    try:
        retriever = HybridLegalRetriever(store=store, embedder=embedder)
        toolkit = LegalAgentToolkit(store=store, retriever=retriever, default_edition=edicao)
        agent = LegalGraphRAGAgent(
            toolkit=toolkit,
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
        resp = agent.ask(pergunta, edicao=edicao)
    finally:
        store.close()

    console.print(Markdown(resp.answer))
    console.print(
        f"\n[dim]Edições consultadas: {', '.join(resp.edicoes_consultadas) or edicao} | "
        f"Ferramentas acionadas: {len(resp.tool_calls_used)} | "
        f"URNs citadas: {len(resp.urns_citadas)}[/dim]"
    )


@app.command("import-sumulas")
def import_sumulas(
    tribunal: str = typer.Option("ALL", help="STF | STJ | ALL"),
    incluir_vinculantes: bool = typer.Option(True, help="Importar Súmulas Vinculantes do STF"),
    incluir_comuns: bool = typer.Option(True, help="Importar Súmulas Comuns do STF"),
    max_pages_stj: int = typer.Option(5, help="Máximo de páginas no SCON/STJ (100 por página)"),
    fallback_seed: bool = typer.Option(
        True, help="Usar seed oficial caso algum portal esteja indisponível"
    ),
) -> None:
    """Importa Súmulas oficiais diretamente dos portais do STF e STJ e cria vínculos INTERPRETA no Neo4j."""
    settings = get_settings()
    connector = SumulasConnector(cache_dir=settings.data_dir, timeout=settings.http_timeout_seconds)
    alvo = tribunal.upper().strip()
    resultados = []
    todas = []

    if alvo in {"STF", "ALL"}:
        console.print("[cyan]Consultando portal oficial do STF...[/cyan]")
        r_stf = connector.fetch_stf(
            incluir_vinculantes=incluir_vinculantes,
            incluir_comuns=incluir_comuns,
            fallback_seed=fallback_seed,
        )
        resultados.append(r_stf)
        todas.extend(r_stf.sumulas)

    if alvo in {"STJ", "ALL"}:
        console.print("[cyan]Consultando portal oficial SCON/STJ...[/cyan]")
        r_stj = connector.fetch_stj(max_pages=max_pages_stj, fallback_seed=fallback_seed)
        resultados.append(r_stj)
        todas.extend(r_stj.sumulas)

    if todas:
        store = _build_neo4j_store()
        try:
            store.upsert_sumulas(todas)
        finally:
            store.close()

    table = Table(title="Importação de Súmulas Oficiais (STF / STJ)")
    table.add_column("Tribunal", style="cyan")
    table.add_column("Origem")
    table.add_column("Importadas", justify="right")
    table.add_column("Ativas", justify="right")
    table.add_column("Vínculos INTERPRETA", justify="right")
    for r in resultados:
        table.add_row(
            r.tribunal,
            r.origem,
            str(r.total_importadas),
            str(r.ativas),
            str(r.vinculos_extraidos),
        )
    console.print(table)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Host de escuta do servidor web"),
    port: int = typer.Option(8000, help="Porta HTTP da interface web e Painel Admin"),
    root_path: str = typer.Option(
        "", help="Subcaminho opcional atrás de proxy reverso (ex.: /vade-mecum)"
    ),
    reload: bool = typer.Option(False, help="Recarregar automaticamente em modo dev"),
) -> None:
    """Inicia a Interface Web Interativa, Visualizador de Grafo e Painel Administrativo."""
    import uvicorn

    settings = get_settings()
    resolved_root = root_path or settings.root_path
    console.print(
        f"[green]Iniciando Vade Mecum Legal GraphRAG Web UI em http://{host}:{port}{resolved_root}[/green]"
    )
    uvicorn.run(
        "vade_mecum.web.app:app",
        host=host,
        port=port,
        root_path=resolved_root,
        proxy_headers=True,
        forwarded_allow_ips="*",
        reload=reload,
    )


if __name__ == "__main__":
    app()
