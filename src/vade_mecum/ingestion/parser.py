"""Parser estrutural de legislação brasileira conforme LC nº 95/1998 e padrão LexML/Akoma Ntoso.

Converte HTML oficial do Planalto (ou texto plano estruturado) em uma árvore canônica:
Norma -> Agrupadores (Livro/Parte/Título/Capítulo/Seção/Subseção)
      -> Artigo -> Parágrafo -> Inciso -> Alínea -> Item

Cada dispositivo recebe:
- URN canônica no padrão LexML (ex.: urn:lex:br:federal:constituicao:1988-10-05;1988!art156-a_par1_inc1)
- Hash SHA-256 determinístico para diff incremental
- Status de vigência (VIGENTE, REVOGADO, VETADO) e nota legislativa
- Texto contextualizado com hierarquia para embeddings semânticos de alta precisão
"""

from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup, Tag

from vade_mecum.models import (
    DispositivoParseado,
    NormaParseada,
    NormaSpec,
    StatusVigencia,
    TipoDispositivo,
)

# === Expressões Regulares de Técnica Legislativa (LC 95/1998) ===

HIERARCHY_LEVELS = {
    "PARTE": 0,
    "LIVRO": 1,
    "TÍTULO": 2,
    "TITULO": 2,
    "CAPÍTULO": 3,
    "CAPITULO": 3,
    "SEÇÃO": 4,
    "SECAO": 4,
    "SUBSEÇÃO": 5,
    "SUBSECAO": 5,
}

RE_AGRUPADOR = re.compile(
    r"^(PARTE|LIVRO|T[ÍI]TULO|CAP[ÍI]TULO|SUBSE[ÇC][ÃA]O|SE[ÇC][ÃA]O)\s+([A-Z0-9\-]+.*)?$",
    re.IGNORECASE,
)

# Ex.: "Art. 1º", "Art. 156-A.", "Art. 1.042.", "Art. 10 ", "Art. 1º-A."
RE_ARTIGO = re.compile(
    r"^Art\.?\s*(\d+(?:\.\d+)?)(?:\s*(?:[º°]|(?-i:o)\b))?(?:\s*[\-–—]\s*([A-Za-z]+))?(?:\s*[\.\-–—]\s*|\s+)(.*)$",
    re.IGNORECASE,
)

# Ex.: "§ 1º Texto", "§ 2º-A Texto", "§ 4º-A. Texto", "Parágrafo único. Texto"
RE_PARAGRAFO = re.compile(
    r"^(?:(Par[áa]grafo\s+[úu]nico)|§\s*(\d+)(?:\s*(?:[º°]|(?-i:o)\b))?(?:\s*[\-–—]\s*([A-Za-z]+))?)\s*[\.\-–—]?\s*(.*)$",
    re.IGNORECASE,
)

# Ex.: "Pena – reclusão, de 10 (dez) a 18 (dezoito) anos, e multa.", "Pena - detenção...", "Pena Detenção..."
RE_PENA = re.compile(
    r"^Penas?\s*(?:[\-–—:]\s*|\s+(?:reclus[ãa]o|deten[çc][ãa]o|pris[ãa]o|multa|a\s+mesma|as\s+mesmas|de\s+reclus[ãa]o|de\s+deten[çc][ãa]o|de\s+pris[ãa]o|de\s+multa)\b)",
    re.IGNORECASE,
)

# Ex.: "I - texto", "IV-A – texto", "XXIII — texto"
RE_INCISO = re.compile(
    r"^([IVXLCDM]+(?:\-[A-Za-z]+)?)\s*[\-–—]\s*(.*)$",
)

# Ex.: "a) texto", "b-1) texto"
RE_ALINEA = re.compile(
    r"^([a-z]{1,2}(?:\-\d+)?)\)\s*(.*)$",
)

# Ex.: "1. texto", "2 - texto" (somente dentro de alínea)
RE_ITEM = re.compile(
    r"^(\d+(?:\.\d+)?)\s*[\.\-–—]\s*(.*)$",
)

# Notas legislativas entre parênteses no final ou corpo do dispositivo
RE_NOTA_LEGISLATIVA = re.compile(
    r"\(((?:Reda[çc][ãa]o dada|Inclu[íi]d[oa]|Acrescid[oa]|Revogad[oa]|Alterad[oa]|"
    r"Vetad[oa]|Vide|Vig[êe]ncia|Produ[çc][ãa]o de efeito)[^)]{0,220})\)",
    re.IGNORECASE,
)

RE_REVOGADO = re.compile(r"\(\s*Revogad[oa]\b|\bREVOGAD[OA]\b", re.IGNORECASE)
RE_VETADO = re.compile(r"\(\s*VETAD[OA]\s*\)", re.IGNORECASE)


def roman_to_int(roman: str) -> str:
    """Converte algarismo romano (com eventual sufixo -A) em número arábico para URN LexML."""
    base, *suffix = roman.upper().split("-", 1)
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    prev = 0
    for ch in reversed(base):
        val = values.get(ch, 0)
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    if total == 0:
        return roman.lower()
    return f"{total}-{suffix[0].lower()}" if suffix else str(total)


def _clean_whitespace(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


def _is_strikethrough_tag(tag: Tag) -> bool:
    if not isinstance(tag, Tag) or tag.attrs is None:
        return False
    if tag.name in {"strike", "s", "del"}:
        return True
    style = str(tag.attrs.get("style") or "").lower()
    return "line-through" in style


def _extract_paragraphs_from_html(html: str) -> list[tuple[str, bool]]:
    """Extrai blocos de parágrafo de HTML do Planalto com flag de texto tachado (revogado)."""
    soup = BeautifulSoup(html, "lxml")

    for noise in soup(["script", "style", "head", "noscript"]):
        noise.decompose()

    # Normaliza <sup>o</sup> / <sup>º</sup> / <sup>ª</sup> do HTML do Planalto sem espaço extra
    for sup in list(soup.find_all("sup")):
        if sup.attrs is None:
            continue
        txt = sup.get_text(strip=True)
        if txt in {"o", "º", "°"}:
            sup.replace_with("º")
        elif txt in {"a", "ª"}:
            sup.replace_with("ª")

    blocks: list[tuple[str, bool]] = []
    candidates = soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "li"])

    if not candidates:
        # Fallback para texto puro
        for line in html.splitlines():
            cleaned = _clean_whitespace(line)
            if cleaned:
                blocks.append((cleaned, False))
        return blocks

    for elem in candidates:
        # Evita duplicar divs que contêm parágrafos filhos
        if elem.name == "div" and elem.find(["p", "div", "li"]):
            continue

        raw_text = _clean_whitespace(elem.get_text(" ", strip=True))
        if not raw_text:
            continue

        # Verifica se todo o bloco está tachado (revogado no compilado do Planalto)
        is_struck = _is_strikethrough_tag(elem)
        if not is_struck:
            struck_nodes = [
                child for child in elem.find_all(True) if _is_strikethrough_tag(child)
            ]
            if struck_nodes:
                struck_text = _clean_whitespace(
                    " ".join(n.get_text(" ", strip=True) for n in struck_nodes)
                )
                # Se a maior parte do texto está tachada, trata como revogado;
                # caso contrário remove apenas o trecho tachado antigo preservando a redação vigente.
                if len(struck_text) >= 0.75 * len(raw_text):
                    is_struck = True
                else:
                    clone = BeautifulSoup(str(elem), "lxml")
                    to_remove = [
                        node for node in clone.find_all(True) if _is_strikethrough_tag(node)
                    ]
                    for node in to_remove:
                        if node.attrs is not None:
                            node.decompose()
                    active_text = _clean_whitespace(clone.get_text(" ", strip=True))
                    if active_text:
                        raw_text = active_text

        blocks.append((raw_text, is_struck))

    return blocks


def _compute_hash(norma_urn: str, urn_frag: str, status: StatusVigencia, texto: str) -> str:
    payload = f"{norma_urn}|{urn_frag}|{status.value}|{_clean_whitespace(texto).lower()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _detect_status_and_note(text: str, is_struck: bool) -> tuple[StatusVigencia, str]:
    notas = RE_NOTA_LEGISLATIVA.findall(text)
    nota_str = " ; ".join(_clean_whitespace(n) for n in notas)

    if is_struck or RE_REVOGADO.search(text):
        return StatusVigencia.REVOGADO, nota_str
    if RE_VETADO.search(text):
        return StatusVigencia.VETADO, nota_str
    return StatusVigencia.VIGENTE, nota_str


def parse_norma_html(spec: NormaSpec, html: str, etag: str | None = None, last_modified: str | None = None) -> NormaParseada:
    """Parseia HTML oficial do Planalto (ou texto normativo) em dispositivos canônicos LC 95/1998."""
    blocks = _extract_paragraphs_from_html(html)
    return parse_norma_blocks(spec, blocks, etag=etag, last_modified=last_modified)


def parse_norma_text(spec: NormaSpec, text: str) -> NormaParseada:
    """Parseia texto plano estruturado (útil para testes e ingestão alternativa)."""
    blocks = [(_clean_whitespace(line), False) for line in text.splitlines() if _clean_whitespace(line)]
    return parse_norma_blocks(spec, blocks)


def parse_norma_blocks(
    spec: NormaSpec,
    blocks: list[tuple[str, bool]],
    etag: str | None = None,
    last_modified: str | None = None,
) -> NormaParseada:
    """Motor de máquina de estados LC 95/1998 para montagem da árvore de dispositivos."""
    dispositivos: list[DispositivoParseado] = []
    seen_urns: dict[str, int] = {}

    # Pilha de agrupadores macro (nível -> título)
    hierarchy_stack: dict[int, str] = {}
    pending_header_level: int | None = None

    # Estado hierárquico atual de dispositivos
    current_artigo: DispositivoParseado | None = None
    current_paragrafo: DispositivoParseado | None = None
    current_inciso: DispositivoParseado | None = None
    current_alinea: DispositivoParseado | None = None
    last_registered: DispositivoParseado | None = None
    pending_rubrica: str = ""

    ordem = 0

    def _unique_urn(base_urn: str) -> str:
        count = seen_urns.get(base_urn, 0)
        seen_urns[base_urn] = count + 1
        return base_urn if count == 0 else f"{base_urn}__dup{count}"

    def _current_hierarchy() -> list[str]:
        return [hierarchy_stack[k] for k in sorted(hierarchy_stack.keys())]

    def _register(
        tipo: TipoDispositivo,
        urn_suffix: str,
        rotulo: str,
        numero_norm: str,
        texto: str,
        pai: DispositivoParseado | None,
        is_struck: bool,
        rubrica: str = "",
    ) -> DispositivoParseado:
        nonlocal ordem, last_registered
        ordem += 1
        urn_frag = _unique_urn(f"{spec.urn_lex}!{urn_suffix}")
        status, nota = _detect_status_and_note(texto, is_struck)
        caminho = _current_hierarchy()

        ctx_parts = [f"{spec.nome} ({spec.codigo})"]
        if caminho:
            ctx_parts.append(" > ".join(caminho))
        if rubrica:
            ctx_parts.append(rubrica)
        if pai is not None:
            pai_resumo = pai.texto_integral[:220]
            ctx_parts.append(f"{pai.rotulo}: {pai_resumo}")
        ctx_parts.append(f"{rotulo} {texto}".strip())

        disp = DispositivoParseado(
            urn_fragmento=urn_frag,
            norma_urn=spec.urn_lex,
            tipo=tipo,
            rotulo=rotulo,
            numero_normalizado=numero_norm,
            texto_integral=texto,
            texto_contextualizado=" | ".join(ctx_parts),
            caminho_hierarquico=caminho,
            pai_urn=pai.urn_fragmento if pai else None,
            ordem_sequencial=ordem,
            status=status,
            nota_legislativa=nota,
            hash_conteudo=_compute_hash(spec.urn_lex, urn_frag, status, texto),
        )
        dispositivos.append(disp)
        last_registered = disp
        return disp

    def _append_pena(target: DispositivoParseado, pena_line: str) -> None:
        target.texto_integral = f"{target.texto_integral}\n{pena_line}"
        target.texto_contextualizado = f"{target.texto_contextualizado} | {pena_line}"
        _, pena_nota = _detect_status_and_note(pena_line, is_struck=False)
        if pena_nota and pena_nota not in target.nota_legislativa:
            target.nota_legislativa = (
                f"{target.nota_legislativa} ; {pena_nota}".strip(" ;")
                if target.nota_legislativa
                else pena_nota
            )
        target.hash_conteudo = _compute_hash(
            spec.urn_lex, target.urn_fragmento, target.status, target.texto_integral
        )

    for line, is_struck in blocks:
        # 1. Agrupadores macro (LIVRO, TÍTULO, CAPÍTULO, SEÇÃO...)
        m_agr = RE_AGRUPADOR.match(line)
        if m_agr and len(line) < 180 and not line.endswith("."):
            kw = m_agr.group(1).upper()
            level = HIERARCHY_LEVELS.get(kw, 3)
            # Remove níveis mais profundos
            for k in [lv for lv in hierarchy_stack if lv >= level]:
                del hierarchy_stack[k]
            hierarchy_stack[level] = line
            pending_header_level = level
            pending_rubrica = ""
            continue

        # Se a linha anterior foi um cabeçalho curto ("CAPÍTULO I") e a próxima é o subtítulo em caixa alta
        if (
            pending_header_level is not None
            and not RE_ARTIGO.match(line)
            and not RE_PARAGRAFO.match(line)
            and not RE_INCISO.match(line)
            and not RE_PENA.match(line)
            and len(line) < 160
            and not line.endswith(".")
        ):
            hierarchy_stack[pending_header_level] = (
                f"{hierarchy_stack[pending_header_level]} - {line}"
            )
            pending_header_level = None
            continue
        pending_header_level = None

        # 2. Artigo
        m_art = RE_ARTIGO.match(line)
        if m_art:
            base_num = m_art.group(1)
            suffix_letter = (m_art.group(2) or "").upper()
            raw_num = f"{base_num}-{suffix_letter}" if suffix_letter else base_num
            body = _clean_whitespace(m_art.group(3))
            num_norm = raw_num.replace(".", "").lower()
            is_ord = base_num.isdigit() and int(base_num) <= 9
            rotulo = (
                f"Art. {base_num}º-{suffix_letter}"
                if (is_ord and suffix_letter)
                else f"Art. {base_num}{'º' if is_ord else ''}{f'-{suffix_letter}' if suffix_letter else ''}"
            )
            rubrica_atual = pending_rubrica
            pending_rubrica = ""
            current_artigo = _register(
                tipo=TipoDispositivo.ARTIGO,
                urn_suffix=f"art{num_norm}",
                rotulo=rotulo,
                numero_norm=num_norm,
                texto=body or line,
                pai=None,
                is_struck=is_struck,
                rubrica=rubrica_atual,
            )
            current_paragrafo = None
            current_inciso = None
            current_alinea = None
            continue

        # Dispositivos subordinados só existem dentro de um artigo
        if current_artigo is None:
            if not is_struck and len(line) < 140 and not RE_PENA.match(line):
                pending_rubrica = line
            continue

        # 2b. Linha de Pena (cominação penal em bloco separado após Artigo/Parágrafo/Inciso)
        if RE_PENA.match(line):
            pending_rubrica = ""
            if not is_struck and last_registered is not None:
                _append_pena(last_registered, line)
            continue

        # 3. Parágrafo
        m_par = RE_PARAGRAFO.match(line)
        if m_par:
            pending_rubrica = ""
            is_unico = bool(m_par.group(1))
            base_pnum = m_par.group(2) or ""
            p_letter = (m_par.group(3) or "").upper()
            raw_pnum = "1u" if is_unico else (f"{base_pnum}-{p_letter}" if p_letter else base_pnum)
            body = _clean_whitespace(m_par.group(4))
            rotulo = (
                "Parágrafo único"
                if is_unico
                else (f"§ {base_pnum}º-{p_letter}" if p_letter else f"§ {base_pnum}º")
            )
            p_suffix = "par1u" if is_unico else f"par{raw_pnum.lower()}"
            art_suffix = current_artigo.urn_fragmento.split("!")[-1]
            current_paragrafo = _register(
                tipo=TipoDispositivo.PARAGRAFO,
                urn_suffix=f"{art_suffix}_{p_suffix}",
                rotulo=rotulo,
                numero_norm=raw_pnum.lower(),
                texto=body or line,
                pai=current_artigo,
                is_struck=is_struck,
            )
            current_inciso = None
            current_alinea = None
            continue

        # 4. Inciso
        m_inc = RE_INCISO.match(line)
        if m_inc:
            pending_rubrica = ""
            raw_roman = m_inc.group(1)
            body = _clean_whitespace(m_inc.group(2))
            pai = current_paragrafo or current_artigo
            pai_suffix = pai.urn_fragmento.split("!")[-1]
            inc_num = roman_to_int(raw_roman)
            current_inciso = _register(
                tipo=TipoDispositivo.INCISO,
                urn_suffix=f"{pai_suffix}_inc{inc_num}",
                rotulo=f"Inciso {raw_roman}",
                numero_norm=inc_num,
                texto=body or line,
                pai=pai,
                is_struck=is_struck,
            )
            current_alinea = None
            continue

        # 5. Alínea
        m_ali = RE_ALINEA.match(line)
        if m_ali and (current_inciso is not None or current_paragrafo is not None):
            pending_rubrica = ""
            raw_letra = m_ali.group(1).lower()
            body = _clean_whitespace(m_ali.group(2))
            pai = current_inciso or current_paragrafo or current_artigo
            pai_suffix = pai.urn_fragmento.split("!")[-1]
            current_alinea = _register(
                tipo=TipoDispositivo.ALINEA,
                urn_suffix=f"{pai_suffix}_ali-{raw_letra}",
                rotulo=f"Alínea {raw_letra})",
                numero_norm=raw_letra,
                texto=body or line,
                pai=pai,
                is_struck=is_struck,
            )
            continue

        # 6. Item (dentro de alínea)
        m_item = RE_ITEM.match(line)
        if m_item and current_alinea is not None:
            pending_rubrica = ""
            raw_inum = m_item.group(1)
            body = _clean_whitespace(m_item.group(2))
            pai_suffix = current_alinea.urn_fragmento.split("!")[-1]
            _register(
                tipo=TipoDispositivo.ITEM,
                urn_suffix=f"{pai_suffix}_ite{raw_inum.replace('.', '_')}",
                rotulo=f"Item {raw_inum}",
                numero_norm=raw_inum,
                texto=body or line,
                pai=current_alinea,
                is_struck=is_struck,
            )
            continue

        # 7. Rubrica marginal / nomen juris antes do próximo artigo (ex.: "Estupro de vulnerável")
        if not is_struck and 3 <= len(line) <= 140 and not line.endswith(";"):
            pending_rubrica = line

    norma_hash = hashlib.sha256(
        "|".join(d.hash_conteudo for d in dispositivos).encode("utf-8")
    ).hexdigest()

    return NormaParseada(
        spec=spec,
        dispositivos=dispositivos,
        etag=etag,
        last_modified=last_modified,
        hash_norma=norma_hash,
    )
