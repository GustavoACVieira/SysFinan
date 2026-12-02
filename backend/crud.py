"""Operacoes comuns aos cadastros: listar com busca e paginacao, obter, inativar e reativar."""

from typing import Literal, TypeVar

from fastapi import HTTPException, Query, Response
from sqlalchemy import Select, func, inspect, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from banco import Base
from tabelas import Status

Registro = TypeVar("Registro", bound=Base)
Direcao = Literal["asc", "desc"]

TAMANHO_MAXIMO = 100
# Cabecalho com o total de registros da consulta (todas as paginas).
CABECALHO_TOTAL = "X-Total-Count"


class Paginacao:
    """Dependencia das rotas de listagem: `pagina` e `tamanho` na query string.

    Sem `tamanho`, a rota devolve todos os registros (ex.: as opcoes dos selects do
    formulario de conta). Com ele, devolve so a pagina pedida e informa o total no
    cabecalho X-Total-Count.
    """

    def __init__(
        self,
        response: Response,
        pagina: int = Query(1, ge=1, description="Página pedida, a partir de 1"),
        tamanho: int | None = Query(
            None,
            ge=1,
            le=TAMANHO_MAXIMO,
            description=f"Registros por página (até {TAMANHO_MAXIMO}); sem ele, traz todos",
        ),
    ):
        self.response = response
        self.pagina = pagina
        self.tamanho = tamanho


def listar(
    sessao: Session,
    modelo: type[Registro],
    *,
    busca: str | None,
    campos_busca: list[InstrumentedAttribute],
    status: Status | None,
    ordem: InstrumentedAttribute,
    direcao: Direcao,
    filtros: list = (),
    consulta: Select | None = None,
    paginacao: Paginacao | None = None,
) -> list[Registro]:
    """Sem status informado traz so os ATIVOS (o "TODOS" da tela).

    A busca aceita mais de um termo: cada termo precisa aparecer em algum dos campos.
    `consulta` permite partir de um select com joins, para buscar em outra tabela.
    """
    consulta = (consulta if consulta is not None else select(modelo)).where(
        modelo.status == (status or Status.ATIVO), *filtros
    )
    for termo in (busca or "").split():
        consulta = consulta.where(or_(*(c.icontains(termo, autoescape=True) for c in campos_busca)))

    if paginacao and paginacao.tamanho:
        total = sessao.scalar(select(func.count()).select_from(consulta.order_by(None).subquery()))
        paginacao.response.headers[CABECALHO_TOTAL] = str(total)
        consulta = consulta.offset((paginacao.pagina - 1) * paginacao.tamanho).limit(
            paginacao.tamanho
        )

    # O id desempata a ordem: sem ele, registros com o mesmo valor podem trocar de pagina.
    chave = inspect(modelo).primary_key[0]
    if direcao == "desc":
        consulta = consulta.order_by(ordem.desc(), chave.desc())
    else:
        consulta = consulta.order_by(ordem, chave)
    return list(sessao.scalars(consulta))


def obter(sessao: Session, modelo: type[Registro], id_: int, nao_encontrado: str) -> Registro:
    registro = sessao.get(modelo, id_)
    if registro is None:
        raise HTTPException(status_code=404, detail=nao_encontrado)
    return registro


def definir_status(sessao: Session, registro: Registro, status: Status) -> Registro:
    """Cadastros nao sao excluidos: o DELETE inativa e o reativar volta para ATIVO."""
    registro.status = status
    sessao.commit()
    return registro
