"""Testes unitários do parser normativo LC 95/1998 e geração de URNs LexML."""

from vade_mecum.catalog import buscar_norma_por_codigo
from vade_mecum.ingestion.parser import parse_norma_html, parse_norma_text, roman_to_int
from vade_mecum.models import StatusVigencia, TipoDispositivo


def test_roman_to_int_with_suffix():
    assert roman_to_int("I") == "1"
    assert roman_to_int("IV") == "4"
    assert roman_to_int("XIV-A") == "14-a"
    assert roman_to_int("LXXVIII") == "78"


def test_parse_reforma_tributaria_hierarchy_and_urns():
    cf = buscar_norma_por_codigo("CF88")
    assert cf is not None

    sample_text = """
    TÍTULO VI
    DA TRIBUTAÇÃO E DO ORÇAMENTO
    CAPÍTULO I
    DO SISTEMA TRIBUTÁRIO NACIONAL
    Art. 156-A. Lei complementar instituirá imposto sobre bens e serviços de competência compartilhada entre Estados, Distrito Federal e Municípios. (Incluído pela Emenda Constitucional nº 132, de 2023)
    § 1º O imposto previsto no caput será informado pelo princípio da neutralidade e atenderá ao seguinte:
    I - incidirá sobre operações com bens materiais ou imateriais, inclusive direitos, ou com serviços;
    a) aplica-se às importações de bens e serviços;
    1. inclusive quando realizadas por pessoa física;
    Art. 156-B. Os Estados, o Distrito Federal e os Municípios exercerão de forma integrada as competências administrativas relativas ao imposto de que trata o art. 156-A.
    """

    parsed = parse_norma_text(cf, sample_text)
    urns = {d.urn_fragmento: d for d in parsed.dispositivos}

    art_156a = urns[f"{cf.urn_lex}!art156-a"]
    assert art_156a.tipo == TipoDispositivo.ARTIGO
    assert art_156a.status == StatusVigencia.VIGENTE
    assert "Emenda Constitucional nº 132" in art_156a.nota_legislativa
    assert any("TRIBUTÁRIO" in h for h in art_156a.caminho_hierarquico)

    par1 = urns[f"{cf.urn_lex}!art156-a_par1"]
    assert par1.pai_urn == art_156a.urn_fragmento
    assert par1.tipo == TipoDispositivo.PARAGRAFO

    inc1 = urns[f"{cf.urn_lex}!art156-a_par1_inc1"]
    assert inc1.pai_urn == par1.urn_fragmento
    assert inc1.tipo == TipoDispositivo.INCISO

    ali_a = urns[f"{cf.urn_lex}!art156-a_par1_inc1_ali-a"]
    assert ali_a.pai_urn == inc1.urn_fragmento
    assert ali_a.tipo == TipoDispositivo.ALINEA

    item1 = urns[f"{cf.urn_lex}!art156-a_par1_inc1_ali-a_ite1"]
    assert item1.pai_urn == ali_a.urn_fragmento
    assert item1.tipo == TipoDispositivo.ITEM
    assert "CF88" in item1.texto_contextualizado


def test_parse_html_strikethrough_and_veto():
    lc214 = buscar_norma_por_codigo("LC214")
    assert lc214 is not None

    html = """
    <html><body>
      <p>Art. 1º Ficam instituídos o IBS, a CBS e o Imposto Seletivo.</p>
      <p><strike>Art. 2º Dispositivo antigo revogado. (Revogado pela Lei Complementar nº 227, de 2026)</strike></p>
      <p>Art. 3º (VETADO).</p>
    </body></html>
    """
    parsed = parse_norma_html(lc214, html)
    by_urn = {d.urn_fragmento: d for d in parsed.dispositivos}

    assert by_urn[f"{lc214.urn_lex}!art1"].status == StatusVigencia.VIGENTE
    assert by_urn[f"{lc214.urn_lex}!art2"].status == StatusVigencia.REVOGADO
    assert by_urn[f"{lc214.urn_lex}!art3"].status == StatusVigencia.VETADO


def test_parse_nested_strikethrough_tags_without_nonetype_error():
    cf = buscar_norma_por_codigo("CF88")
    assert cf is not None

    html = """
    <html><body>
      <p>
        <strike><font face="Arial"><a href="#old">Texto antigo revogado</a></font></strike>
        Art. 5º Todos são iguais perante a lei, sem distinção de qualquer natureza.
      </p>
    </body></html>
    """
    parsed = parse_norma_html(cf, html)
    assert len(parsed.dispositivos) == 1
    assert "Todos são iguais perante a lei" in parsed.dispositivos[0].texto_integral
    assert "Texto antigo revogado" not in parsed.dispositivos[0].texto_integral


def test_parse_codigo_penal_penas_and_paragrafo_suffix():
    cp = buscar_norma_por_codigo("CP")
    assert cp is not None

    html = """
    <html><body>
      <p>Sedução</p>
      <p>Art. 217 - (Revogado pela Lei nº 11.106, de 2005)</p>
      <p>Estupro de vulnerável</p>
      <p>Art. 217-A. Ter conjunção carnal ou praticar outro ato libidinoso com menor de 14 (catorze) anos:</p>
      <p>Pena – reclusão, de 10 (dez) a 18 (dezoito) anos, e multa. (Redação dada pela Lei nº 15.280, de 2025)</p>
      <p>§ 1<sup>o</sup> Incorre na mesma pena quem pratica as ações descritas no caput...</p>
      <p>§ 3<sup>o</sup> Se da conduta resulta lesão corporal de natureza grave:</p>
      <p>Pena – reclusão, de 12 (doze) a 24 (vinte e quatro) anos, e multa.</p>
      <p>§ 4º-A. É absoluta a presunção de vulnerabilidade da vítima.</p>
    </body></html>
    """
    parsed = parse_norma_html(cp, html)
    by_urn = {d.urn_fragmento: d for d in parsed.dispositivos}

    art217 = by_urn[f"{cp.urn_lex}!art217"]
    assert art217.status == StatusVigencia.REVOGADO

    art217a = by_urn[f"{cp.urn_lex}!art217-a"]
    assert "Pena – reclusão, de 10 (dez) a 18 (dezoito) anos, e multa." in art217a.texto_integral
    assert "Estupro de vulnerável" in art217a.texto_contextualizado

    par1 = by_urn[f"{cp.urn_lex}!art217-a_par1"]
    assert par1.texto_integral.startswith("Incorre na mesma pena")

    par3 = by_urn[f"{cp.urn_lex}!art217-a_par3"]
    assert "Pena – reclusão, de 12 (doze) a 24 (vinte e quatro) anos, e multa." in par3.texto_integral

    par4a = by_urn[f"{cp.urn_lex}!art217-a_par4-a"]
    assert par4a.rotulo == "§ 4º-A"
    assert "presunção de vulnerabilidade" in par4a.texto_integral
