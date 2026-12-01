"""Agent1 — le o PDF da nota fiscal e devolve os dados estruturados (sem classificar).

A extracao e feita em etapas (ver etapas.py). O agent so avanca para a proxima
quando a atual e aprovada pela verificacao; no fim, a consolidacao verifica a
extracao completa. A classificacao da despesa e feita depois, pelo Agent2.
"""

import io
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from google.genai import types
from pydantic import ValidationError
from pypdf import PdfReader

from models import NotaExtraida, StatusEtapa, VerificacaoEtapa

from ..etapa import Contexto, DocumentoInvalido, executar_etapa, ms, nao_executada
from ..gemini import ClienteGemini
from .etapas import AGENTE, ETAPAS, ID_CONSOLIDACAO, MENSAGEM_NAO_E_NOTA, TITULO_CONSOLIDACAO
from .verificacao import verificar_extracao

# Termos que toda DANFE / nota fiscal traz impressos (comparados sem acento).
MARCADORES_NOTA = ("DANFE", "NOTA FISCAL", "NF-E", "NFS-E", "NFC-E", "CHAVE DE ACESSO")
TEXTO_MINIMO = 40


def parece_nota_fiscal(conteudo: bytes) -> bool | None:
    """Confere o texto embutido das 2 primeiras paginas, sem chamar o Gemini.

    Devolve None quando o PDF nao tem texto (escaneado) ou nao pode ser lido:
    nesse caso quem decide e a etapa de identificacao.
    """
    try:
        paginas = PdfReader(io.BytesIO(conteudo)).pages[:2]
        texto = " ".join(pagina.extract_text() or "" for pagina in paginas)
    except Exception:
        return None
    if len(texto.strip()) < TEXTO_MINIMO:
        return None
    normalizado = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()
    return any(marcador in normalizado for marcador in MARCADORES_NOTA)


@dataclass
class ResultadoAgent1:
    etapas: list[VerificacaoEtapa] = field(default_factory=list)
    nota: NotaExtraida | None = None

    @property
    def concluida(self) -> bool:
        return self.nota is not None


class Agent1:
    """Agent responsável pela extração dos dados da nota fiscal via Gemini."""

    nome = AGENTE

    def __init__(self, gemini: ClienteGemini):
        self.gemini = gemini

    def extrair_dados(self, caminho_arquivo: str | Path) -> ResultadoAgent1:
        """Lê o PDF da nota fiscal e devolve os dados extraídos com o relatório das etapas."""
        conteudo = Path(caminho_arquivo).read_bytes()
        if parece_nota_fiscal(conteudo) is False:
            raise DocumentoInvalido(MENSAGEM_NAO_E_NOTA)
        pdf = types.Part.from_bytes(data=conteudo, mime_type="application/pdf")
        contexto: Contexto = {}
        resultado = ResultadoAgent1()

        for indice, etapa in enumerate(ETAPAS):
            verificacao = executar_etapa(self.gemini, etapa, contexto, pdf)
            resultado.etapas.append(verificacao)
            if verificacao.status is not StatusEtapa.CONCLUIDA:
                resultado.etapas += [
                    nao_executada(e.id, e.titulo, AGENTE) for e in ETAPAS[indice + 1 :]
                ]
                resultado.etapas.append(nao_executada(ID_CONSOLIDACAO, TITULO_CONSOLIDACAO, AGENTE))
                return resultado

        verificacao, nota = self._consolidar(contexto)
        resultado.etapas.append(verificacao)
        resultado.nota = nota if verificacao.status is StatusEtapa.CONCLUIDA else None
        return resultado

    @staticmethod
    def _consolidar(contexto: Contexto) -> tuple[VerificacaoEtapa, NotaExtraida | None]:
        """Monta a nota com o que as etapas aprovaram e verifica o conjunto."""
        inicio = time.perf_counter()
        nota: NotaExtraida | None = None
        try:
            nota = NotaExtraida.model_validate(contexto)
            problemas, _ = verificar_extracao(nota)
        except ValidationError as erro:
            problemas = [f"JSON fora do esquema: {e['loc']} — {e['msg']}" for e in erro.errors()]

        return (
            VerificacaoEtapa(
                etapa=ID_CONSOLIDACAO,
                titulo=TITULO_CONSOLIDACAO,
                agente=AGENTE,
                status=StatusEtapa.FALHOU if problemas else StatusEtapa.CONCLUIDA,
                tentativas=1,
                duracaoMs=ms(inicio),
                problemas=problemas,
            ),
            nota,
        )
