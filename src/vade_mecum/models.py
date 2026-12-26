"""Modelos de domínio do Grafo de Conhecimento Jurídico Temporal."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import Enum

from pydantic import BaseModel, Field


class TipoDispositivo(str, Enum):
    ARTIGO = "Artigo"
    CAPUT = "Caput"
    PARAGRAFO = "Paragrafo"
    INCISO = "Inciso"
    ALINEA = "Alinea"
    ITEM = "Item"


class StatusVigencia(str, Enum):
    VIGENTE = "VIGENTE"
    ALTERADO = "ALTERADO"
    REVOGADO = "REVOGADO"
    VETADO = "VETADO"
    INCONSTITUCIONAL = "INCONSTITUCIONAL"


class TipoRelacao(str, Enum):
    REMITE_A = "REMITE_A"
    CITA = "CITA"
    ALTERA = "ALTERA"
    REVOGA_TOTAL = "REVOGA_TOTAL"
    REVOGA_PARCIAL = "REVOGA_PARCIAL"
    REGULAMENTA = "REGULAMENTA"
    INTERPRETA = "INTERPRETA"


class NormaSpec(BaseModel):
    """Especificação de uma norma no catálogo oficial de fontes abertas."""

    codigo: str = Field(description="Identificador curto, ex: CF88, CTN, LC214")
    nome: str
    apelidos: list[str] = Field(default_factory=list)
    tipo: str = Field(description="CF, EC, LC, Lei, Decreto-Lei")
    numero: str
    ano: int
    data_publicacao: date
    urn_lex: str = Field(description="URN persistente padrão LexML Brasil")
    url_planalto: str
    categoria: str = Field(description="nucleo | tributario | reforma_tributaria")
    ementa: str = ""


class EdicaoVadeMecum(BaseModel):
    """Representa um snapshot/versão do Vade Mecum (ex: v2026.2, v2027.1-fev)."""

    id_edicao: str
    descricao: str = ""
    data_corte: date
    origem: str = "fontes-oficiais-abertas"
    criado_em: datetime = Field(default_factory=lambda: datetime.now(UTC))
    hash_snapshot: str = ""


class DispositivoParseado(BaseModel):
    """Unidade normativa estruturada conforme LC 95/1998 e padrão LexML."""

    urn_fragmento: str
    norma_urn: str
    tipo: TipoDispositivo
    rotulo: str
    numero_normalizado: str
    texto_integral: str
    texto_contextualizado: str = ""
    caminho_hierarquico: list[str] = Field(default_factory=list)
    pai_urn: str | None = None
    ordem_sequencial: int = 0
    status: StatusVigencia = StatusVigencia.VIGENTE
    nota_legislativa: str = ""
    hash_conteudo: str = ""


class RemissaoExtraida(BaseModel):
    """Aresta de citação/remissão extraída de um dispositivo."""

    origem_urn: str
    destino_urn: str
    tipo: TipoRelacao = TipoRelacao.REMITE_A
    trecho_evidencia: str = ""
    confianca: float = 1.0


class Sumula(BaseModel):
    """Enunciado de Súmula de Tribunal Superior."""

    id_sumula: str
    tribunal: str
    numero: int
    vinculante: bool = False
    enunciado: str
    status: str = "ATIVA"
    dispositivos_relacionados: list[str] = Field(default_factory=list)
    hash_conteudo: str = ""


class NormaParseada(BaseModel):
    """Resultado completo do parser de uma norma."""

    spec: NormaSpec
    dispositivos: list[DispositivoParseado]
    remissoes: list[RemissaoExtraida] = Field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    hash_norma: str = ""


class DiffItem(BaseModel):
    """Diferença individual detectada entre versões de um dispositivo."""

    urn_fragmento: str
    norma_urn: str
    rotulo: str
    mudanca: str = Field(description="ADICIONADO | ALTERADO | REVOGADO | REATIVADO")
    texto_anterior: str | None = None
    texto_novo: str | None = None
    nota_legislativa: str = ""


class DiffReport(BaseModel):
    """Relatório consolidado de atualização entre duas versões do Vade Mecum."""

    edicao_anterior: str | None = None
    edicao_nova: str
    total_processados: int = 0
    inalterados: int = 0
    adicionados: int = 0
    alterados: int = 0
    revogados: int = 0
    reembeddings_necessarios: int = 0
    itens: list[DiffItem] = Field(default_factory=list)


class SearchHit(BaseModel):
    """Resultado unificado retornado pelo motor de busca híbrida + expansão em grafo."""

    urn_fragmento: str
    norma_urn: str
    norma_codigo: str
    norma_nome: str
    rotulo: str
    texto_integral: str
    caminho_hierarquico: list[str] = Field(default_factory=list)
    status: StatusVigencia = StatusVigencia.VIGENTE
    nota_legislativa: str = ""
    edicao: str = ""
    score_final: float = 0.0
    score_lexico: float = 0.0
    score_semantico: float = 0.0
    score_grafo: float = 0.0
    contexto_pai: str | None = None
    remissoes: list[dict[str, str]] = Field(default_factory=list)
    sumulas: list[dict[str, str]] = Field(default_factory=list)
