"""Testes do conector dedicado de Súmulas oficiais do STF e STJ."""

import json
from pathlib import Path

from vade_mecum.ingestion.sumulas import (
    SumulasConnector,
    extrair_dispositivos_da_sumula,
    parse_stf_sumulas_html,
    parse_stj_sumulas_html,
)


def test_parse_stf_sumulas_html_and_auto_links():
    html = """
    <html><body>
      <div class="sumula-item">
        Súmula Vinculante 31: É inconstitucional a incidência do ISS sobre operações de locação de bens móveis, nos termos do art. 156 da Constituição Federal.
      </div>
      <div class="sumula-item">
        Súmula Vinculante 99: Enunciado histórico de exemplo (CANCELADA pelo Plenário).
      </div>
    </body></html>
    """
    sumulas = parse_stf_sumulas_html(html, vinculante=True)
    assert len(sumulas) == 2

    sv31 = sumulas[0]
    assert sv31.id_sumula == "STF-SV-31"
    assert sv31.vinculante is True
    assert sv31.status == "ATIVA"
    assert "urn:lex:br:federal:constituicao:1988-10-05;1988!art156" in sv31.dispositivos_relacionados

    sv99 = sumulas[1]
    assert sv99.id_sumula == "STF-SV-99"
    assert sv99.status == "CANCELADA"


def test_parse_stj_scon_html_and_ctn_links():
    html = """
    <html><body>
      <div class="documento">
        <h3>Súmula 555</h3>
        <p class="textoSumula">
          Quando não houver declaração do débito, o prazo decadencial conta-se na forma do art. 173 do CTN.
        </p>
      </div>
      <div class="documento">
        <h3>Súmula 435</h3>
        <p class="textoSumula">
          Presume-se dissolvida irregularmente a empresa, legitimando o redirecionamento nos termos do art. 135 do CTN.
        </p>
      </div>
    </body></html>
    """
    sumulas = parse_stj_sumulas_html(html)
    assert [s.id_sumula for s in sumulas] == ["STJ-435", "STJ-555"]
    assert "urn:lex:br:federal:lei:1966-10-25;5172!art135" in sumulas[0].dispositivos_relacionados
    assert "urn:lex:br:federal:lei:1966-10-25;5172!art173" in sumulas[1].dispositivos_relacionados


def test_extract_devices_and_json_file_import(tmp_path: Path):
    urns = extrair_dispositivos_da_sumula(
        "Aplica-se o art. 156-A da Constituição Federal e a Lei Complementar nº 214, de 2025."
    )
    assert "urn:lex:br:federal:constituicao:1988-10-05;1988!art156-a" in urns

    json_file = tmp_path / "sumulas_custom.json"
    json_file.write_text(
        json.dumps(
            [
                {
                    "tribunal": "STF",
                    "numero": 50,
                    "vinculante": True,
                    "enunciado": "Norma que altera prazo de recolhimento não viola o art. 150 da CF/88.",
                }
            ]
        ),
        encoding="utf-8",
    )
    conn = SumulasConnector(cache_dir=tmp_path)
    res = conn.import_from_file(json_file, tribunal_default="STF")
    assert res.total_importadas == 1
    assert res.vinculos_extraidos >= 1
    assert res.sumulas[0].id_sumula == "STF-SV-50"
