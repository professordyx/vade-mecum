"""Conectores HTTP para fontes oficiais abertas brasileiras.

Suporta:
- Portal da Legislação do Planalto (com cache condicional ETag / Last-Modified e detecção de charset cp1252/utf-8)
- API SRU do LexML Brasil (metadados e resolução de URNs)
- Súmulas Vinculantes e Tributárias (STF / STJ)
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx

from vade_mecum.models import NormaSpec, Sumula

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; VadeMecumGraphRAG/0.1; "
        "+https://www.lexml.gov.br; legal-research-bot)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9",
}


@dataclass
class FetchResult:
    html: str
    url: str
    status_code: int
    from_cache: bool
    etag: str | None = None
    last_modified: str | None = None


def _decode_planalto_bytes(raw: bytes, content_type: str = "") -> str:
    """Decodifica HTML do Planalto respeitando meta charset (cp1252 ou utf-8)."""
    ct_lower = content_type.lower()
    if "utf-8" in ct_lower or "utf8" in ct_lower:
        return raw.decode("utf-8", errors="replace")
    if "iso-8859-1" in ct_lower or "windows-1252" in ct_lower or "latin" in ct_lower:
        return raw.decode("cp1252", errors="replace")

    head_sample = raw[:4096].decode("ascii", errors="ignore").lower()
    m = re.search(r"charset\s*=\s*['\"]?([a-z0-9_\-]+)", head_sample)
    if m:
        charset = m.group(1)
        if "utf" in charset:
            return raw.decode("utf-8", errors="replace")
        if "1252" in charset or "8859" in charset:
            return raw.decode("cp1252", errors="replace")

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


class PlanaltoFetcher:
    """Baixa e faz cache condicional de páginas oficiais do Planalto."""

    def __init__(self, cache_dir: Path, timeout: float = 30.0) -> None:
        self.cache_dir = cache_dir / "planalto"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout

    def _cache_paths(self, codigo: str) -> tuple[Path, Path]:
        safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", codigo.lower())
        return self.cache_dir / f"{safe}.html", self.cache_dir / f"{safe}.meta.json"

    def fetch(self, norma: NormaSpec, force_refresh: bool = False) -> FetchResult:
        html_path, meta_path = self._cache_paths(norma.codigo)
        headers = dict(DEFAULT_HEADERS)
        cached_meta: dict[str, str] = {}

        if meta_path.exists() and html_path.exists() and not force_refresh:
            cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if cached_meta.get("etag"):
                headers["If-None-Match"] = cached_meta["etag"]
            if cached_meta.get("last_modified"):
                headers["If-Modified-Since"] = cached_meta["last_modified"]

        with httpx.Client(follow_redirects=True, timeout=self.timeout) as client:
            resp = client.get(norma.url_planalto, headers=headers)

        if resp.status_code == 304 and html_path.exists():
            return FetchResult(
                html=html_path.read_text(encoding="utf-8"),
                url=norma.url_planalto,
                status_code=304,
                from_cache=True,
                etag=cached_meta.get("etag"),
                last_modified=cached_meta.get("last_modified"),
            )

        resp.raise_for_status()
        html = _decode_planalto_bytes(resp.content, resp.headers.get("content-type", ""))
        etag = resp.headers.get("etag")
        last_modified = resp.headers.get("last-modified")

        html_path.write_text(html, encoding="utf-8")
        meta_path.write_text(
            json.dumps(
                {
                    "codigo": norma.codigo,
                    "url": norma.url_planalto,
                    "etag": etag,
                    "last_modified": last_modified,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return FetchResult(
            html=html,
            url=norma.url_planalto,
            status_code=resp.status_code,
            from_cache=False,
            etag=etag,
            last_modified=last_modified,
        )


class LexMLClient:
    """Cliente leve para a API SRU pública do LexML Brasil."""

    BASE_URL = "https://www.lexml.gov.br/busca/SRU"

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    def consultar_urn(self, urn: str, max_records: int = 5) -> list[dict[str, str]]:
        """Consulta metadados de uma norma no LexML via protocolo SRU."""
        params = {
            "operation": "searchRetrieve",
            "version": "1.1",
            "query": f'urn="{urn}"',
            "maximumRecords": str(max_records),
        }
        with httpx.Client(follow_redirects=True, timeout=self.timeout) as client:
            resp = client.get(self.BASE_URL, params=params, headers=DEFAULT_HEADERS)
            resp.raise_for_status()

        return self.parse_sru_xml(resp.text)

    @staticmethod
    def parse_sru_xml(xml_text: str) -> list[dict[str, str]]:
        """Extrai registros estruturados de uma resposta SRU/XML do LexML."""
        root = ET.fromstring(xml_text)
        records: list[dict[str, str]] = []
        for rec in root.iter():
            if rec.tag.endswith("dc") or rec.tag.endswith("lexml"):
                entry: dict[str, str] = {}
                for child in rec:
                    local_name = child.tag.split("}")[-1]
                    if child.text and child.text.strip():
                        entry[local_name] = child.text.strip()
                if entry:
                    records.append(entry)
        return records


def sumulas_oficiais_seed() -> list[Sumula]:
    """Base oficial curada expandida de Súmulas Vinculantes (STF) e Súmulas do STJ
    (Tributário, Constitucional, Processo Civil, Civil, Consumidor e Penal — domínio público)
    com mapeamento explícito de URNs de dispositivos interpretados.
    """
    raw_items = [
        # === STF — SÚMULAS VINCULANTES ===
        {
            "id_sumula": "STF-SV-8",
            "tribunal": "STF",
            "numero": 8,
            "vinculante": True,
            "enunciado": (
                "São inconstitucionais o parágrafo único do artigo 5º do Decreto-Lei 1.569/1977 "
                "e os artigos 45 e 46 da Lei 8.212/1991, que tratam de prescrição e decadência "
                "de crédito tributário."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art146",
                "urn:lex:br:federal:lei:1966-10-25;5172!art173",
                "urn:lex:br:federal:lei:1966-10-25;5172!art174",
            ],
        },
        {
            "id_sumula": "STF-SV-10",
            "tribunal": "STF",
            "numero": 10,
            "vinculante": True,
            "enunciado": (
                "Viola a cláusula de reserva de plenário (CF, artigo 97) a decisão de órgão "
                "fracionário de tribunal que, embora não declare expressamente a "
                "inconstitucionalidade de lei ou ato normativo do Poder Público, afasta sua "
                "incidência, no todo ou em parte."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art97",
            ],
        },
        {
            "id_sumula": "STF-SV-11",
            "tribunal": "STF",
            "numero": 11,
            "vinculante": True,
            "enunciado": (
                "Só é lícito o uso de algemas em casos de resistência e de fundado receio de "
                "fuga ou de perigo à integridade física própria ou alheia, por parte do preso "
                "ou de terceiros, justificada a excepcionalidade por escrito."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art5",
                "urn:lex:br:federal:decreto.lei:1941-10-03;3689!art284",
            ],
        },
        {
            "id_sumula": "STF-SV-13",
            "tribunal": "STF",
            "numero": 13,
            "vinculante": True,
            "enunciado": (
                "A nomeação de cônjuge, companheiro ou parente em linha reta, colateral ou por "
                "afinidade, até o terceiro grau, inclusive, da autoridade nomeante ou de servidor "
                "da mesma pessoa jurídica investido em cargo de direção, chefia ou assessoramento, "
                "viola a Constituição Federal (vedação ao nepotismo)."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art37",
            ],
        },
        {
            "id_sumula": "STF-SV-14",
            "tribunal": "STF",
            "numero": 14,
            "vinculante": True,
            "enunciado": (
                "É direito do defensor, no interesse do representado, ter acesso amplo aos "
                "elementos de prova que, já documentados em procedimento investigatório realizado "
                "por órgão com competência de polícia judiciária, digam respeito ao exercício "
                "do direito de defesa."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art5",
                "urn:lex:br:federal:decreto.lei:1941-10-03;3689!art20",
            ],
        },
        {
            "id_sumula": "STF-SV-19",
            "tribunal": "STF",
            "numero": 19,
            "vinculante": True,
            "enunciado": (
                "A taxa cobrada exclusivamente em razão dos serviços públicos de coleta, remoção "
                "e tratamento ou destinação de lixo ou resíduos provenientes de imóveis não viola "
                "o artigo 145, II, da Constituição Federal."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art145",
                "urn:lex:br:federal:lei:1966-10-25;5172!art77",
            ],
        },
        {
            "id_sumula": "STF-SV-21",
            "tribunal": "STF",
            "numero": 21,
            "vinculante": True,
            "enunciado": (
                "É inconstitucional a exigência de depósito ou arrolamento prévios de dinheiro ou "
                "bens para admissibilidade de recurso administrativo."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art5",
                "urn:lex:br:federal:lei:1966-10-25;5172!art151",
            ],
        },
        {
            "id_sumula": "STF-SV-24",
            "tribunal": "STF",
            "numero": 24,
            "vinculante": True,
            "enunciado": (
                "Não se tipifica crime material contra a ordem tributária, previsto no art. 1º, "
                "incisos I a IV, da Lei 8.137/1990, antes do lançamento definitivo do tributo."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art142",
            ],
        },
        {
            "id_sumula": "STF-SV-25",
            "tribunal": "STF",
            "numero": 25,
            "vinculante": True,
            "enunciado": (
                "É ilícita a prisão civil de depositário infiel, qualquer que seja a modalidade "
                "do depósito."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art5",
                "urn:lex:br:federal:lei:2002-01-10;10406!art652",
            ],
        },
        {
            "id_sumula": "STF-SV-28",
            "tribunal": "STF",
            "numero": 28,
            "vinculante": True,
            "enunciado": (
                "É inconstitucional a exigência de depósito prévio como requisito de "
                "admissibilidade de ação judicial na qual se pretenda discutir a exigibilidade "
                "de crédito tributário."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art5",
                "urn:lex:br:federal:lei:1966-10-25;5172!art151",
            ],
        },
        {
            "id_sumula": "STF-SV-29",
            "tribunal": "STF",
            "numero": 29,
            "vinculante": True,
            "enunciado": (
                "É constitucional a adoção, no cálculo do valor de taxa, de um ou mais elementos "
                "da base de cálculo própria de determinado imposto, desde que não haja integral "
                "identidade entre uma base e outra."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art145",
                "urn:lex:br:federal:lei:1966-10-25;5172!art77",
            ],
        },
        {
            "id_sumula": "STF-SV-31",
            "tribunal": "STF",
            "numero": 31,
            "vinculante": True,
            "enunciado": (
                "É inconstitucional a incidência do Imposto sobre Serviços de Qualquer Natureza - "
                "ISS sobre operações de locação de bens móveis."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art156",
                "urn:lex:br:federal:lei.complementar:2003-07-31;116!art1",
            ],
        },
        {
            "id_sumula": "STF-SV-32",
            "tribunal": "STF",
            "numero": 32,
            "vinculante": True,
            "enunciado": (
                "O ICMS não incide sobre alienação de salvados de sinistro pelas seguradoras."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art155",
                "urn:lex:br:federal:lei.complementar:1996-09-13;87!art2",
            ],
        },
        {
            "id_sumula": "STF-SV-48",
            "tribunal": "STF",
            "numero": 48,
            "vinculante": True,
            "enunciado": (
                "Na entrada de mercadoria importada do exterior, é legítima a cobrança do ICMS "
                "por ocasião do desembaraço aduaneiro."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art155",
                "urn:lex:br:federal:lei.complementar:1996-09-13;87!art12",
            ],
        },
        {
            "id_sumula": "STF-SV-50",
            "tribunal": "STF",
            "numero": 50,
            "vinculante": True,
            "enunciado": (
                "Norma legal que altera o prazo de recolhimento de obrigação tributária não se "
                "sujeita ao princípio da anterioridade."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art150",
            ],
        },
        {
            "id_sumula": "STF-SV-52",
            "tribunal": "STF",
            "numero": 52,
            "vinculante": True,
            "enunciado": (
                "Ainda quando alugado a terceiros, permanece imune ao IPTU o imóvel pertencente a "
                "qualquer das entidades referidas pelo art. 150, VI, 'c', da Constituição Federal, "
                "desde que o valor dos aluguéis seja aplicado nas atividades para as quais tais "
                "entidades foram constituídas."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art150",
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art156",
            ],
        },
        {
            "id_sumula": "STF-SV-57",
            "tribunal": "STF",
            "numero": 57,
            "vinculante": True,
            "enunciado": (
                "A imunidade tributária constante do art. 150, VI, d, da CF/88 aplica-se à "
                "importação e comercialização, no mercado interno, do livro eletrônico (e-book) "
                "e dos suportes exclusivamente utilizados para fixá-los, como leitores de livros "
                "eletrônicos (e-readers), ainda que possuam funcionalidades acessórias."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art150",
            ],
        },
        {
            "id_sumula": "STF-SV-58",
            "tribunal": "STF",
            "numero": 58,
            "vinculante": True,
            "enunciado": (
                "Inexiste direito a crédito presumido de IPI relativamente à entrada de insumos "
                "isentos, sujeitos à alíquota zero ou não tributáveis, o que não contraria o "
                "princípio da não cumulatividade."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art153",
            ],
        },
        # === STJ — SÚMULAS TRIBUTÁRIAS, PROCESSUAIS, CIVIS E CONSUMIDOR ===
        {
            "id_sumula": "STJ-166",
            "tribunal": "STJ",
            "numero": 166,
            "vinculante": False,
            "enunciado": (
                "Não constitui fato gerador do ICMS o simples deslocamento de mercadoria de um "
                "para outro estabelecimento do mesmo contribuinte."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei.complementar:1996-09-13;87!art12",
                "urn:lex:br:federal:constituicao:1988-10-05;1988!art155",
            ],
        },
        {
            "id_sumula": "STJ-297",
            "tribunal": "STJ",
            "numero": 297,
            "vinculante": False,
            "enunciado": (
                "O Código de Defesa do Consumidor é aplicável às instituições financeiras."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1990-09-11;8078!art3",
            ],
        },
        {
            "id_sumula": "STJ-314",
            "tribunal": "STJ",
            "numero": 314,
            "vinculante": False,
            "enunciado": (
                "Em execução fiscal, não localizados bens penhoráveis, suspende-se o processo por "
                "um ano, findo o qual se inicia o prazo da prescrição quinquenal intercorrente."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1980-09-22;6830!art40",
                "urn:lex:br:federal:lei:1966-10-25;5172!art174",
            ],
        },
        {
            "id_sumula": "STJ-353",
            "tribunal": "STJ",
            "numero": 353,
            "vinculante": False,
            "enunciado": (
                "As disposições do Código Tributário Nacional não se aplicam às contribuições "
                "para o FGTS."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art3",
            ],
        },
        {
            "id_sumula": "STJ-360",
            "tribunal": "STJ",
            "numero": 360,
            "vinculante": False,
            "enunciado": (
                "O benefício da denúncia espontânea não se aplica aos tributos sujeitos a "
                "lançamento por homologação regularmente declarados, mas pagos a destempo."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art138",
                "urn:lex:br:federal:lei:1966-10-25;5172!art150",
            ],
        },
        {
            "id_sumula": "STJ-385",
            "tribunal": "STJ",
            "numero": 385,
            "vinculante": False,
            "enunciado": (
                "Da anotação irregular em cadastro de proteção ao crédito, não cabe indenização "
                "por dano moral, quando preexistente legítima inscrição, ressalvado o direito ao "
                "cancelamento."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1990-09-11;8078!art43",
                "urn:lex:br:federal:lei:2002-01-10;10406!art186",
            ],
        },
        {
            "id_sumula": "STJ-392",
            "tribunal": "STJ",
            "numero": 392,
            "vinculante": False,
            "enunciado": (
                "A Fazenda Pública pode substituir a certidão de dívida ativa (CDA) até a "
                "prolação da sentença de embargos, quando se tratar de correção de erro material "
                "ou formal, vedada a modificação do sujeito passivo da execução."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art203",
                "urn:lex:br:federal:lei:1980-09-22;6830!art2",
            ],
        },
        {
            "id_sumula": "STJ-393",
            "tribunal": "STJ",
            "numero": 393,
            "vinculante": False,
            "enunciado": (
                "A exceção de pré-executividade é admissível na execução fiscal relativamente às "
                "matérias conhecíveis de ofício que não demandem dilação probatória."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1980-09-22;6830!art16",
            ],
        },
        {
            "id_sumula": "STJ-409",
            "tribunal": "STJ",
            "numero": 409,
            "vinculante": False,
            "enunciado": (
                "Em execução fiscal, a prescrição ocorrida antes da propositura da ação pode ser "
                "decretada de ofício (art. 219, § 5º, do CPC)."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art174",
                "urn:lex:br:federal:lei:1980-09-22;6830!art40",
            ],
        },
        {
            "id_sumula": "STJ-430",
            "tribunal": "STJ",
            "numero": 430,
            "vinculante": False,
            "enunciado": (
                "O inadimplemento da obrigação tributária pela sociedade não gera, por si só, a "
                "responsabilidade solidária do sócio-gerente."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art135",
            ],
        },
        {
            "id_sumula": "STJ-435",
            "tribunal": "STJ",
            "numero": 435,
            "vinculante": False,
            "enunciado": (
                "Presume-se dissolvida irregularmente a empresa que deixar de funcionar no seu "
                "domicílio fiscal, sem comunicação aos órgãos competentes, legitimando o "
                "redirecionamento da execução fiscal para o sócio-gerente."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art135",
                "urn:lex:br:federal:lei:1980-09-22;6830!art4",
            ],
        },
        {
            "id_sumula": "STJ-436",
            "tribunal": "STJ",
            "numero": 436,
            "vinculante": False,
            "enunciado": (
                "A entrega de declaração pelo contribuinte reconhecendo débito fiscal constitui "
                "o crédito tributário, dispensada qualquer outra providência por parte do fisco."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art142",
                "urn:lex:br:federal:lei:1966-10-25;5172!art150",
            ],
        },
        {
            "id_sumula": "STJ-479",
            "tribunal": "STJ",
            "numero": 479,
            "vinculante": False,
            "enunciado": (
                "As instituições financeiras respondem objetivamente pelos danos gerados por "
                "fortuito interno relativo a fraudes e delitos praticados por terceiros no âmbito "
                "de operações bancárias."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1990-09-11;8078!art14",
                "urn:lex:br:federal:lei:2002-01-10;10406!art927",
            ],
        },
        {
            "id_sumula": "STJ-555",
            "tribunal": "STJ",
            "numero": 555,
            "vinculante": False,
            "enunciado": (
                "Quando não houver declaração do débito, o prazo decadencial quinquenal para o "
                "Fisco constituir o crédito tributário conta-se exclusivamente na forma do art. "
                "173, I, do CTN, nos casos em que a legislação atribui ao sujeito passivo o "
                "dever de antecipar o pagamento sem prévio exame da autoridade administrativa."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art150",
                "urn:lex:br:federal:lei:1966-10-25;5172!art173",
            ],
        },
        {
            "id_sumula": "STJ-622",
            "tribunal": "STJ",
            "numero": 622,
            "vinculante": False,
            "enunciado": (
                "A notificação do auto de infração faz cessar a contagem da decadência para a "
                "constituição do crédito tributário; exaurida a instância administrativa com o "
                "decurso do prazo para a impugnação ou com a notificação de seu julgamento "
                "definitivo e esgotado o prazo concedido pela Administração para o pagamento "
                "voluntário, inicia-se o prazo prescricional para a cobrança judicial."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art173",
                "urn:lex:br:federal:lei:1966-10-25;5172!art174",
            ],
        },
        {
            "id_sumula": "STJ-625",
            "tribunal": "STJ",
            "numero": 625,
            "vinculante": False,
            "enunciado": (
                "O pedido administrativo de compensação ou de restituição não interrompe o prazo "
                "prescricional para a ação de repetição de indébito tributário de que trata o "
                "art. 168 do CTN nem o da execução de título judicial contra a Fazenda Pública."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art168",
                "urn:lex:br:federal:lei:1966-10-25;5172!art170",
            ],
        },
        {
            "id_sumula": "STJ-653",
            "tribunal": "STJ",
            "numero": 653,
            "vinculante": False,
            "enunciado": (
                "O pedido de parcelamento fiscal, ainda que indeferido, interrompe o prazo "
                "prescricional, pois caracteriza confissão extrajudicial do débito."
            ),
            "dispositivos_relacionados": [
                "urn:lex:br:federal:lei:1966-10-25;5172!art174",
            ],
        },
    ]

    result: list[Sumula] = []
    for item in raw_items:
        h = hashlib.sha256(
            f"{item['id_sumula']}|{item['enunciado']}".encode()
        ).hexdigest()
        result.append(Sumula(**item, hash_conteudo=h))
    return result
