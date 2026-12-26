"""Gerenciador de jobs de ingestão incremental em segundo plano com progresso em tempo real.

Processa e persiste cada norma como um checkpoint independente no grafo, garantindo:
- Visibilidade ao vivo de percentual, fase atual (download, parser, embeddings, persistência),
  status por norma e contagem de lotes/cooldowns 429 da Gemini API.
- Resiliência: se uma norma falhar ou o job for cancelado, as normas anteriores já ficam salvas
  e são reaproveitadas com zero re-embedding em execuções futuras.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from vade_mecum.catalog import buscar_norma_por_codigo
from vade_mecum.graph.store import GraphStore
from vade_mecum.graph.updater import VadeMecumUpdater
from vade_mecum.ingestion.citations import extrair_remissoes
from vade_mecum.ingestion.fetcher import PlanaltoFetcher
from vade_mecum.ingestion.parser import parse_norma_html
from vade_mecum.models import EdicaoVadeMecum, NormaSpec
from vade_mecum.search.embeddings import BaseEmbedder, DailyQuotaExceededError


def _now_hhmmss() -> str:
    return datetime.now(UTC).astimezone().strftime("%H:%M:%S")


@dataclass
class NormaJobState:
    codigo: str
    nome: str
    status: str = "pendente"  # pendente | baixando | embeddings | gravando | concluida | erro
    dispositivos: int = 0
    remissoes: int = 0
    reembeddings: int = 0
    detalhe: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "nome": self.nome,
            "status": self.status,
            "dispositivos": self.dispositivos,
            "remissoes": self.remissoes,
            "reembeddings": self.reembeddings,
            "detalhe": self.detalhe,
        }


@dataclass
class IngestJob:
    job_id: str
    edicao: str
    anterior: str | None
    descricao: str
    codigos: list[str]
    status: str = "running"  # running | completed | failed | cancelled
    stage: str = "inicializando"
    percent: float = 0.0
    message: str = "Preparando ingestão..."
    criado_em: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    finalizado_em: str | None = None
    cancel_requested: bool = False
    error: str | None = None
    normas: dict[str, NormaJobState] = field(default_factory=dict)
    totals: dict[str, int] = field(
        default_factory=lambda: {
            "total_processados": 0,
            "inalterados": 0,
            "adicionados": 0,
            "alterados": 0,
            "revogados": 0,
            "reembeddings_necessarios": 0,
            "normas_ok": 0,
            "normas_erro": 0,
        }
    )
    erros_parciais: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)

    def log(self, msg: str) -> None:
        self.message = msg
        self.logs.append(f"[{_now_hhmmss()}] {msg}")
        if len(self.logs) > 100:
            self.logs = self.logs[-100:]

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "edicao": self.edicao,
            "anterior": self.anterior,
            "descricao": self.descricao,
            "status": self.status,
            "stage": self.stage,
            "percent": round(min(max(self.percent, 0.0), 100.0), 1),
            "message": self.message,
            "criado_em": self.criado_em,
            "finalizado_em": self.finalizado_em,
            "cancel_requested": self.cancel_requested,
            "error": self.error,
            "normas": [self.normas[c].to_dict() for c in self.codigos if c in self.normas],
            "totals": dict(self.totals),
            "erros_parciais": list(self.erros_parciais),
            "logs": list(self.logs),
        }


class IngestJobManager:
    """Mantém e executa jobs de ingestão incremental com acompanhamento em tempo real."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, IngestJob] = {}
        self._order: list[str] = []

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def list_jobs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._order[-limit:]))
            return [self._jobs[jid].to_dict() for jid in ids]

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job.status == "running":
                job.cancel_requested = True
                job.log("Cancelamento solicitado pelo usuário — encerrando após etapa segura...")
            return job.to_dict()

    def start_batch_job(
        self,
        *,
        edicao: str,
        anterior: str | None,
        descricao: str,
        codigos: list[str],
        force_refresh: bool,
        skip_embeddings: bool,
        fetcher: PlanaltoFetcher,
        store: GraphStore,
        embedder: BaseEmbedder | None,
        embedding_dim: int,
        fetch_fn: Callable[[NormaSpec, bool], Any] | None = None,
    ) -> dict[str, Any]:
        specs: list[NormaSpec] = []
        for code in codigos:
            spec = buscar_norma_por_codigo(code)
            if not spec:
                raise ValueError(f"Norma desconhecida: {code}")
            specs.append(spec)

        job_id = uuid.uuid4().hex[:12]
        job = IngestJob(
            job_id=job_id,
            edicao=edicao,
            anterior=anterior,
            descricao=descricao,
            codigos=[s.codigo for s in specs],
            normas={s.codigo: NormaJobState(codigo=s.codigo, nome=s.nome) for s in specs},
        )
        job.log(f"Job {job_id} iniciado para {len(specs)} norma(s) na edição '{edicao}'.")

        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)

        thread = threading.Thread(
            target=self._run_worker,
            kwargs={
                "job": job,
                "specs": specs,
                "force_refresh": force_refresh,
                "skip_embeddings": skip_embeddings,
                "fetcher": fetcher,
                "store": store,
                "embedder": embedder,
                "embedding_dim": embedding_dim,
                "fetch_fn": fetch_fn,
            },
            daemon=True,
        )
        thread.start()
        return job.to_dict()

    def _run_worker(
        self,
        *,
        job: IngestJob,
        specs: list[NormaSpec],
        force_refresh: bool,
        skip_embeddings: bool,
        fetcher: PlanaltoFetcher,
        store: GraphStore,
        embedder: BaseEmbedder | None,
        embedding_dim: int,
        fetch_fn: Callable[[NormaSpec, bool], Any] | None,
    ) -> None:
        total_normas = max(len(specs), 1)
        slice_size = 100.0 / total_normas

        try:
            with self._lock:
                job.stage = "schema"
                job.log("Validando schema e índices do banco de grafos...")
            store.init_schema(embedding_dim=embedding_dim)

            # Resolve edição anterior uma única vez antes de gravar a primeira norma
            prev_ed = job.anterior
            if prev_ed is None:
                latest = store.get_latest_edicao_id()
                if latest and latest != job.edicao:
                    prev_ed = latest
                    with self._lock:
                        job.anterior = prev_ed

            updater = VadeMecumUpdater(
                store=store, embedder=None if skip_embeddings else embedder
            )
            quota_exhausted_notified = False
            ed_model = EdicaoVadeMecum(
                id_edicao=job.edicao,
                descricao=job.descricao,
                data_corte=date.today(),
            )

            for idx, spec in enumerate(specs):
                base_pct = idx * slice_size
                if job.cancel_requested:
                    raise InterruptedError("Ingestão cancelada pelo usuário.")

                nstate = job.normas[spec.codigo]
                with self._lock:
                    job.stage = "download"
                    job.percent = base_pct + slice_size * 0.05
                    nstate.status = "baixando"
                    nstate.detalhe = "Baixando HTML oficial..."
                    job.log(f"[{idx + 1}/{total_normas}] Baixando {spec.codigo} ({spec.nome})...")

                try:
                    fetched = (
                        fetch_fn(spec, force_refresh)
                        if fetch_fn
                        else fetcher.fetch(spec, force_refresh=force_refresh)
                    )
                    parsed = parse_norma_html(
                        spec,
                        fetched.html,
                        etag=getattr(fetched, "etag", None),
                        last_modified=getattr(fetched, "last_modified", None),
                    )
                    parsed.remissoes = extrair_remissoes(parsed.dispositivos, spec)
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"{spec.codigo}: {exc}"
                    with self._lock:
                        nstate.status = "erro"
                        nstate.detalhe = str(exc)[:180]
                        job.erros_parciais.append(err_msg)
                        job.totals["normas_erro"] += 1
                        job.percent = (idx + 1) * slice_size
                        job.log(f"Aviso: falha ao baixar/parsear {err_msg}")
                    continue

                with self._lock:
                    nstate.dispositivos = len(parsed.dispositivos)
                    nstate.remissoes = len(parsed.remissoes)
                    job.percent = base_pct + slice_size * 0.15
                    job.log(
                        f"[{idx + 1}/{total_normas}] {spec.codigo}: "
                        f"{len(parsed.dispositivos)} dispositivos, {len(parsed.remissoes)} remissões."
                    )

                def _on_progress(
                    stage: str,
                    done: int,
                    total: int,
                    msg: str,
                    _base: float = base_pct,
                    _ns: NormaJobState = nstate,
                    _code: str = spec.codigo,
                ) -> None:
                    frac = (done / total) if total > 0 else 1.0
                    if stage == "embeddings":
                        pct = _base + slice_size * (0.15 + 0.65 * frac)
                        ns_status = "embeddings"
                    elif stage == "persist":
                        pct = _base + slice_size * (0.80 + 0.15 * frac)
                        ns_status = "gravando"
                    else:
                        pct = _base + slice_size * 0.96
                        ns_status = "gravando"
                    with self._lock:
                        job.stage = stage
                        job.percent = pct
                        _ns.status = ns_status
                        _ns.detalhe = msg
                        job.log(f"{_code}: {msg}")

                try:
                    rep = updater.apply_edition(
                        edicao=ed_model,
                        normas=[parsed],
                        previous_edition_id=prev_ed,
                        on_progress=_on_progress,
                        should_cancel=lambda: job.cancel_requested,
                    )
                except DailyQuotaExceededError as qerr:
                    # Cota diária gratuita de embeddings esgotada -> desliga embeddings para esta e
                    # próximas normas do job, mas persiste 100% do Grafo + Remissões + BM25!
                    updater.embedder = None
                    if not quota_exhausted_notified:
                        quota_exhausted_notified = True
                        with self._lock:
                            job.erros_parciais.append(str(qerr))
                            job.log(f"⚠️ {qerr}")
                    rep = updater.apply_edition(
                        edicao=ed_model,
                        normas=[parsed],
                        previous_edition_id=prev_ed,
                        on_progress=_on_progress,
                        should_cancel=lambda: job.cancel_requested,
                    )
                except InterruptedError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"{spec.codigo}: {exc}"
                    with self._lock:
                        nstate.status = "erro"
                        nstate.detalhe = str(exc)[:180]
                        job.erros_parciais.append(err_msg)
                        job.totals["normas_erro"] += 1
                        job.percent = (idx + 1) * slice_size
                        job.log(f"Erro ao persistir {err_msg}")
                    continue

                with self._lock:
                    nstate.status = "concluida"
                    nstate.reembeddings = rep.reembeddings_necessarios
                    nstate.detalhe = (
                        f"OK ({rep.inalterados} inalter., {rep.adicionados} novos, "
                        f"{rep.alterados} alter.)"
                    )
                    job.totals["total_processados"] += rep.total_processados
                    job.totals["inalterados"] += rep.inalterados
                    job.totals["adicionados"] += rep.adicionados
                    job.totals["alterados"] += rep.alterados
                    job.totals["revogados"] += rep.revogados
                    job.totals["reembeddings_necessarios"] += rep.reembeddings_necessarios
                    job.totals["normas_ok"] += 1
                    job.percent = (idx + 1) * slice_size
                    job.log(
                        f"[{idx + 1}/{total_normas}] {spec.codigo} gravada no grafo "
                        f"(re-embeddings: {rep.reembeddings_necessarios})."
                    )

            with self._lock:
                job.percent = 100.0
                job.stage = "concluido"
                job.status = "completed" if job.totals["normas_ok"] > 0 else "failed"
                if job.status == "failed":
                    job.error = "; ".join(job.erros_parciais) or "Nenhuma norma pôde ser ingerida."
                job.finalizado_em = datetime.now(UTC).isoformat()
                job.log(
                    f"Ingestão finalizada: {job.totals['normas_ok']}/{total_normas} norma(s) concluída(s), "
                    f"{job.totals['total_processados']} dispositivos processados."
                )

        except InterruptedError:
            with self._lock:
                job.status = "cancelled"
                job.stage = "cancelado"
                job.finalizado_em = datetime.now(UTC).isoformat()
                job.log(
                    f"Ingestão cancelada. {job.totals['normas_ok']} norma(s) já concluída(s) "
                    "permanecem salvas no grafo."
                )
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                job.status = "failed"
                job.stage = "erro"
                job.error = str(exc)
                job.finalizado_em = datetime.now(UTC).isoformat()
                job.log(f"Erro fatal no job de ingestão: {exc}")
