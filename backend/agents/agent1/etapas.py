"""Etapas do Agent1 (extracao do PDF): cada uma tem seu esquema, sua instrucao e seu verificador."""

from pydantic import Field

from models import EsquemaFinanceiro, EsquemaIdentificacao, EsquemaItens

from ..etapa import Etapa
from .verificacao import (
    formatar_cnpj,
    formatar_cpf,
    verificar_financeiro,
    verificar_identificacao,
    verificar_itens,
)

AGENTE = "Agent1"

BASE = """Você é um agente especialista em notas fiscais eletrônicas brasileiras (DANFE).
A nota fiscal em anexo representa um registro de CONTAS A PAGAR.

A extração é feita em etapas. Nesta etapa, preencha SOMENTE os campos do esquema pedido.
Não invente dados: use apenas o que consta no documento. Se uma informação não constar,
devolva null no campo correspondente.
"""

INSTRUCAO_IDENTIFICACAO = BASE + """
Etapa: IDENTIFICAÇÃO da nota.
- Primeiro, confira se o documento é uma nota fiscal brasileira (DANFE, NF-e, NFC-e ou
  NFS-e). Se não for (contrato, boleto, apostila, orçamento, foto qualquer etc.), devolva
  ehNotaFiscal = false e todos os demais campos null.
- FORNECEDOR é o EMITENTE da nota (bloco "IDENTIFICAÇÃO DO EMITENTE"): razão social,
  nome fantasia (se houver) e CNPJ.
- FATURADO é o DESTINATÁRIO da nota (bloco "DESTINATÁRIO/REMETENTE"): nome e CPF.
- CNPJ no formato 00.000.000/0000-00 e CPF no formato 000.000.000-00.
- numeroNotaFiscal é o número da NF-e como impresso (ex.: 000.084.682).
- dataEmissao no formato YYYY-MM-DD.
"""

INSTRUCAO_ITENS = BASE + """
Etapa: ITENS da nota (bloco DADOS DOS PRODUTOS/SERVIÇOS).
- Um item por linha da tabela, na ordem da nota. Se a descrição de um item continuar na
  linha de baixo, junte as linhas em um só item.
- descricao: a descrição do produto exatamente como está escrita, sem código, NCM ou CFOP.
- unidade: a unidade comercial (coluna UN/UNID.), ex.: UN, L, KG, CX, PC.
- quantidade: a coluna QUANT./QTD.
- valorUnitario: a coluna V. UNIT./VALOR UNITÁRIO.
- valorTotal: a coluna V. TOTAL/VALOR TOTAL do item (quantidade × valor unitário),
  e não o total da nota.
- Números como decimal com ponto (ex.: 1234.5). Atenção ao formato brasileiro impresso:
  "1.234,5000" é 1234.5 e "0,850" é 0.85.
"""

INSTRUCAO_FINANCEIRO = BASE + """
Etapa: FINANCEIRO da nota.
- valorTotal é o "VALOR TOTAL DA NOTA".
- Valores como número decimal, usando ponto como separador (ex.: 3086.75).
- As parcelas vêm do bloco FATURA/DUPLICATAS, na ordem dos vencimentos, numeradas a
  partir de 1. Se a nota não tiver esse bloco, devolva uma única parcela com
  valor = valorTotal e a data de vencimento que constar na nota (ou null).
- Datas de vencimento no formato YYYY-MM-DD.
- quantidadeParcelas deve ser igual ao tamanho da lista de parcelas.
"""


# ---------------------------------------------------------------------------
# Normalizacao
# ---------------------------------------------------------------------------


class EsquemaIdentificacaoGemini(EsquemaIdentificacao):
    ehNotaFiscal: bool = Field(
        exclude=True,
        description="true se o documento e uma nota fiscal brasileira (DANFE, NF-e, NFC-e, NFS-e)",
    )


MENSAGEM_NAO_E_NOTA = (
    "O arquivo enviado não é uma nota fiscal (DANFE). Envie o PDF de uma nota fiscal."
)


def _validar_documento(dados: EsquemaIdentificacaoGemini) -> str | None:
    return None if dados.ehNotaFiscal else MENSAGEM_NAO_E_NOTA


def _normalizar_identificacao(dados: EsquemaIdentificacao) -> EsquemaIdentificacao:
    dados.fornecedor.cnpj = formatar_cnpj(dados.fornecedor.cnpj)
    dados.faturado.cpf = formatar_cpf(dados.faturado.cpf)
    return dados


def _normalizar_itens(dados: EsquemaItens) -> EsquemaItens:
    itens = []
    for item in dados.itens:
        item.descricao = " ".join((item.descricao or "").split())
        if not item.descricao:
            continue
        item.unidade = (item.unidade or "").strip().upper() or None
        # Sem o total impresso, ele e o produto da quantidade pelo valor unitario.
        if item.valorTotal is None and item.quantidade is not None and item.valorUnitario is not None:
            item.valorTotal = round(item.quantidade * item.valorUnitario, 2)
        itens.append(item)
    dados.itens = itens
    return dados


def _normalizar_financeiro(dados: EsquemaFinanceiro) -> EsquemaFinanceiro:
    for numero, parcela in enumerate(dados.parcelas, start=1):
        parcela.numero = numero
    if len(dados.parcelas) == 1 and dados.parcelas[0].valor is None:
        dados.parcelas[0].valor = dados.valorTotal
    dados.quantidadeParcelas = len(dados.parcelas)
    return dados


def _verificar_financeiro(dados: EsquemaFinanceiro, contexto) -> tuple[list[str], list[str]]:
    itens = EsquemaItens.model_validate({"itens": contexto.get("itens", [])}).itens
    return verificar_financeiro(dados, contexto.get("dataEmissao"), itens)


# ---------------------------------------------------------------------------
# Definicao das etapas
# ---------------------------------------------------------------------------

ETAPAS: tuple[Etapa, ...] = (
    Etapa(
        id="identificacao",
        titulo="Identificação (fornecedor, faturado, número e emissão)",
        agente=AGENTE,
        esquema=lambda: EsquemaIdentificacaoGemini,
        instrucao=lambda: INSTRUCAO_IDENTIFICACAO,
        usa_pdf=True,
        pedido=lambda _: "Extraia a identificação desta nota fiscal.",
        verificar=lambda dados, _: verificar_identificacao(dados),
        normalizar=_normalizar_identificacao,
        validar_documento=_validar_documento,
    ),
    Etapa(
        id="itens",
        titulo="Itens (descrição, quantidade, valor unitário e total)",
        agente=AGENTE,
        esquema=lambda: EsquemaItens,
        instrucao=lambda: INSTRUCAO_ITENS,
        usa_pdf=True,
        pedido=lambda _: "Extraia os itens desta nota fiscal, com quantidade e valores.",
        verificar=lambda dados, _: verificar_itens(dados),
        normalizar=_normalizar_itens,
    ),
    Etapa(
        id="financeiro",
        titulo="Financeiro (parcelas e valor total)",
        agente=AGENTE,
        esquema=lambda: EsquemaFinanceiro,
        instrucao=lambda: INSTRUCAO_FINANCEIRO,
        usa_pdf=True,
        pedido=lambda _: "Extraia o valor total e as parcelas desta nota fiscal.",
        verificar=_verificar_financeiro,
        normalizar=_normalizar_financeiro,
    ),
)

ID_CONSOLIDACAO = "consolidacao_extracao"
TITULO_CONSOLIDACAO = "Consolidação da extração (verificação cruzada)"
