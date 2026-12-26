"""Catálogo oficial de normas abertas (Planalto + LexML URN).

Cobre:
- Núcleo clássico do Vade Mecum (CF/88, CC, CPC, CP, CPP, CLT, CDC, ECA, LINDB)
- Direito Tributário clássico (CTN, LEF, Lei Kandir, ISS, Simples Nacional)
- Reforma Tributária sobre o Consumo (EC 132/2023, LC 214/2025, LC 227/2026)
"""

from __future__ import annotations

from datetime import date

from vade_mecum.models import NormaSpec

CATALOGO_NORMAS: list[NormaSpec] = [
    # === NÚCLEO CONSTITUCIONAL E CÓDIGOS PRINCIPAIS ===
    NormaSpec(
        codigo="CF88",
        nome="Constituição da República Federativa do Brasil de 1988",
        apelidos=["CF", "CF/88", "CRFB", "CRFB/88", "Constituição Federal", "Constituicao"],
        tipo="CF",
        numero="1988",
        ano=1988,
        data_publicacao=date(1988, 10, 5),
        urn_lex="urn:lex:br:federal:constituicao:1988-10-05;1988",
        url_planalto="https://www.planalto.gov.br/ccivil_03/constituicao/constituicaocompilado.htm",
        categoria="nucleo",
        ementa="Constituição da República Federativa do Brasil (texto compilado com Emendas Constitucionais).",
    ),
    NormaSpec(
        codigo="LINDB",
        nome="Lei de Introdução às Normas do Direito Brasileiro",
        apelidos=["LINDB", "LICC", "DL 4657", "Decreto-Lei 4.657/1942"],
        tipo="Decreto-Lei",
        numero="4657",
        ano=1942,
        data_publicacao=date(1942, 9, 4),
        urn_lex="urn:lex:br:federal:decreto.lei:1942-09-04;4657",
        url_planalto="https://www.planalto.gov.br/ccivil_03/decreto-lei/del4657compilado.htm",
        categoria="nucleo",
        ementa="Lei de Introdução às normas do Direito Brasileiro.",
    ),
    NormaSpec(
        codigo="CC",
        nome="Código Civil",
        apelidos=["CC", "CC/02", "CC/2002", "Lei 10.406/2002", "Lei 10406"],
        tipo="Lei",
        numero="10406",
        ano=2002,
        data_publicacao=date(2002, 1, 10),
        urn_lex="urn:lex:br:federal:lei:2002-01-10;10406",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/2002/l10406compilada.htm",
        categoria="nucleo",
        ementa="Institui o Código Civil.",
    ),
    NormaSpec(
        codigo="CPC",
        nome="Código de Processo Civil",
        apelidos=["CPC", "CPC/15", "CPC/2015", "NCPC", "Lei 13.105/2015", "Lei 13105"],
        tipo="Lei",
        numero="13105",
        ano=2015,
        data_publicacao=date(2015, 3, 16),
        urn_lex="urn:lex:br:federal:lei:2015-03-16;13105",
        url_planalto="https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2015/lei/l13105.htm",
        categoria="nucleo",
        ementa="Código de Processo Civil.",
    ),
    NormaSpec(
        codigo="CP",
        nome="Código Penal",
        apelidos=["CP", "CP/40", "DL 2848", "Decreto-Lei 2.848/1940"],
        tipo="Decreto-Lei",
        numero="2848",
        ano=1940,
        data_publicacao=date(1940, 12, 7),
        urn_lex="urn:lex:br:federal:decreto.lei:1940-12-07;2848",
        url_planalto="https://www.planalto.gov.br/ccivil_03/decreto-lei/del2848compilado.htm",
        categoria="nucleo",
        ementa="Código Penal.",
    ),
    NormaSpec(
        codigo="CPP",
        nome="Código de Processo Penal",
        apelidos=["CPP", "CPP/41", "DL 3689", "Decreto-Lei 3.689/1941"],
        tipo="Decreto-Lei",
        numero="3689",
        ano=1941,
        data_publicacao=date(1941, 10, 3),
        urn_lex="urn:lex:br:federal:decreto.lei:1941-10-03;3689",
        url_planalto="https://www.planalto.gov.br/ccivil_03/decreto-lei/del3689compilado.htm",
        categoria="nucleo",
        ementa="Código de Processo Penal.",
    ),
    NormaSpec(
        codigo="CLT",
        nome="Consolidação das Leis do Trabalho",
        apelidos=["CLT", "DL 5452", "Decreto-Lei 5.452/1943"],
        tipo="Decreto-Lei",
        numero="5452",
        ano=1943,
        data_publicacao=date(1943, 5, 1),
        urn_lex="urn:lex:br:federal:decreto.lei:1943-05-01;5452",
        url_planalto="https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452compilado.htm",
        categoria="nucleo",
        ementa="Aprova a Consolidação das Leis do Trabalho.",
    ),
    NormaSpec(
        codigo="CDC",
        nome="Código de Defesa do Consumidor",
        apelidos=["CDC", "Lei 8.078/1990", "Lei 8078"],
        tipo="Lei",
        numero="8078",
        ano=1990,
        data_publicacao=date(1990, 9, 11),
        urn_lex="urn:lex:br:federal:lei:1990-09-11;8078",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm",
        categoria="nucleo",
        ementa="Dispõe sobre a proteção do consumidor e dá outras providências.",
    ),
    NormaSpec(
        codigo="ECA",
        nome="Estatuto da Criança e do Adolescente",
        apelidos=["ECA", "Lei 8.069/1990", "Lei 8069"],
        tipo="Lei",
        numero="8069",
        ano=1990,
        data_publicacao=date(1990, 7, 13),
        urn_lex="urn:lex:br:federal:lei:1990-07-13;8069",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/l8069compilado.htm",
        categoria="nucleo",
        ementa="Dispõe sobre o Estatuto da Criança e do Adolescente e dá outras providências.",
    ),
    # === DIREITO TRIBUTÁRIO ===
    NormaSpec(
        codigo="CTN",
        nome="Código Tributário Nacional",
        apelidos=["CTN", "Lei 5.172/1966", "Lei 5172"],
        tipo="Lei",
        numero="5172",
        ano=1966,
        data_publicacao=date(1966, 10, 25),
        urn_lex="urn:lex:br:federal:lei:1966-10-25;5172",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/l5172compilado.htm",
        categoria="tributario",
        ementa="Dispõe sobre o Sistema Tributário Nacional e institui normas gerais de direito tributário.",
    ),
    NormaSpec(
        codigo="LEF",
        nome="Lei de Execução Fiscal",
        apelidos=["LEF", "Lei 6.830/1980", "Lei 6830"],
        tipo="Lei",
        numero="6830",
        ano=1980,
        data_publicacao=date(1980, 9, 22),
        urn_lex="urn:lex:br:federal:lei:1980-09-22;6830",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/l6830.htm",
        categoria="tributario",
        ementa="Dispõe sobre a cobrança judicial da Dívida Ativa da Fazenda Pública.",
    ),
    NormaSpec(
        codigo="LC87",
        nome="Lei Kandir (ICMS)",
        apelidos=["Lei Kandir", "LC 87/1996", "LC 87", "LCP 87"],
        tipo="LC",
        numero="87",
        ano=1996,
        data_publicacao=date(1996, 9, 13),
        urn_lex="urn:lex:br:federal:lei.complementar:1996-09-13;87",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp87.htm",
        categoria="tributario",
        ementa="Dispõe sobre o imposto dos Estados e do DF sobre operações relativas à circulação de mercadorias e serviços (ICMS).",
    ),
    NormaSpec(
        codigo="LC116",
        nome="Lei Complementar do ISSQN",
        apelidos=["LC 116/2003", "LC 116", "Lei do ISS"],
        tipo="LC",
        numero="116",
        ano=2003,
        data_publicacao=date(2003, 7, 31),
        urn_lex="urn:lex:br:federal:lei.complementar:2003-07-31;116",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp116.htm",
        categoria="tributario",
        ementa="Dispõe sobre o Imposto Sobre Serviços de Qualquer Natureza (ISSQN).",
    ),
    NormaSpec(
        codigo="LC123",
        nome="Estatuto Nacional da Microempresa e da Empresa de Pequeno Porte (Simples Nacional)",
        apelidos=["Simples Nacional", "LC 123/2006", "LC 123"],
        tipo="LC",
        numero="123",
        ano=2006,
        data_publicacao=date(2006, 12, 14),
        urn_lex="urn:lex:br:federal:lei.complementar:2006-12-14;123",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp123.htm",
        categoria="tributario",
        ementa="Institui o Estatuto Nacional da Microempresa e da Empresa de Pequeno Porte.",
    ),
    # === REFORMA TRIBUTÁRIA SOBRE O CONSUMO (EC 132/2023, LC 214/2025, LC 227/2026) ===
    NormaSpec(
        codigo="EC132",
        nome="Emenda Constitucional nº 132/2023 (Reforma Tributária)",
        apelidos=["EC 132", "EC 132/2023", "Reforma Tributária", "PEC 45"],
        tipo="EC",
        numero="132",
        ano=2023,
        data_publicacao=date(2023, 12, 20),
        urn_lex="urn:lex:br:federal:emenda.constitucional:2023-12-20;132",
        url_planalto="https://www.planalto.gov.br/ccivil_03/constituicao/emendas/emc/emc132.htm",
        categoria="reforma_tributaria",
        ementa="Altera o Sistema Tributário Nacional (institui IBS, CBS e Imposto Seletivo na CF/88).",
    ),
    NormaSpec(
        codigo="LC214",
        nome="Lei Complementar nº 214/2025 (Instituição do IBS, CBS e Imposto Seletivo)",
        apelidos=["LC 214", "LC 214/2025", "LCP 214", "PLP 68", "Lei do IBS e CBS"],
        tipo="LC",
        numero="214",
        ano=2025,
        data_publicacao=date(2025, 1, 16),
        urn_lex="urn:lex:br:federal:lei.complementar:2025-01-16;214",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp214.htm",
        categoria="reforma_tributaria",
        ementa="Institui o Imposto sobre Bens e Serviços (IBS), a Contribuição Social sobre Bens e Serviços (CBS) e o Imposto Seletivo (IS).",
    ),
    NormaSpec(
        codigo="LC227",
        nome="Lei Complementar nº 227/2026 (Comitê Gestor do IBS, PAT do IBS e ITCMD)",
        apelidos=["LC 227", "LC 227/2026", "LCP 227", "PLP 108", "CGIBS", "Lei do CG-IBS"],
        tipo="LC",
        numero="227",
        ano=2026,
        data_publicacao=date(2026, 1, 13),
        urn_lex="urn:lex:br:federal:lei.complementar:2026-01-13;227",
        url_planalto="https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp227.htm",
        categoria="reforma_tributaria",
        ementa="Institui o Comitê Gestor do IBS (CGIBS), dispõe sobre o processo administrativo tributário do IBS, normas gerais do ITCMD e altera a LC 214/2025.",
    ),
]


def listar_normas(categorias: list[str] | None = None) -> list[NormaSpec]:
    """Retorna normas do catálogo, opcionalmente filtradas por categoria."""
    if not categorias:
        return list(CATALOGO_NORMAS)
    cats = {c.lower() for c in categorias}
    return [n for n in CATALOGO_NORMAS if n.categoria.lower() in cats]


def buscar_norma_por_codigo(codigo: str) -> NormaSpec | None:
    """Resolve uma norma pelo código curto ou apelido."""
    alvo = codigo.strip().lower()
    for norma in CATALOGO_NORMAS:
        if norma.codigo.lower() == alvo:
            return norma
        if any(a.lower() == alvo for a in norma.apelidos):
            return norma
    return None


def mapa_urn_por_numero() -> dict[tuple[str, str], NormaSpec]:
    """Mapa auxiliar (tipo_normalizado, numero_sem_ponto) -> NormaSpec para resolução de citações."""
    mapa: dict[tuple[str, str], NormaSpec] = {}
    for norma in CATALOGO_NORMAS:
        num = norma.numero.replace(".", "")
        mapa[(norma.tipo.lower(), num)] = norma
    return mapa
