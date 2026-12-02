"""Etapa verificada: o formato comum das etapas do Agent1 e do Agent2.

Cada etapa e uma chamada ao Gemini com seu proprio esquema Pydantic. A etapa so e
aprovada quando passa na verificacao; se for reprovada, e refeita informando ao
modelo os motivos (ate TENTATIVAS_ETAPA vezes).
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from google.genai import types
from pydantic import BaseModel

from models import StatusEtapa, VerificacaoEtapa

from .gemini import ClienteGemini

logger = logging.getLogger(__name__)

TENTATIVAS_ETAPA = 2

# (problemas, avisos): problemas reprovam a etapa, avisos so ficam no relatorio.
Resultado = tuple[list[str], list[str]]
Contexto = dict[str, Any]


class DocumentoInvalido(Exception):
    """O PDF enviado nao e uma nota fiscal."""


@dataclass(frozen=True)
class Etapa:
    id: str
    titulo: str
    agente: str
    esquema: Callable[[], type[BaseModel]]
    instrucao: Callable[[], str]
    usa_pdf: bool
    pedido: Callable[[Contexto], str]
    verificar: Callable[[Any, Contexto], Resultado]
    normalizar: Callable[[Any], Any] = field(default=lambda dados: dados)
    # Motivo para interromper a extracao sem nova tentativa (ex.: nao e uma nota fiscal).
    validar_documento: Callable[[Any], str | None] | None = None
    pensamento: types.ThinkingLevel = types.ThinkingLevel.LOW


def ms(inicio: float) -> int:
    return round((time.perf_counter() - inicio) * 1000)


def nao_executada(id_etapa: str, titulo: str, agente: str) -> VerificacaoEtapa:
    return VerificacaoEtapa(
        etapa=id_etapa, titulo=titulo, agente=agente, status=StatusEtapa.NAO_EXECUTADA
    )


def executar_etapa(
    gemini: ClienteGemini,
    etapa: Etapa,
    contexto: Contexto,
    pdf: types.Part | None = None,
) -> VerificacaoEtapa:
    """Roda a etapa até ela ser aprovada na verificação ou acabarem as tentativas.

    Aprovada, os dados da etapa entram no contexto (as etapas seguintes os usam).
    """
    inicio = time.perf_counter()
    esquema = etapa.esquema()
    config = types.GenerateContentConfig(
        system_instruction=etapa.instrucao(),
        response_mime_type="application/json",
        response_schema=esquema,
        thinking_config=types.ThinkingConfig(thinking_level=etapa.pensamento),
    )
    problemas: list[str] = []
    avisos: list[str] = []
    modelo: str | None = None

    for tentativa in range(1, TENTATIVAS_ETAPA + 1):
        pedido = etapa.pedido(contexto)
        if problemas:
            pedido += (
                "\n\nATENÇÃO: a resposta anterior desta etapa foi reprovada na verificação "
                "pelos motivos abaixo. Revise com cuidado e corrija:\n"
                + "\n".join(f"- {p}" for p in problemas)
            )
        conteudo = [pdf, pedido] if etapa.usa_pdf and pdf is not None else [pedido]

        resposta, modelo = gemini.gerar(conteudo, config)
        dados = resposta.parsed
        if not isinstance(dados, esquema):
            problemas, avisos = ["O modelo não devolveu um JSON no esquema da etapa."], []
            logger.warning("Etapa %s, tentativa %d: resposta fora do esquema.", etapa.id, tentativa)
            continue
        if etapa.validar_documento and (motivo := etapa.validar_documento(dados)):
            raise DocumentoInvalido(motivo)

        dados = etapa.normalizar(dados)
        problemas, avisos = etapa.verificar(dados, contexto)
        if not problemas:
            contexto.update(dados.model_dump(mode="json"))
            return VerificacaoEtapa(
                etapa=etapa.id,
                titulo=etapa.titulo,
                agente=etapa.agente,
                status=StatusEtapa.CONCLUIDA,
                tentativas=tentativa,
                modelo=modelo,
                duracaoMs=ms(inicio),
                avisos=avisos,
            )
        logger.warning("Etapa %s reprovada na tentativa %d: %s", etapa.id, tentativa, problemas)

    return VerificacaoEtapa(
        etapa=etapa.id,
        titulo=etapa.titulo,
        agente=etapa.agente,
        status=StatusEtapa.FALHOU,
        tentativas=TENTATIVAS_ETAPA,
        modelo=modelo,
        duracaoMs=ms(inicio),
        problemas=problemas,
        avisos=avisos,
    )
