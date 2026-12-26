"""Provedores de embeddings para busca semântica jurídica.

- `GeminiEmbedder`: usa o SDK oficial `google-genai` com `gemini-embedding-001` (MRL 768d + normalização L2).
- `LocalHashEmbedder`: fallback determinístico para testes automatizados e execução offline sem chave de API.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable

from google import genai
from google.genai import types

ProgressCallback = Callable[[int, int, str], None]
RE_RETRY_DELAY = re.compile(r"retry\s+in\s+(?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", re.IGNORECASE)
RE_RETRY_SECONDS = re.compile(r"'retryDelay'\s*:\s*'(\d+)s'", re.IGNORECASE)


class DailyQuotaExceededError(RuntimeError):
    """Indica esgotamento da cota diária de embeddings da Gemini API (não recuperável por retry curto)."""


def _is_daily_quota_error(err_msg: str) -> bool:
    if "PerDay" in err_msg or "per day" in err_msg.lower():
        return True
    m_sec = RE_RETRY_SECONDS.search(err_msg)
    if m_sec and int(m_sec.group(1)) > 180:
        return True
    m = RE_RETRY_DELAY.search(err_msg)
    return bool(m and (m.group(1) or (m.group(2) and int(m.group(2)) >= 3)))


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class BaseEmbedder(ABC):
    @property
    @abstractmethod
    def dimensions(self) -> int: ...

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    def embed_query(self, query: str) -> list[float]: ...


class GeminiEmbedder(BaseEmbedder):
    """Cliente oficial de embeddings da Gemini API (`gemini-embedding-001`) com retry automático para 429."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-embedding-001",
        output_dimensionality: int = 768,
        batch_size: int = 100,
        max_retries: int = 6,
    ) -> None:
        self._client = genai.Client(api_key=api_key) if api_key else genai.Client()
        self._model = model
        self._dim = output_dimensionality
        self._batch_size = min(max(batch_size, 1), 100)
        self._max_retries = max_retries

    @property
    def dimensions(self) -> int:
        return self._dim

    @staticmethod
    def _extract_retry_wait(err_msg: str, attempt: int) -> float:
        m = RE_RETRY_DELAY.search(err_msg)
        if m:
            hrs = int(m.group(1) or 0)
            mins = int(m.group(2) or 0)
            secs = float(m.group(3) or 0)
            total_s = hrs * 3600 + mins * 60 + secs
            return min(total_s + 1.5, 75.0)
        return min(5.0 * (2**attempt), 65.0)

    def _embed_batch_with_retry(
        self,
        batch: list[str],
        done_so_far: int,
        total: int,
        on_progress: ProgressCallback | None = None,
    ) -> list[list[float]]:
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._client.models.embed_content(
                    model=self._model,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_DOCUMENT",
                        output_dimensionality=self._dim,
                    ),
                )
                out: list[list[float]] = []
                for emb in resp.embeddings:
                    vec = list(emb.values)
                    out.append(_l2_normalize(vec) if self._dim < 3072 else vec)
                return out
            except Exception as exc:
                msg = str(exc)
                if _is_daily_quota_error(msg):
                    raise DailyQuotaExceededError(
                        "Cota diária gratuita de embeddings Gemini (1.000/dia) esgotada. "
                        "Os dispositivos serão gravados no Grafo + Busca Léxica (BM25) sem bloqueio."
                    ) from exc
                is_rate_or_transient = (
                    "429" in msg
                    or "RESOURCE_EXHAUSTED" in msg
                    or "503" in msg
                    or "UNAVAILABLE" in msg
                )
                if not is_rate_or_transient or attempt >= self._max_retries:
                    raise
                wait_s = self._extract_retry_wait(msg, attempt)
                if on_progress:
                    on_progress(
                        done_so_far,
                        total,
                        f"Limite por minuto Gemini (429/503) — aguardando {wait_s:.0f}s "
                        f"(tentativa {attempt + 1}/{self._max_retries})...",
                    )
                time.sleep(wait_s)
        raise RuntimeError("Falha ao gerar embeddings após múltiplas tentativas.")

    def embed_documents(
        self,
        texts: list[str],
        on_progress: ProgressCallback | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        total = len(texts)
        all_vectors: list[list[float]] = []
        total_batches = (total + self._batch_size - 1) // self._batch_size

        for batch_idx, i in enumerate(range(0, total, self._batch_size), start=1):
            batch = texts[i : i + self._batch_size]
            if on_progress:
                on_progress(
                    len(all_vectors),
                    total,
                    f"Gerando embeddings Gemini — lote {batch_idx}/{total_batches} "
                    f"({len(all_vectors)}/{total} dispositivos)...",
                )
            vectors = self._embed_batch_with_retry(
                batch, len(all_vectors), total, on_progress=on_progress
            )
            all_vectors.extend(vectors)
            if on_progress:
                on_progress(
                    len(all_vectors),
                    total,
                    f"Embeddings concluídos: {len(all_vectors)}/{total} dispositivos",
                )
            # Ritmo suave em cargas grandes para evitar estourar 100 req/min no Free Tier
            if batch_idx < total_batches:
                time.sleep(0.65)
        return all_vectors

    def embed_query(self, query: str) -> list[float]:
        resp = self._client.models.embed_content(
            model=self._model,
            contents=query,
            config=types.EmbedContentConfig(
                task_type="RETRIEVAL_QUERY",
                output_dimensionality=self._dim,
            ),
        )
        vec = list(resp.embeddings[0].values)
        return _l2_normalize(vec) if self._dim < 3072 else vec


class LocalHashEmbedder(BaseEmbedder):
    """Embedder leve baseado em feature hashing (n-gramas de palavras e caracteres).

    Útil para testes unitários/integração sem chamadas de rede ou custos de API.
    """

    def __init__(self, output_dimensionality: int = 256) -> None:
        self._dim = output_dimensionality

    @property
    def dimensions(self) -> int:
        return self._dim

    def _encode(self, text: str) -> list[float]:
        vec = [0.0] * self._dim
        tokens = re.findall(r"[a-zA-ZÀ-ÿ0-9]+", text.lower())
        features: list[str] = []
        for tok in tokens:
            features.append(f"w:{tok}")
            if len(tok) >= 4:
                for idx in range(len(tok) - 3):
                    features.append(f"c:{tok[idx:idx+4]}")
        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            val = int.from_bytes(digest[:4], "little")
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[val % self._dim] += sign
        return _l2_normalize(vec)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._encode(query)
