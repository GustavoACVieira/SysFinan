"""API de extração de dados de nota fiscal (1ª etapa)."""

import os
import subprocess
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from google.genai import errors as genai_errors
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

load_dotenv(Path(__file__).with_name(".env"))

import categorias  # noqa: E402
import classificacoes  # noqa: E402
import contas  # noqa: E402
import crud  # noqa: E402
import erros  # noqa: E402
import lancamento  # noqa: E402
import pessoas  # noqa: E402
from agents.agent1 import Agent1  # noqa: E402
from agents.agent2 import Agent2  # noqa: E402
from agents.agent3.Agent3 import Agent3  # noqa: E402
from agents.etapa import DocumentoInvalido  # noqa: E402
from agents.gemini import (  # noqa: E402
    ChaveInvalida,
    ClienteGemini,
    VerificacaoIndisponivel,
    chave_recusada,
)
from agents.pipeline import processar_nota  # noqa: E402
from banco import criar_tabelas, obter_sessao  # noqa: E402
from models import Categoria, RespostaRAG, ResultadoExtracao, SituacaoCategoria  # noqa: E402
from seguranca import Credenciais, Sessao, autenticar, encerrar, exigir_login  # noqa: E402

TAMANHO_MAXIMO = 20 * 1024 * 1024  # limite de PDF enviado inline ao Gemini

@asynccontextmanager
async def ciclo_de_vida(_: FastAPI) -> AsyncIterator[None]:
    criar_tabelas()
    yield


app = FastAPI(
    title="SysFinan — Extração de Nota Fiscal", version="0.1.0", lifespan=ciclo_de_vida
)

# No Render, FRONTEND_URL recebe a URL publica do front.
ORIGENS_PERMITIDAS = [
    origem.strip().rstrip("/")
    for origem in os.getenv(
        "FRONTEND_URL", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origem.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENS_PERMITIDAS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
    # O front le o total da listagem paginada (crud.Paginacao) neste cabecalho.
    expose_headers=[crud.CABECALHO_TOTAL],
)

app.add_exception_handler(RequestValidationError, erros.tratar_validacao)

app.include_router(pessoas.router)
app.include_router(classificacoes.router)
app.include_router(lancamento.router)
app.include_router(contas.router)

# Uma chave (em memoria) e uma cadeia de modelos para o Agent1 e o Agent2.
gemini = ClienteGemini()
agent1 = Agent1(gemini)  # extrai os dados do PDF
agent2 = Agent2(gemini)  # classifica a despesa
agent3 = Agent3(gemini)  # consultas RAG (mesma chave e cadeia de modelos)
_chave_verificada_em: str | None = None


class NovaChaveApi(BaseModel):
    chave: str


class StatusChaveApi(BaseModel):
    informada: bool
    mascara: str | None = None
    verificadaEm: str | None = None


class PerguntaRAG(BaseModel):
    pergunta: str = Field(min_length=1, max_length=2000)
    modo: Literal["simples", "embeddings", "comparar"] = "simples"

    @field_validator("pergunta")
    @classmethod
    def _pergunta_nao_vazia(cls, pergunta: str) -> str:
        pergunta = pergunta.strip()
        if not pergunta:
            raise ValueError("Informe uma pergunta para consultar.")
        return pergunta


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class Versao(BaseModel):
    commit: str
    alterado: bool = False


def _git(*argumentos: str) -> str:
    try:
        resultado = subprocess.run(
            ["git", *argumentos],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return resultado.stdout.strip() if resultado.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


@app.get("/versao", response_model=Versao)
def versao() -> Versao:
    """Commit em execucao (no Render, o do deploy), para saber se o ambiente esta atualizado."""
    commit = os.getenv("RENDER_GIT_COMMIT")
    if commit:
        return Versao(commit=commit[:7])
    return Versao(
        commit=_git("rev-parse", "HEAD")[:7] or "desconhecida",
        alterado=_git("status", "--porcelain") != "",
    )


def status_chave() -> StatusChaveApi:
    chave = gemini.api_key
    if not chave:
        return StatusChaveApi(informada=False)
    return StatusChaveApi(
        informada=True, mascara=f"••••{chave[-4:]}", verificadaEm=_chave_verificada_em
    )


@app.post("/login", response_model=Sessao)
def login(credenciais: Credenciais) -> Sessao:
    return autenticar(credenciais)


@app.post("/logout", status_code=204)
def logout(token: str = Depends(exigir_login)) -> None:
    encerrar(token)


@app.post("/sessao/renovar", status_code=204, dependencies=[Depends(exigir_login)])
def renovar_sessao() -> None:
    """O front chama enquanto o usuario mexe na tela sem fazer requisicoes (exigir_login renova)."""


@app.get("/chave-api", response_model=StatusChaveApi, dependencies=[Depends(exigir_login)])
def obter_chave_api() -> StatusChaveApi:
    return status_chave()


@app.put("/chave-api", response_model=StatusChaveApi, dependencies=[Depends(exigir_login)])
def salvar_chave_api(nova: NovaChaveApi) -> StatusChaveApi:
    global _chave_verificada_em
    chave = nova.chave.strip()
    if not chave:
        raise HTTPException(status_code=400, detail="Informe a chave da API.")
    try:
        ClienteGemini.verificar_api_key(chave)
    except ChaveInvalida as erro:
        raise HTTPException(status_code=400, detail=str(erro)) from erro
    except VerificacaoIndisponivel as erro:
        raise HTTPException(status_code=503, detail=str(erro)) from erro

    # Fica so em memoria: nao e gravada em disco e se perde quando o servidor reinicia.
    gemini.definir_api_key(chave)
    _chave_verificada_em = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return status_chave()


@app.delete("/chave-api", response_model=StatusChaveApi, dependencies=[Depends(exigir_login)])
def remover_chave_api() -> StatusChaveApi:
    global _chave_verificada_em
    gemini.definir_api_key(None)
    _chave_verificada_em = None
    return status_chave()


@app.get("/categorias", response_model=list[Categoria], dependencies=[Depends(exigir_login)])
def listar_categorias() -> list[Categoria]:
    return categorias.repositorio.listar()


@app.put(
    "/categorias/situacao", response_model=Categoria, dependencies=[Depends(exigir_login)]
)
def alterar_situacao_categoria(situacao: SituacaoCategoria) -> Categoria:
    try:
        return categorias.repositorio.definir_ativa(situacao.nome, situacao.ativa)
    except KeyError as erro:
        raise HTTPException(status_code=404, detail="Categoria não encontrada.") from erro


@app.post(
    "/extrair", response_model=ResultadoExtracao, dependencies=[Depends(exigir_login)]
)
async def extrair(arquivo: UploadFile = File(...)) -> ResultadoExtracao:
    """Recebe o PDF da nota: o Agent1 extrai os dados e o Agent2 classifica a despesa."""
    if not gemini.api_key_informada:
        raise HTTPException(
            status_code=400, detail="Informe a chave da API do Gemini antes de extrair."
        )
    if arquivo.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Envie um arquivo PDF.")

    conteudo = await arquivo.read()
    if len(conteudo) > TAMANHO_MAXIMO:
        raise HTTPException(status_code=413, detail="O PDF deve ter no máximo 20 MB.")
    # O content_type vem do navegador; os primeiros bytes dizem se e mesmo um PDF.
    if not conteudo.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="O arquivo não é um PDF válido.")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temporario:
        temporario.write(conteudo)
        caminho = Path(temporario.name)

    try:
        # A chamada ao Gemini é bloqueante: roda fora do event loop.
        return await run_in_threadpool(processar_nota, agent1, agent2, caminho)
    except DocumentoInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except RuntimeError as erro:
        raise HTTPException(status_code=500, detail=str(erro)) from erro
    except genai_errors.ClientError as erro:
        if chave_recusada(erro):
            detalhe = "Chave do Gemini inválida ou sem permissão. Verifique a chave cadastrada."
        elif erro.code == 429:
            detalhe = (
                "Cota da API do Gemini esgotada em todos os modelos. Aguarde a renovação "
                "(por minuto e por dia no plano gratuito) ou use uma chave com faturamento."
            )
        else:
            detalhe = f"Requisição recusada pelo Gemini: {erro.message}"
        raise HTTPException(status_code=502, detail=detalhe) from erro
    except genai_errors.ServerError as erro:
        raise HTTPException(
            status_code=503, detail="Gemini indisponível no momento. Tente novamente."
        ) from erro
    except httpx.TimeoutException as erro:
        raise HTTPException(
            status_code=504, detail="Nenhum modelo do Gemini respondeu a tempo. Tente novamente."
        ) from erro
    except Exception as erro:
        raise HTTPException(
            status_code=502, detail=f"Falha ao extrair os dados: {erro}"
        ) from erro
    finally:
        caminho.unlink(missing_ok=True)


@app.post(
    "/rag/consultar",
    response_model=RespostaRAG,
    dependencies=[Depends(exigir_login)],
)
def consultar_rag(
    pergunta: PerguntaRAG, sessao: Session = Depends(obter_sessao)
) -> RespostaRAG:
    """Consulta notas por palavras-chave, embeddings ou compara as duas buscas."""
    # Os dois modos usam o Gemini (entender a pergunta e redigir a resposta).
    if not gemini.api_key_informada:
        raise HTTPException(
            status_code=400, detail="Informe a chave da API do Gemini antes de consultar."
        )
    try:
        return agent3.run_query(pergunta.pergunta, sessao, pergunta.modo)
    except genai_errors.ClientError as erro:
        if chave_recusada(erro):
            detalhe = "Chave do Gemini inválida ou sem permissão. Verifique a chave cadastrada."
        elif erro.code == 429:
            detalhe = "Cota da API do Gemini esgotada. Aguarde a renovação ou use outra chave."
        else:
            detalhe = f"Requisição recusada pelo Gemini: {erro.message}"
        raise HTTPException(status_code=502, detail=detalhe) from erro
    except genai_errors.ServerError as erro:
        raise HTTPException(
            status_code=503, detail="Gemini indisponível no momento. Tente novamente."
        ) from erro
    except httpx.TimeoutException as erro:
        raise HTTPException(
            status_code=504, detail="O Gemini não respondeu a tempo. Tente novamente."
        ) from erro
    except RuntimeError as erro:
        raise HTTPException(status_code=502, detail=str(erro)) from erro
