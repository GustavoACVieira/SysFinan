"""Verificacao das etapas do Agent1 (extracao).

Cada verificador devolve (problemas, avisos): problemas reprovam a etapa,
avisos so ficam registrados no relatorio.
"""

import re
from datetime import date

from models import (
    EsquemaFinanceiro,
    EsquemaIdentificacao,
    EsquemaItens,
    ItemNota,
    NotaExtraida,
)

from ..etapa import Resultado

TOLERANCIA_VALOR = 0.01
# O valor unitario impresso costuma vir arredondado; cada unidade pode carregar
# ate meio centavo de diferenca em quantidade x valor unitario.
TOLERANCIA_POR_UNIDADE = 0.005
RE_CNPJ = re.compile(r"^\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}$")
RE_CPF = re.compile(r"^\d{3}\.\d{3}\.\d{3}-\d{2}$")


# ---------------------------------------------------------------------------
# Utilitarios
# ---------------------------------------------------------------------------


def _digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)


def formatar_cnpj(valor: str | None) -> str | None:
    if valor and len(d := _digitos(valor)) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return valor


def formatar_cpf(valor: str | None) -> str | None:
    if valor and len(d := _digitos(valor)) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return valor


def _dv_cnpj_valido(cnpj: str) -> bool:
    d = [int(c) for c in _digitos(cnpj)]
    for tamanho in (12, 13):
        pesos = list(range(tamanho - 7, 1, -1)) + list(range(9, 1, -1))
        resto = sum(n * p for n, p in zip(d[:tamanho], pesos)) % 11
        if d[tamanho] != (0 if resto < 2 else 11 - resto):
            return False
    return True


def _dv_cpf_valido(cpf: str) -> bool:
    d = [int(c) for c in _digitos(cpf)]
    if len(set(d)) == 1:
        return False
    for tamanho in (9, 10):
        resto = sum(n * p for n, p in zip(d[:tamanho], range(tamanho + 1, 1, -1))) * 10 % 11
        if d[tamanho] != resto % 10:
            return False
    return True


def _data(valor: str | None) -> date | None:
    try:
        return date.fromisoformat(valor) if valor else None
    except ValueError:
        return None


def soma_itens(itens: list[ItemNota]) -> float | None:
    """Soma dos totais dos itens (None se algum item ficou sem total)."""
    totais = [i.valorTotal for i in itens]
    if not totais or None in totais:
        return None
    return round(sum(totais), 2)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Verificadores por etapa
# ---------------------------------------------------------------------------


def verificar_identificacao(dados: EsquemaIdentificacao) -> Resultado:
    problemas: list[str] = []
    avisos: list[str] = []
    fornecedor, faturado = dados.fornecedor, dados.faturado

    if not fornecedor.razaoSocial:
        problemas.append("Razão social do fornecedor (emitente) não foi extraída.")

    if not fornecedor.cnpj:
        problemas.append("CNPJ do fornecedor (emitente) não foi extraído.")
    elif not RE_CNPJ.match(fornecedor.cnpj):
        problemas.append(f"CNPJ do fornecedor fora do formato 00.000.000/0000-00: {fornecedor.cnpj}")
    elif not _dv_cnpj_valido(fornecedor.cnpj):
        # So aviso: notas de teste costumam usar CNPJs ficticios.
        avisos.append(f"Dígitos verificadores do CNPJ {fornecedor.cnpj} não conferem.")

    if not faturado.nomeCompleto:
        problemas.append("Nome do faturado (destinatário) não foi extraído.")

    if not faturado.cpf:
        avisos.append("Faturado sem CPF (o destinatário pode ser pessoa jurídica).")
    elif not RE_CPF.match(faturado.cpf):
        problemas.append(f"CPF do faturado fora do formato 000.000.000-00: {faturado.cpf}")
    elif not _dv_cpf_valido(faturado.cpf):
        avisos.append(f"Dígitos verificadores do CPF {faturado.cpf} não conferem.")

    if not dados.numeroNotaFiscal:
        problemas.append("Número da nota fiscal não foi extraído.")

    emissao = _data(dados.dataEmissao)
    if not dados.dataEmissao:
        problemas.append("Data de emissão não foi extraída.")
    elif emissao is None:
        problemas.append(f"Data de emissão fora do formato YYYY-MM-DD: {dados.dataEmissao}")
    elif emissao > date.today():
        avisos.append(f"Data de emissão no futuro: {dados.dataEmissao}")

    return problemas, avisos


def verificar_itens(dados: EsquemaItens) -> Resultado:
    problemas: list[str] = []
    avisos: list[str] = []
    if not dados.itens:
        return ["Nenhum item (produto/serviço) foi extraído da nota."], []

    for numero, item in enumerate(dados.itens, start=1):
        rotulo = f"Item {numero} ({item.descricao or 'sem descrição'})"
        if not item.descricao:
            problemas.append(f"Item {numero} sem descrição.")

        if item.quantidade is None:
            problemas.append(f"{rotulo} sem quantidade.")
        elif item.quantidade <= 0:
            problemas.append(f"{rotulo} com quantidade não positiva: {item.quantidade}")

        if item.valorUnitario is None:
            problemas.append(f"{rotulo} sem valor unitário.")
        elif item.valorUnitario < 0:
            problemas.append(f"{rotulo} com valor unitário negativo: {item.valorUnitario}")
        elif item.valorUnitario == 0:
            avisos.append(f"{rotulo} com valor unitário zero (bonificação?).")

        if item.valorTotal is None:
            problemas.append(f"{rotulo} sem valor total.")
        elif item.valorTotal < 0:
            problemas.append(f"{rotulo} com valor total negativo: {item.valorTotal}")
        elif item.quantidade and item.quantidade > 0 and item.valorUnitario is not None:
            calculado = round(item.quantidade * item.valorUnitario, 2)
            tolerancia = TOLERANCIA_VALOR + item.quantidade * TOLERANCIA_POR_UNIDADE
            if abs(calculado - item.valorTotal) > tolerancia:
                problemas.append(
                    f"{rotulo}: quantidade × valor unitário ({item.quantidade:g} × "
                    f"{item.valorUnitario:g} = {calculado:.2f}) não bate com o valor total "
                    f"do item ({item.valorTotal:.2f})."
                )

    return problemas, avisos


def verificar_financeiro(
    dados: EsquemaFinanceiro, data_emissao: str | None, itens: list[ItemNota] | None = None
) -> Resultado:
    problemas: list[str] = []
    avisos: list[str] = []

    if dados.valorTotal is None:
        problemas.append("Valor total da nota não foi extraído.")
    elif dados.valorTotal <= 0:
        problemas.append(f"Valor total da nota deve ser positivo: {dados.valorTotal}")

    if not dados.parcelas:
        problemas.append("Nenhuma parcela foi extraída.")

    emissao = _data(data_emissao)
    for parcela in dados.parcelas:
        rotulo = f"Parcela {parcela.numero}"
        if parcela.valor is None:
            problemas.append(f"{rotulo} sem valor.")
        elif parcela.valor <= 0:
            problemas.append(f"{rotulo} com valor não positivo: {parcela.valor}")

        if parcela.dataVencimento is None:
            avisos.append(f"{rotulo} sem data de vencimento na nota.")
        elif (vencimento := _data(parcela.dataVencimento)) is None:
            problemas.append(
                f"{rotulo} com vencimento fora do formato YYYY-MM-DD: {parcela.dataVencimento}"
            )
        elif emissao and vencimento < emissao:
            avisos.append(f"{rotulo} vence ({parcela.dataVencimento}) antes da emissão.")

    valores = [p.valor for p in dados.parcelas]
    if dados.valorTotal and valores and None not in valores:
        soma = round(sum(valores), 2)  # type: ignore[arg-type]
        if abs(soma - dados.valorTotal) > TOLERANCIA_VALOR:
            problemas.append(
                f"A soma das parcelas ({soma:.2f}) não bate com o valor total "
                f"({dados.valorTotal:.2f})."
            )

    # So aviso: frete, IPI, ICMS-ST, seguro e descontos entram no total da nota.
    if dados.valorTotal and itens and (soma := soma_itens(itens)) is not None:
        if abs(soma - dados.valorTotal) > TOLERANCIA_VALOR:
            avisos.append(
                f"A soma dos itens ({soma:.2f}) difere do valor total da nota "
                f"({dados.valorTotal:.2f}): diferença de {dados.valorTotal - soma:+.2f} "
                "(frete, impostos ou descontos)."
            )

    return problemas, avisos


def verificar_extracao(nota: NotaExtraida) -> Resultado:
    """Repete as verificacoes do Agent1 sobre a nota ja montada (sem a classificacao)."""
    problemas: list[str] = []
    for encontrados, _avisos in (
        verificar_identificacao(nota),
        verificar_itens(nota),
        verificar_financeiro(nota, nota.dataEmissao, nota.itens),
    ):
        problemas += encontrados

    if nota.quantidadeParcelas != len(nota.parcelas):
        problemas.append(
            f"quantidadeParcelas ({nota.quantidadeParcelas}) diferente do número de "
            f"parcelas ({len(nota.parcelas)})."
        )
    if [p.numero for p in nota.parcelas] != list(range(1, len(nota.parcelas) + 1)):
        problemas.append("Parcelas fora da sequência 1, 2, 3…")
    return problemas, []
