"""Contrato de dados da extracao da nota fiscal.

Os campos usam camelCase porque estes modelos sao o response_schema enviado ao
Gemini e tambem o JSON devolvido ao front (ver frontend/src/types.ts).
"""

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class CategoriaDespesa(str, Enum):
    """As 9 categorias padrao (seed de C002_CLASSIFICACAO). O agent pode criar outras."""

    INSUMOS_AGRICOLAS = "INSUMOS AGRÍCOLAS"
    MANUTENCAO_E_OPERACAO = "MANUTENÇÃO E OPERAÇÃO"
    RECURSOS_HUMANOS = "RECURSOS HUMANOS"
    SERVICOS_OPERACIONAIS = "SERVIÇOS OPERACIONAIS"
    INFRAESTRUTURA_E_UTILIDADES = "INFRAESTRUTURA E UTILIDADES"
    ADMINISTRATIVAS = "ADMINISTRATIVAS"
    SEGUROS_E_PROTECAO = "SEGUROS E PROTEÇÃO"
    IMPOSTOS_E_TAXAS = "IMPOSTOS E TAXAS"
    INVESTIMENTOS = "INVESTIMENTOS"


class Fornecedor(BaseModel):
    razaoSocial: str | None = Field(description="Razao social do emitente da nota fiscal")
    fantasia: str | None = Field(
        default=None, description="Nome fantasia do emitente, se constar na nota"
    )
    cnpj: str | None = Field(description="CNPJ do emitente, no formato 00.000.000/0000-00")


class Faturado(BaseModel):
    nomeCompleto: str | None = Field(
        description="Nome completo / razao social do destinatario da nota fiscal"
    )
    cpf: str | None = Field(
        description="CPF do destinatario, no formato 000.000.000-00 (null se nao houver CPF)"
    )


class ItemNota(BaseModel):
    descricao: str = Field(description="Descricao do produto/servico, como impressa na nota")
    unidade: str | None = Field(
        default=None, description="Unidade comercial do item (UN, L, KG, CX...), se constar"
    )
    quantidade: float | None = Field(description="Quantidade do item (coluna QUANT./QTD.)")
    valorUnitario: float | None = Field(
        description="Valor unitario do item (coluna V. UNIT./VALOR UNITARIO)"
    )
    valorTotal: float | None = Field(
        description="Valor total do item (coluna V. TOTAL), quantidade x valor unitario"
    )


class Parcela(BaseModel):
    numero: int = Field(description="Numero sequencial da parcela, iniciando em 1")
    dataVencimento: str | None = Field(
        description="Data de vencimento da parcela (YYYY-MM-DD)"
    )
    valor: float | None = Field(description="Valor da parcela")


# ---------------------------------------------------------------------------
# Esquemas das etapas
# ---------------------------------------------------------------------------


class EsquemaIdentificacao(BaseModel):
    """Agent1, etapa 1 — quem emitiu a nota, para quem e qual e a nota."""

    fornecedor: Fornecedor
    faturado: Faturado
    numeroNotaFiscal: str | None = Field(description="Numero da nota fiscal")
    dataEmissao: str | None = Field(description="Data de emissao da nota (YYYY-MM-DD)")


class EsquemaItens(BaseModel):
    """Agent1, etapa 2 — o que foi comprado: cada item com quantidade e valores."""

    itens: list[ItemNota] = Field(
        description="Itens do bloco DADOS DOS PRODUTOS/SERVICOS, um por linha, na ordem da nota"
    )


class EsquemaFinanceiro(BaseModel):
    """Agent1, etapa 3 — quanto e quando pagar."""

    quantidadeParcelas: int = Field(description="Quantidade total de parcelas da nota")
    parcelas: list[Parcela] = Field(
        description="Parcelas da nota, uma para cada vencimento distinto"
    )
    valorTotal: float | None = Field(description="Valor total da nota fiscal")


class EsquemaClassificacao(BaseModel):
    """Agent2 — em que tipo de despesa a nota se enquadra (interpretado, nao extraido).

    Para o Gemini a etapa usa agent2.etapas.esquema_classificacao, com as categorias ativas.
    """

    tiposDespesa: list[str] = Field(
        description=(
            "Classificacao da despesa interpretada a partir dos produtos da nota. "
            "Nao e um campo extraido do documento. Deve conter ao menos uma categoria."
        )
    )


class NovaCategoria(BaseModel):
    nome: str = Field(
        description="Nome curto em MAIUSCULAS, no estilo das existentes (ex.: SERVICOS OPERACIONAIS)"
    )
    descricao: str = Field(
        description="O que entra nesta categoria, com exemplos de itens, em uma frase"
    )


# Bases em ordem inversa para os campos sairem na ordem das etapas.
class NotaExtraida(EsquemaFinanceiro, EsquemaItens, EsquemaIdentificacao):
    """O que o Agent1 le do PDF (identificacao, itens e financeiro), sem a classificacao."""


class NotaFiscalExtraida(EsquemaClassificacao, NotaExtraida):
    """Nota completa de CONTAS A PAGAR: a extracao do Agent1 + a classificacao do Agent2."""


# ---------------------------------------------------------------------------
# Verificacao
# ---------------------------------------------------------------------------


class StatusEtapa(str, Enum):
    CONCLUIDA = "concluida"
    FALHOU = "falhou"
    NAO_EXECUTADA = "nao_executada"


class VerificacaoEtapa(BaseModel):
    etapa: str
    titulo: str
    agente: str | None = Field(default=None, description="Agent que executou a etapa")
    status: StatusEtapa
    tentativas: int = 0
    modelo: str | None = Field(default=None, description="Modelo que atendeu a etapa")
    duracaoMs: int = 0
    problemas: list[str] = Field(
        default_factory=list, description="Falhas que impedem concluir a etapa"
    )
    avisos: list[str] = Field(
        default_factory=list, description="Pontos de atencao que nao impedem concluir"
    )


class Categoria(BaseModel):
    nome: str
    descricao: str
    padrao: bool = Field(description="true para as 9 categorias padrao do sistema")
    ativa: bool = True
    criadaEm: str | None = None
    notaOrigem: str | None = Field(
        default=None, description="Numero da nota que levou o agent a criar a categoria"
    )


class SituacaoCategoria(BaseModel):
    nome: str
    ativa: bool


class FonteRAG(BaseModel):
    """Um documento recuperado do banco: um item de nota fiscal (ou a nota, se sem itens)."""

    chave: str = Field(description='"item:<id>" ou "nota:<id>" (nota sem itens detalhados)')
    idMovimentoContas: int
    idItemContas: int | None = None
    numeroNotaFiscal: str | None
    dataEmissao: date
    fornecedor: str
    descricao: str | None
    unidade: str | None = None
    quantidade: float | None = None
    valorUnitario: float | None = None
    valorTotal: float
    classificacoes: list[str]
    relevancia: float
    palavrasCorrespondentes: list[str] = Field(default_factory=list)
    considerado: bool = Field(
        default=False, description="true se o modelo usou o documento na resposta"
    )


class ResultadoRAG(BaseModel):
    estrategia: Literal["simples", "embeddings"]
    resposta: str
    valorTotal: float | None = Field(
        default=None, description="Soma dos valores dos documentos usados na resposta"
    )
    documentosRecuperados: int
    documentosTotal: int = Field(description="Documentos (itens) existentes na base ativa")
    duracaoSegundos: float
    modelo: str | None = None
    tokensEntrada: int = 0
    tokensSaida: int = 0
    tokensTotal: int = 0
    fontes: list[FonteRAG]


class InterpretacaoRAG(BaseModel):
    categorias: list[str] = Field(default_factory=list)
    termos: list[str] = Field(default_factory=list)
    fornecedor: str | None = None
    modelo: str | None = None
    duracaoSegundos: float = 0.0
    tokensEntrada: int = 0
    tokensSaida: int = 0


class RespostaRAG(BaseModel):
    modo: Literal["simples", "embeddings", "comparar"]
    interpretacao: InterpretacaoRAG
    resultados: list[ResultadoRAG]


class ResultadoExtracao(BaseModel):
    concluida: bool
    etapas: list[VerificacaoEtapa]
    dados: NotaFiscalExtraida | None = None
    categoriaCriada: Categoria | None = Field(
        default=None,
        description="Categoria nova sugerida pelo agent; e criada no banco ao lancar a nota",
    )

