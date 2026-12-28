"""Taxonomia semântica de categorias jurídicas, cores (Tema Claro/Escuro) e relações no grafo."""

from __future__ import annotations

from typing import Any

# Mapeamento de códigos de normas para categorias jurídicas do grafo
NORMA_TO_CATEGORY: dict[str, str] = {
    "CF88": "constitucional",
    "EC132": "reforma_tributaria",
    "CTN": "tributario",
    "LEF": "tributario",
    "LC87": "tributario",
    "LC116": "tributario",
    "LC123": "tributario",
    "LC214": "reforma_tributaria",
    "LC227": "reforma_tributaria",
    "CC": "civil_processual",
    "CPC": "civil_processual",
    "LINDB": "civil_processual",
    "CP": "penal",
    "CPP": "penal",
    "CLT": "trabalho_social",
    "CDC": "trabalho_social",
    "ECA": "trabalho_social",
}

GRAPH_CATEGORIES: dict[str, dict[str, str]] = {
    "constitucional": {
        "id": "constitucional",
        "label": "Constitucional (CF/88)",
        "light": "#1D4ED8",
        "dark": "#60A5FA",
        "shape": "hex",
    },
    "reforma_tributaria": {
        "id": "reforma_tributaria",
        "label": "Reforma Tributária (EC 132 / LC 214 / LC 227)",
        "light": "#0D9488",
        "dark": "#2DD4BF",
        "shape": "ring",
    },
    "tributario": {
        "id": "tributario",
        "label": "Tributário (CTN / LEF / ICMS / ISS)",
        "light": "#15803D",
        "dark": "#4ADE80",
        "shape": "circle",
    },
    "civil_processual": {
        "id": "civil_processual",
        "label": "Civil & Processo Civil",
        "light": "#4F46E5",
        "dark": "#818CF8",
        "shape": "circle",
    },
    "penal": {
        "id": "penal",
        "label": "Penal & Processo Penal",
        "light": "#DC2626",
        "dark": "#F87171",
        "shape": "circle",
    },
    "trabalho_social": {
        "id": "trabalho_social",
        "label": "Trabalho, Consumo & Social",
        "light": "#D97706",
        "dark": "#FBBF24",
        "shape": "circle",
    },
    "sumula": {
        "id": "sumula",
        "label": "Jurisprudência (Súmulas STF/STJ)",
        "light": "#7C3AED",
        "dark": "#C084FC",
        "shape": "diamond",
    },
}

GRAPH_RELATIONS: dict[str, dict[str, Any]] = {
    "PAI_DE": {
        "id": "PAI_DE",
        "label": "Hierarquia (Art → § → Inc)",
        "light": "#94A3B8",
        "dark": "#64748B",
        "dash": "",
        "width": 1.6,
    },
    "REMITE_A": {
        "id": "REMITE_A",
        "label": "Remissão Direta",
        "light": "#2F6F65",
        "dark": "#34D399",
        "dash": "",
        "width": 2.2,
    },
    "CITA": {
        "id": "CITA",
        "label": "Citação de Norma",
        "light": "#3B5CCC",
        "dark": "#60A5FA",
        "dash": "4 3",
        "width": 1.8,
    },
    "ALTERA": {
        "id": "ALTERA",
        "label": "Altera / Reforma",
        "light": "#B7791F",
        "dark": "#FBBF24",
        "dash": "",
        "width": 2.5,
    },
    "REVOGA_PARCIAL": {
        "id": "REVOGA_PARCIAL",
        "label": "Revogação",
        "light": "#DC2626",
        "dark": "#F87171",
        "dash": "6 4",
        "width": 2.0,
    },
    "INTERPRETA": {
        "id": "INTERPRETA",
        "label": "Súmula Interpreta",
        "light": "#6D4AA8",
        "dark": "#C084FC",
        "dash": "8 3 2 3",
        "width": 2.0,
    },
    "SUCEDE_VERSAO": {
        "id": "SUCEDE_VERSAO",
        "label": "Evolução de Versão",
        "light": "#0EA5E9",
        "dark": "#38BDF8",
        "dash": "3 3",
        "width": 1.8,
    },
}


def resolve_category(norma_codigo: str = "", is_sumula: bool = False) -> str:
    if is_sumula:
        return "sumula"
    return NORMA_TO_CATEGORY.get(norma_codigo.upper().strip(), "constitucional")


def get_taxonomy_payload() -> dict[str, Any]:
    return {
        "categories": list(GRAPH_CATEGORIES.values()),
        "relations": list(GRAPH_RELATIONS.values()),
    }
