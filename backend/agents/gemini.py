"""Cliente Gemini compartilhado pelos agents: chave da API e cadeia de modelos.

A chave nao vem do ambiente: e informada pela tela e fica so em memoria. Uma unica
instancia (criada no main.py) atende o Agent1 e o Agent2, entao a chave e a reserva
fixada valem para os dois.
"""

import logging
import os
import time

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger(__name__)

# Do preferido para os reservas; cai para o proximo quando um esta sobrecarregado.
# Os Flash-Lite respondem bem mais rapido; o 3.5-flash fica como ultimo recurso.
MODELOS_PADRAO = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash")
TENTATIVAS_HTTP = 1
TIMEOUT_MS = 90_000
# Depois que um reserva atende, as chamadas seguintes comecam por ele durante este tempo.
FIXAR_RESERVA_POR_S = 300
# O 429 fica de fora: a cota e por modelo, entao passamos direto ao proximo.
STATUS_REPETIVEIS = [408, 500, 502, 503, 504]
COTA_ESGOTADA = 429
TIMEOUT_VERIFICACAO_MS = 15_000


class ChaveInvalida(Exception):
    """O Google recusou a chave da API."""


class VerificacaoIndisponivel(Exception):
    """Nao foi possivel falar com o Google para conferir a chave."""


def chave_recusada(erro: genai_errors.APIError) -> bool:
    # Chave invalida tambem volta como 400 ("API key not valid"), nao so 401/403.
    return erro.code in (401, 403) or (erro.code == 400 and "API key" in (erro.message or ""))


class ClienteGemini:
    """Guarda a chave em memoria e percorre a cadeia de modelos a cada chamada."""

    def __init__(self, api_key: str | None = None, modelo: str | None = None):
        self._api_key = api_key
        self._modelos = self._montar_cadeia(modelo or os.getenv("GEMINI_MODEL"))
        self._client: genai.Client | None = None
        self._reserva_fixada: str | None = None
        self._reserva_ate = 0.0

    @staticmethod
    def _montar_cadeia(preferido: str | None) -> tuple[str, ...]:
        """Modelo(s) de GEMINI_MODEL na frente, seguidos dos demais como reserva."""
        if not preferido:
            return MODELOS_PADRAO
        escolhidos = [m.strip() for m in preferido.split(",") if m.strip()]
        reservas = [m for m in MODELOS_PADRAO if m not in escolhidos]
        return tuple(escolhidos + reservas)

    # -----------------------------------------------------------------------
    # Chave da API
    # -----------------------------------------------------------------------

    @property
    def api_key_informada(self) -> bool:
        return bool(self._api_key)

    @property
    def api_key(self) -> str | None:
        return self._api_key

    def definir_api_key(self, api_key: str | None) -> None:
        self._api_key = api_key or None
        self._client = None

    @staticmethod
    def verificar_api_key(chave: str) -> None:
        """Confere a chave no Google listando modelos (nao gera texto nem gasta cota)."""
        client = genai.Client(
            api_key=chave,
            http_options=types.HttpOptions(
                timeout=TIMEOUT_VERIFICACAO_MS,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        try:
            next(iter(client.models.list(config={"page_size": 1})), None)
        except genai_errors.APIError as erro:
            if chave_recusada(erro):
                raise ChaveInvalida(
                    "Chave inválida: o Google recusou esta chave. Confira se ela foi copiada inteira."
                ) from erro
            if erro.code == COTA_ESGOTADA:
                return  # a chave autenticou; so a cota que acabou
            raise VerificacaoIndisponivel(
                "Não foi possível verificar a chave agora (Gemini indisponível). Tente novamente."
            ) from erro
        except httpx.HTTPError as erro:
            raise VerificacaoIndisponivel(
                "Não foi possível verificar a chave agora (sem resposta do Google). Tente novamente."
            ) from erro

    def _obter_client(self) -> genai.Client:
        if self._client is None:
            if not self._api_key:
                raise RuntimeError(
                    "Chave da API do Gemini não informada. Cadastre-a na tela de configuração."
                )
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    timeout=TIMEOUT_MS,
                    retry_options=types.HttpRetryOptions(
                        attempts=TENTATIVAS_HTTP, http_status_codes=STATUS_REPETIVEIS
                    ),
                ),
            )
        return self._client

    # -----------------------------------------------------------------------
    # Geracao com cadeia de modelos
    # -----------------------------------------------------------------------

    def _ordem_modelos(self) -> tuple[str, ...]:
        reserva = self._reserva_fixada
        if reserva is None or time.monotonic() > self._reserva_ate:
            return self._modelos
        inicio = self._modelos.index(reserva)
        return self._modelos[inicio:] + self._modelos[:inicio]

    def gerar(
        self, conteudo: list, config: types.GenerateContentConfig
    ) -> tuple[types.GenerateContentResponse, str]:
        """Percorre a cadeia de modelos ate um responder; devolve a resposta e o modelo.

        Troca de modelo em 5xx, 429 e timeout. Erros de chave ou de requisicao
        invalida sobem direto, porque trocar de modelo nao resolveria.
        """
        client = self._obter_client()
        ultimo_erro: Exception | None = None

        for modelo in self._ordem_modelos():
            try:
                resposta = client.models.generate_content(
                    model=modelo, contents=conteudo, config=config
                )
            except genai_errors.APIError as erro:
                if not isinstance(erro, genai_errors.ServerError) and erro.code != COTA_ESGOTADA:
                    raise
                logger.warning("Modelo %s indisponivel (%s); tentando o proximo.", modelo, erro.code)
                ultimo_erro = erro
                continue
            except httpx.TimeoutException as erro:
                logger.warning("Modelo %s nao respondeu a tempo; tentando o proximo.", modelo)
                ultimo_erro = erro
                continue

            if modelo == self._modelos[0]:
                self._reserva_fixada = None
            else:
                logger.info("Chamada atendida pelo modelo reserva %s; fixando-o.", modelo)
                self._reserva_fixada = modelo
                self._reserva_ate = time.monotonic() + FIXAR_RESERVA_POR_S
            return resposta, modelo

        raise ultimo_erro  # type: ignore[misc]

    # -----------------------------------------------------------------------
    # Embeddings
    # -----------------------------------------------------------------------

    def embeddings(
        self,
        modelo: str,
        textos: list[str],
        tarefa: str,
        dimensoes: int | None = None,
    ) -> list[list[float]]:
        """Vetores dos textos (mesma ordem). `tarefa`: RETRIEVAL_QUERY ou RETRIEVAL_DOCUMENT.

        Nao percorre a cadeia de modelos: embeddings tem modelo proprio e os vetores
        guardados no banco so servem se vierem sempre do mesmo modelo.
        """
        resposta = self._obter_client().models.embed_content(
            model=modelo,
            contents=textos,
            config=types.EmbedContentConfig(task_type=tarefa, output_dimensionality=dimensoes),
        )
        vetores = resposta.embeddings
        if vetores is None or len(vetores) != len(textos):
            raise RuntimeError("O Gemini não devolveu embeddings para todos os textos.")
        saida: list[list[float]] = []
        for vetor in vetores:
            if not vetor.values:
                raise RuntimeError("O Gemini devolveu um embedding vazio.")
            saida.append([float(v) for v in vetor.values])
        return saida
