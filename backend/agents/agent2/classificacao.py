"""Agent2 — classifica a despesa da nota a partir do que o Agent1 extraiu.

Nao le o PDF: recebe a NotaExtraida (fornecedor e itens) e escolhe entre as
categorias de despesa ativas no banco. Como excecao, pode sugerir uma categoria
nova, que so e criada quando a nota e lancada.
"""

import logging
from dataclasses import dataclass, field

from models import Categoria, NotaExtraida, StatusEtapa, VerificacaoEtapa

from ..etapa import Contexto, executar_etapa, nao_executada
from ..gemini import ClienteGemini
from .etapas import AGENTE, ETAPA_CLASSIFICACAO

logger = logging.getLogger(__name__)


@dataclass
class ResultadoAgent2:
    etapa: VerificacaoEtapa
    tiposDespesa: list[str] = field(default_factory=list)
    categoriaSugerida: Categoria | None = None

    @property
    def concluida(self) -> bool:
        return self.etapa.status is StatusEtapa.CONCLUIDA


class Agent2:
    """Agent responsável pela classificação da despesa via Gemini."""

    nome = AGENTE

    def __init__(self, gemini: ClienteGemini):
        self.gemini = gemini

    @staticmethod
    def nao_executado() -> ResultadoAgent2:
        """Relatório do Agent2 quando a extração não chegou até ele."""
        etapa = ETAPA_CLASSIFICACAO
        return ResultadoAgent2(etapa=nao_executada(etapa.id, etapa.titulo, AGENTE))

    def classificar(self, nota: NotaExtraida) -> ResultadoAgent2:
        contexto: Contexto = nota.model_dump(mode="json")
        verificacao = executar_etapa(self.gemini, ETAPA_CLASSIFICACAO, contexto)
        if verificacao.status is not StatusEtapa.CONCLUIDA:
            return ResultadoAgent2(etapa=verificacao)

        # A categoria nova so e sugerida aqui; ela e criada no banco ao lancar a nota.
        sugerida = None
        if proposta := contexto.get("novaCategoria"):
            sugerida = Categoria(
                nome=proposta["nome"],
                descricao=proposta["descricao"],
                padrao=False,
                ativa=True,
                notaOrigem=nota.numeroNotaFiscal,
            )
            logger.info("Categoria sugerida pelo agent: %s", sugerida.nome)
        return ResultadoAgent2(
            etapa=verificacao,
            tiposDespesa=list(contexto["tiposDespesa"]),
            categoriaSugerida=sugerida,
        )
