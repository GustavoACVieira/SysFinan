"""Processamento da nota: Agent1 extrai, Agent2 classifica e a consolidacao confere o todo.

    PDF ──> Agent1 (identificacao, itens, financeiro) ──> NotaExtraida
                                                         │
                         Agent2 (classificacao) <────────┘
                                │
                  consolidacao final ──> NotaFiscalExtraida (JSON da API)
"""

import time
from pathlib import Path

from pydantic import ValidationError

import categorias
from models import NotaFiscalExtraida, ResultadoExtracao, StatusEtapa, VerificacaoEtapa

from .agent1 import Agent1
from .agent1.verificacao import verificar_extracao
from .agent2 import Agent2
from .agent2.verificacao import verificar_categorias, verificar_classificacao
from .etapa import ms, nao_executada

ID_CONSOLIDACAO = "consolidacao"
TITULO_CONSOLIDACAO = "Consolidação final (nota completa: extração + classificação)"
AGENTES = "Agent1 + Agent2"


def processar_nota(agent1: Agent1, agent2: Agent2, caminho: str | Path) -> ResultadoExtracao:
    extracao = agent1.extrair_dados(caminho)
    if extracao.nota is None:
        etapas = extracao.etapas + [
            agent2.nao_executado().etapa,
            nao_executada(ID_CONSOLIDACAO, TITULO_CONSOLIDACAO, AGENTES),
        ]
        return ResultadoExtracao(concluida=False, etapas=etapas)

    classificacao = agent2.classificar(extracao.nota)
    etapas = extracao.etapas + [classificacao.etapa]
    if not classificacao.concluida:
        etapas.append(nao_executada(ID_CONSOLIDACAO, TITULO_CONSOLIDACAO, AGENTES))
        return ResultadoExtracao(concluida=False, etapas=etapas)

    sugerida = classificacao.categoriaSugerida
    verificacao, nota = _consolidar(
        {**extracao.nota.model_dump(mode="json"), "tiposDespesa": classificacao.tiposDespesa},
        sugerida.nome if sugerida else None,
    )
    etapas.append(verificacao)
    if nota is None:
        return ResultadoExtracao(concluida=False, etapas=etapas)
    return ResultadoExtracao(concluida=True, etapas=etapas, dados=nota, categoriaCriada=sugerida)


def _consolidar(
    dados: dict, categoria_sugerida: str | None
) -> tuple[VerificacaoEtapa, NotaFiscalExtraida | None]:
    """Monta a nota completa e repete todas as verificacoes sobre ela."""
    inicio = time.perf_counter()
    validas = {c.nome for c in categorias.repositorio.ativas()}
    if categoria_sugerida:
        validas.add(categoria_sugerida)

    nota: NotaFiscalExtraida | None = None
    try:
        nota = NotaFiscalExtraida.model_validate(dados)
        problemas, _ = verificar_extracao(nota)
        problemas += verificar_classificacao(nota)[0]
        problemas += verificar_categorias(nota.tiposDespesa, validas)
    except ValidationError as erro:
        problemas = [f"JSON final fora do esquema: {e['loc']} — {e['msg']}" for e in erro.errors()]

    verificacao = VerificacaoEtapa(
        etapa=ID_CONSOLIDACAO,
        titulo=TITULO_CONSOLIDACAO,
        agente=AGENTES,
        status=StatusEtapa.FALHOU if problemas else StatusEtapa.CONCLUIDA,
        tentativas=1,
        duracaoMs=ms(inicio),
        problemas=problemas,
    )
    return verificacao, (None if problemas else nota)
