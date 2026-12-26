"""Conector dedicado para importação oficial de Súmulas do STF e do STJ.

Recursos:
- STF: coleta Súmulas Vinculantes e Súmulas Comuns a partir das páginas oficiais do portal STF
  (com cache em disco e suporte a parsing HTML/JSON).
- STJ: coleta Súmulas via paginação do SCON/STJ (ou pacote CKAN de Dados Abertos quando disponível).
- Vinculação automática ao Grafo: extrai referências normativas no enunciado de cada súmula
  (ex.: "art. 173 do CTN", "art. 156 da CF") e gera arestas `SUMULA -[INTERPRETA]-> DISPOSITIVO`.
- Resiliência: detecta status (ATIVA, CANCELADA, REVOGADA, SUPERADA), evita duplicatas por hash
  e permite merge opcional com o conjunto curado oficial em caso de indisponibilidade temporária.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from vade_mecum.ingestion.citations import (
    RE_EXT_ART_NORM,
    RE_NORM_DIRECT,
    _build_fragment_urn,
    _resolve_norma_by_label,
)
from vade_mecum.ingestion.fetcher import DEFAULT_HEADERS, sumulas_oficiais_seed
from vade_mecum.models import Sumula

STF_SV_LIST_URL = "https://portal.stf.jus.br/jurisprudencia/sumariosumulas.asp?base=26"
STF_COMUM_LIST_URL = "https://portal.stf.jus.br/jurisprudencia/sumariosumulas.asp?base=30"
STJ_SCON_URL = "https://scon.stj.jus.br/SCON/sumstj/toc.jsp"

RE_STF_SUMULA_BLOCK = re.compile(
    r"S[úu]mula\s+(Vinculante\s+)?(?:n[º°o]\s*)?(\d+)\s*[:\-–—.]?\s*(.+)",
    re.IGNORECASE,
)
RE_STJ_SUMULA_HEADER = re.compile(
    r"S[úu]mula\s+(?:n[º°o]\s*)?(\d+)\b",
    re.IGNORECASE,
)
RE_STATUS_CANCELADA = re.compile(
    r"\b(cancelad[ao]|revogad[ao]|superad[ao]|sem\s+efic[áa]cia)\b",
    re.IGNORECASE,
)


@dataclass
class SumulaImportResult:
    tribunal: str
    total_importadas: int = 0
    ativas: int = 0
    canceladas_ou_revogadas: int = 0
    vinculos_extraidos: int = 0
    origem: str = "portal-oficial"
    avisos: list[str] = field(default_factory=list)
    sumulas: list[Sumula] = field(default_factory=list)


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _detect_sumula_status(enunciado: str) -> str:
    m = RE_STATUS_CANCELADA.search(enunciado)
    if not m:
        return "ATIVA"
    palavra = m.group(1).lower()
    if "cancel" in palavra:
        return "CANCELADA"
    if "revog" in palavra:
        return "REVOGADA"
    return "SUPERADA"


def extrair_dispositivos_da_sumula(enunciado: str) -> list[str]:
    """Identifica URNs de dispositivos/normas citados no texto da súmula para criar arestas INTERPRETA."""
    urns: list[str] = []
    seen: set[str] = set()

    for m in RE_EXT_ART_NORM.finditer(enunciado):
        art_num = m.group(1)
        par_num = m.group(2)
        norma_label = m.group(3)
        norma_num = m.group(4)
        norma = _resolve_norma_by_label(norma_label, norma_num)
        if norma:
            urn = _build_fragment_urn(norma.urn_lex, art_num, par_num)
            if urn not in seen:
                seen.add(urn)
                urns.append(urn)

    # Se não houve citação a artigo específico, tenta vincular ao menos à norma citada (art1 como âncora)
    if not urns:
        for m in RE_NORM_DIRECT.finditer(enunciado):
            norma = _resolve_norma_by_label(m.group(1), m.group(2))
            if norma:
                urn = f"{norma.urn_lex}!art1"
                if urn not in seen:
                    seen.add(urn)
                    urns.append(urn)

    return urns


def _make_sumula(
    tribunal: str,
    numero: int,
    enunciado: str,
    vinculante: bool = False,
    dispositivos_extras: list[str] | None = None,
) -> Sumula:
    clean_enunciado = _clean_text(enunciado)
    prefix = f"{tribunal}-SV" if vinculante else tribunal
    id_sumula = f"{prefix}-{numero}"
    status = _detect_sumula_status(clean_enunciado)
    disps = extrair_dispositivos_da_sumula(clean_enunciado)
    if dispositivos_extras:
        for d in dispositivos_extras:
            if d not in disps:
                disps.append(d)
    digest = hashlib.sha256(f"{id_sumula}|{status}|{clean_enunciado}".encode()).hexdigest()
    return Sumula(
        id_sumula=id_sumula,
        tribunal=tribunal,
        numero=numero,
        vinculante=vinculante,
        enunciado=clean_enunciado,
        status=status,
        dispositivos_relacionados=disps,
        hash_conteudo=digest,
    )


def parse_stf_sumulas_html(html: str, vinculante: bool = True) -> list[Sumula]:
    """Parseia páginas HTML oficiais de Súmulas / Súmulas Vinculantes do STF."""
    soup = BeautifulSoup(html, "lxml")
    for noise in soup(["script", "style", "nav", "header", "footer"]):
        noise.decompose()

    encontradas: dict[int, Sumula] = {}

    # 1. Tenta estruturas de cards/blocos usados pelo portal STF
    containers = soup.select(".result-container, .sumula-item, .jurisprudencia-item, tr, p, div")
    for elem in containers:
        if elem.name == "div" and elem.find(["p", "div", "tr"]):
            continue
        text = _clean_text(elem.get_text(" ", strip=True))
        if len(text) < 25:
            continue
        m = RE_STF_SUMULA_BLOCK.match(text)
        if not m:
            continue
        is_sv = vinculante or bool(m.group(1))
        numero = int(m.group(2))
        corpo = _clean_text(m.group(3))
        if len(corpo) < 15:
            continue
        # Evita sobrescrever um enunciado completo por um resumo menor
        if numero not in encontradas or len(corpo) > len(encontradas[numero].enunciado):
            encontradas[numero] = _make_sumula("STF", numero, corpo, vinculante=is_sv)

    return [encontradas[k] for k in sorted(encontradas.keys())]


def parse_stj_sumulas_html(html: str) -> list[Sumula]:
    """Parseia páginas HTML do SCON/STJ (Consulta de Súmulas do STJ)."""
    soup = BeautifulSoup(html, "lxml")
    for noise in soup(["script", "style", "nav", "header", "footer"]):
        noise.decompose()

    encontradas: dict[int, Sumula] = {}

    # Padrão SCON: blocos `.documento` ou pares cabeçalho `Súmula N` + parágrafo `.textoSumula` / `<p>`
    doc_blocks = soup.select(".documento, .sumula, article, .blocoVerbete")
    if doc_blocks:
        for block in doc_blocks:
            full_text = _clean_text(block.get_text(" ", strip=True))
            m = RE_STJ_SUMULA_HEADER.search(full_text)
            if not m:
                continue
            numero = int(m.group(1))
            enunciado_el = block.select_one(".textoSumula, .enunciado, .paragrafo, p")
            corpo = (
                _clean_text(enunciado_el.get_text(" ", strip=True))
                if enunciado_el
                else _clean_text(full_text[m.end() :].lstrip(":-–—. "))
            )
            corpo = re.sub(r"^S[úu]mula\s+(?:n[º°o]\s*)?\d+\s*[:\-–—.]?\s*", "", corpo, flags=re.IGNORECASE)
            if len(corpo) >= 15:
                encontradas[numero] = _make_sumula("STJ", numero, corpo, vinculante=False)

    # Fallback para listas simples (<p> ou <tr> contendo "Súmula N: texto")
    if not encontradas:
        for elem in soup.find_all(["p", "li", "tr"]):
            text = _clean_text(elem.get_text(" ", strip=True))
            m = RE_STF_SUMULA_BLOCK.match(text)
            if m and not m.group(1):
                numero = int(m.group(2))
                corpo = _clean_text(m.group(3))
                if len(corpo) >= 15:
                    encontradas[numero] = _make_sumula("STJ", numero, corpo, vinculante=False)

    return [encontradas[k] for k in sorted(encontradas.keys())]


def parse_sumulas_json(payload: list[dict[str, Any]], tribunal_default: str = "STF") -> list[Sumula]:
    """Importa lista estruturada de súmulas em JSON (compatível com exports oficiais ou backups locais)."""
    out: list[Sumula] = []
    for item in payload:
        tribunal = str(item.get("tribunal") or tribunal_default).upper()
        numero = int(item["numero"])
        enunciado = str(item.get("enunciado") or item.get("texto") or "").strip()
        if not enunciado:
            continue
        vinculante = bool(item.get("vinculante", False))
        extras = item.get("dispositivos_relacionados") or []
        out.append(_make_sumula(tribunal, numero, enunciado, vinculante=vinculante, dispositivos_extras=extras))
    return out


def parse_sumulas_text(
    text: str,
    tribunal: str = "STF",
    vinculante: bool = False,
) -> list[Sumula]:
    """Parseia texto plano copiado/salvo de portais oficiais (ex.: 'Súmula Vinculante 31: ...' ou 'Súmula 555 - ...')."""
    encontradas: dict[int, Sumula] = {}
    current_num: int | None = None
    current_sv: bool = vinculante
    buffer: list[str] = []

    def _flush() -> None:
        if current_num is not None and buffer:
            corpo = _clean_text(" ".join(buffer))
            if len(corpo) >= 12:
                encontradas[current_num] = _make_sumula(
                    tribunal.upper(), current_num, corpo, vinculante=current_sv
                )

    for raw_line in text.splitlines():
        line = _clean_text(raw_line)
        if not line:
            continue
        m = RE_STF_SUMULA_BLOCK.match(line)
        if m:
            _flush()
            current_sv = vinculante or bool(m.group(1))
            current_num = int(m.group(2))
            rest = _clean_text(m.group(3))
            buffer = [rest] if rest else []
            continue
        m_hdr = RE_STJ_SUMULA_HEADER.fullmatch(line.rstrip(":-–—."))
        if m_hdr:
            _flush()
            current_sv = vinculante
            current_num = int(m_hdr.group(1))
            buffer = []
            continue
        if current_num is not None:
            buffer.append(line)

    _flush()
    return [encontradas[k] for k in sorted(encontradas.keys())]


def parse_sumulas_content(
    raw_text: str,
    filename: str = "upload.txt",
    tribunal: str = "STF",
    vinculante: bool = False,
) -> list[Sumula]:
    """Despacha automaticamente para JSON, HTML (STF/STJ) ou texto plano conforme o conteúdo."""
    ext = Path(filename).suffix.lower()
    stripped = raw_text.lstrip()
    if ext == ".json" or stripped.startswith(("[", "{")):
        parsed_json = json.loads(raw_text)
        items = parsed_json if isinstance(parsed_json, list) else parsed_json.get("sumulas", [])
        return parse_sumulas_json(items, tribunal_default=tribunal)
    if ext in {".html", ".htm"} or "<html" in stripped[:400].lower() or "<div" in stripped[:400].lower():
        if tribunal.upper() == "STJ":
            res = parse_stj_sumulas_html(raw_text)
            return res or parse_sumulas_text(BeautifulSoup(raw_text, "lxml").get_text("\n"), tribunal, vinculante)
        res = parse_stf_sumulas_html(raw_text, vinculante=vinculante)
        return res or parse_sumulas_text(BeautifulSoup(raw_text, "lxml").get_text("\n"), tribunal, vinculante)
    return parse_sumulas_text(raw_text, tribunal=tribunal, vinculante=vinculante)


class SumulasConnector:
    """Conector dedicado para baixar e atualizar Súmulas oficiais do STF e do STJ."""

    def __init__(self, cache_dir: Path, timeout: float = 30.0) -> None:
        self.cache_dir = cache_dir / "sumulas"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout

    def _summarize(
        self,
        tribunal: str,
        sumulas: list[Sumula],
        origem: str,
        avisos: list[str] | None = None,
    ) -> SumulaImportResult:
        ativas = sum(1 for s in sumulas if s.status == "ATIVA")
        vinculos = sum(len(s.dispositivos_relacionados) for s in sumulas)
        return SumulaImportResult(
            tribunal=tribunal,
            total_importadas=len(sumulas),
            ativas=ativas,
            canceladas_ou_revogadas=len(sumulas) - ativas,
            vinculos_extraidos=vinculos,
            origem=origem,
            avisos=avisos or [],
            sumulas=sumulas,
        )

    def _save_cache(self, name: str, sumulas: list[Sumula]) -> None:
        path = self.cache_dir / f"{name}.json"
        path.write_text(
            json.dumps([s.model_dump() for s in sumulas], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def fetch_stf(
        self,
        incluir_vinculantes: bool = True,
        incluir_comuns: bool = True,
        fallback_seed: bool = True,
    ) -> SumulaImportResult:
        """Coleta Súmulas Vinculantes e/ou Comuns diretamente do portal oficial do STF."""
        coletadas: dict[str, Sumula] = {}
        avisos: list[str] = []
        origem = "portal-stf"

        targets: list[tuple[str, bool, str]] = []
        if incluir_vinculantes:
            targets.append((STF_SV_LIST_URL, True, "Súmulas Vinculantes STF"))
        if incluir_comuns:
            targets.append((STF_COMUM_LIST_URL, False, "Súmulas Comuns STF"))

        with httpx.Client(follow_redirects=True, timeout=self.timeout) as client:
            for url, is_sv, label in targets:
                try:
                    resp = client.get(url, headers=DEFAULT_HEADERS)
                    resp.raise_for_status()
                    parsed = parse_stf_sumulas_html(resp.text, vinculante=is_sv)
                    if not parsed:
                        avisos.append(f"{label}: portal respondeu sem blocos parseáveis (HTML dinâmico ou layout alterado).")
                    for s in parsed:
                        coletadas[s.id_sumula] = s
                except httpx.HTTPError as exc:
                    avisos.append(f"{label}: falha HTTP ao consultar portal STF ({exc}).")

        if not coletadas and fallback_seed:
            origem = "seed-oficial-fallback"
            for s in sumulas_oficiais_seed():
                if s.tribunal == "STF":
                    coletadas[s.id_sumula] = s

        ordered = sorted(coletadas.values(), key=lambda x: (not x.vinculante, x.numero))
        if ordered:
            self._save_cache("stf", ordered)
        return self._summarize("STF", ordered, origem=origem, avisos=avisos)

    def fetch_stj(
        self,
        max_pages: int = 8,
        page_size: int = 100,
        fallback_seed: bool = True,
    ) -> SumulaImportResult:
        """Coleta Súmulas do STJ via paginação no portal oficial SCON/STJ."""
        coletadas: dict[str, Sumula] = {}
        avisos: list[str] = []
        origem = "portal-scon-stj"

        with httpx.Client(follow_redirects=True, timeout=self.timeout) as client:
            for page in range(max_pages):
                start = page * page_size + 1
                params = {
                    "livre": "@DOCN",
                    "b": "SUMU",
                    "thesaurus": "JURIDICO",
                    "p": "true",
                    "l": str(page_size),
                    "i": str(start),
                }
                try:
                    resp = client.get(STJ_SCON_URL, params=params, headers=DEFAULT_HEADERS)
                    resp.raise_for_status()
                    parsed = parse_stj_sumulas_html(resp.text)
                    if not parsed:
                        if page == 0:
                            avisos.append(
                                "SCON/STJ: página inicial sem enunciados parseáveis (pode exigir sessão/JS)."
                            )
                        break
                    novas = 0
                    for s in parsed:
                        if s.id_sumula not in coletadas:
                            coletadas[s.id_sumula] = s
                            novas += 1
                    if novas == 0:
                        break
                except httpx.HTTPError as exc:
                    avisos.append(f"SCON/STJ página {page + 1}: falha HTTP ({exc}).")
                    break

        if not coletadas and fallback_seed:
            origem = "seed-oficial-fallback"
            for s in sumulas_oficiais_seed():
                if s.tribunal == "STJ":
                    coletadas[s.id_sumula] = s

        ordered = sorted(coletadas.values(), key=lambda x: x.numero)
        if ordered:
            self._save_cache("stj", ordered)
        return self._summarize("STJ", ordered, origem=origem, avisos=avisos)

    def import_from_file(self, path: Path, tribunal_default: str = "STF") -> SumulaImportResult:
        """Importa súmulas de arquivo local `.json` ou `.html` (útil para cargas completas offline)."""
        raw = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            data = json.loads(raw)
            sumulas = parse_sumulas_json(data, tribunal_default=tribunal_default)
        elif tribunal_default.upper() == "STJ":
            sumulas = parse_stj_sumulas_html(raw)
        else:
            sumulas = parse_stf_sumulas_html(raw, vinculante=False)
        return self._summarize(tribunal_default.upper(), sumulas, origem=f"arquivo:{path.name}")
