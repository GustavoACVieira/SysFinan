"""Consultas RAG sobre as contas a pagar ativas do SysFinan."""

import hashlib
import logging
import math
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from threading import RLock

from google import genai
from google.genai import types
from sqlalchemy import JSON, ForeignKey, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column, selectinload

from banco import Base
from models import FonteRAG, RespostaRAG, ResultadoRAG
from tabelas import MovimentoContas, Status, TipoMovimento

logger = logging.getLogger(__name__)

MODELO_EMBEDDING = "gemini-embedding-001"
TAMANHO_LOTE_NOTAS = 20
LIMITE_RESULTADOS = 20
LIMITE_FONTES = LIMITE_RESULTADOS
LIMIAR_SIMILARIDADE = 0.35
TIMEOUT_MS = 90_000
STATUS_REPETIVEIS = [408, 500, 502, 503, 504]
STOP_WORDS = {
    "a", "as", "ao", "aos", "com", "da", "das", "de", "do", "dos", "e", "em",
    "foi", "ja", "mais", "me", "na", "nas", "no", "nos", "o", "os", "para",
    "por", "qual", "quais", "quanto", "que", "se", "um", "uma", "valor",
    "valores", "gastei", "gasto", "gastar", "compra", "compras", "nota", "notas",
    "fiscal", "fiscais", "conta", "contas", "despesa", "despesas", "fornecedor",
    "fornecedores", "total",
    "quantos", "quantas", "quantidade", "quantidades",
    "registram", "registrar", "registrou", "registra", "registraram", "registrado",
    "mencionam", "menciona", "comprado", "comprados", "comprada", "compradas",
    "comprar", "comprou", "compraram", "ainda", "quem", "sao",
}
TERMOS_ITEMIZADOS = {
    "quantidade", "quantos", "quantas", "litro", "unidade", "unitario", "preco"
}


class VetorNota(Base):
    __tablename__ = "RAG_VETORES_NOTAS"

    idMovimentoContas: Mapped[int] = mapped_column(
        ForeignKey("T001_MOVIMENTOCONTAS.idMovimentoContas"), primary_key=True
    )
    hashConteudo: Mapped[str] = mapped_column(String(64), nullable=False)
    modeloEmbedding: Mapped[str] = mapped_column(String(100), nullable=False)
    vetor: Mapped[list[float]] = mapped_column(JSON, nullable=False)


@dataclass(frozen=True)
class _Documento:
    conta: MovimentoContas
    texto: str
    texto_embedding: str
    hash_texto: str


@dataclass(frozen=True)
class _DocumentoRecuperado:
    documento: _Documento
    relevancia: float
    palavras: tuple[str, ...] = ()


class Agent3:
    """Recupera notas por palavras-chave ou embeddings e calcula resultados verificáveis."""

    def __init__(self):
        self._lock = RLock()

    @staticmethod
    def _texto_nota(conta: MovimentoContas) -> str:
        fornecedor = conta.fornecedorCliente.razaoSocial
        faturado = conta.faturado.razaoSocial
        classificacoes = ", ".join(c.descricao for c in conta.classificacoes) or "Não informada"
        parcelas = "; ".join(
            f"{p.identificacao}: vencimento {p.dataVencimento}, R$ {p.valorParcela:.2f}"
            for p in conta.parcelas
        ) or "Não informadas"
        return (
            f"Conta ID: {conta.idMovimentoContas}\n"
            f"Nota fiscal: {conta.numeroNotaFiscal or 'Não informada'}\n"
            f"Data de emissão: {conta.dataEmissao}\n"
            f"Fornecedor: {fornecedor}\n"
            f"Faturado: {faturado}\n"
            f"Valor total: R$ {conta.valorTotal:.2f}\n"
            f"Descrição dos produtos/serviços: {conta.descricao or 'Não informada'}\n"
            f"Classificações: {classificacoes}\n"
            f"Parcelas: {parcelas}"
        )

    @staticmethod
    def _texto_embedding(conta: MovimentoContas) -> str:
        classificacoes = ", ".join(c.descricao for c in conta.classificacoes)
        return (
            f"Produtos e serviços: {conta.descricao or 'Não informados'}\n"
            f"Classificação financeira: {classificacoes or 'Não informada'}\n"
            f"Fornecedor: {conta.fornecedorCliente.razaoSocial}"
        )

    @staticmethod
    def _criar_embeddings(
        cliente: genai.Client, textos: list[str], tarefa: str
    ) -> list[list[float]]:
        resposta = cliente.models.embed_content(
            model=MODELO_EMBEDDING,
            contents=textos,
            config=types.EmbedContentConfig(task_type=tarefa),
        )
        embeddings = resposta.embeddings
        if embeddings is None or len(embeddings) != len(textos):
            raise RuntimeError("O Gemini não devolveu embeddings para todos os textos.")

        vetores: list[list[float]] = []
        for embedding in embeddings:
            if not embedding.values:
                raise RuntimeError("O Gemini devolveu um embedding vazio.")
            vetores.append([float(valor) for valor in embedding.values])
        return vetores

    @staticmethod
    def _similaridade_cosseno(primeiro: list[float], segundo: list[float]) -> float:
        if len(primeiro) != len(segundo):
            raise RuntimeError("Os embeddings possuem dimensões incompatíveis.")
        norma_primeiro = math.sqrt(sum(valor * valor for valor in primeiro))
        norma_segundo = math.sqrt(sum(valor * valor for valor in segundo))
        if not norma_primeiro or not norma_segundo:
            return 0.0
        produto = sum(a * b for a, b in zip(primeiro, segundo, strict=True))
        return produto / (norma_primeiro * norma_segundo)

    def _iterar_documentos(self, sessao: Session) -> Iterator[list[_Documento]]:
        ultimo_id = 0
        while True:
            contas = list(
                sessao.scalars(
                    select(MovimentoContas)
                    .where(
                        MovimentoContas.status == Status.ATIVO,
                        MovimentoContas.tipo == TipoMovimento.APAGAR,
                        MovimentoContas.idMovimentoContas > ultimo_id,
                    )
                    .options(
                        selectinload(MovimentoContas.fornecedorCliente),
                        selectinload(MovimentoContas.faturado),
                        selectinload(MovimentoContas.classificacoes),
                        selectinload(MovimentoContas.parcelas),
                    )
                    .order_by(MovimentoContas.idMovimentoContas)
                    .limit(TAMANHO_LOTE_NOTAS)
                )
            )
            if not contas:
                return

            documentos: list[_Documento] = []
            for conta in contas:
                texto = self._texto_nota(conta)
                texto_embedding = self._texto_embedding(conta)
                hash_texto = hashlib.sha256(
                    texto_embedding.encode("utf-8")
                ).hexdigest()
                documentos.append(
                    _Documento(conta, texto, texto_embedding, hash_texto)
                )
            yield documentos
            ultimo_id = contas[-1].idMovimentoContas

    @staticmethod
    def _tokens(texto: str) -> list[str]:
        normalizado = unicodedata.normalize("NFKD", texto)
        sem_acentos = "".join(
            caractere for caractere in normalizado if not unicodedata.combining(caractere)
        ).lower()
        tokens = re.findall(r"[a-z0-9]+", sem_acentos)
        return [Agent3._singularizar(token) for token in tokens]

    @staticmethod
    def _singularizar(token: str) -> str:
        if token == "quais":
            return "qual"
        if token == "itens":
            return "item"
        if token in {"quantos", "quantas"}:
            return token
        if token.endswith("ais") and len(token) > 5:
            return token[:-3] + "al"
        if token.endswith("oes") and len(token) > 5:
            return token[:-3] + "ao"
        if token.endswith("ores") and len(token) > 5:
            return token[:-2]
        if token.endswith("s") and len(token) > 4:
            return token[:-1]
        return token

    @classmethod
    def _termos_chave(cls, pergunta: str) -> list[str]:
        return list(
            dict.fromkeys(
                token
                for token in cls._tokens(pergunta)
                if token not in STOP_WORDS and len(token) > 2
            )
        )

    @classmethod
    def _intencao(cls, pergunta: str) -> str:
        tokens = set(cls._tokens(pergunta))
        if tokens & {"conta", "pagar"} and tokens & {
            "aberto", "aberta", "pendente", "pendentes", "vencida", "vencidas"
        }:
            return "situacao_pagamento"
        if tokens & {"fornecedor", "quem"}:
            if tokens & {"maior", "mais", "alto", "altos"}:
                return "maiores_fornecedores"
            return "fornecedores"
        if tokens & {"quantos", "quantas", "quantidade", "litro", "unidade"}:
            return "quantidade"
        if tokens & {"item", "produto"}:
            return "itens"
        if tokens & {"quanto", "valor", "gastei", "gasto", "preco", "total"}:
            return "total"
        return "registros"

    def _retrieve_keywords(
        self, query: str, sessao: Session
    ) -> list[_DocumentoRecuperado]:
        termos = self._termos_chave(query)
        if not termos:
            return []

        encontrados: list[_DocumentoRecuperado] = []
        for documentos in self._iterar_documentos(sessao):
            for documento in documentos:
                termos_documento = set(self._tokens(documento.texto))
                correspondencias = tuple(
                    termo for termo in termos if termo in termos_documento
                )
                if correspondencias and len(correspondencias) == len(termos):
                    encontrados.append(
                        _DocumentoRecuperado(
                            documento=documento,
                            relevancia=len(correspondencias) / len(termos),
                            palavras=correspondencias,
                        )
                    )
            encontrados.sort(
                key=lambda item: (
                    item.relevancia,
                    item.documento.conta.dataEmissao,
                    item.documento.conta.idMovimentoContas,
                ),
                reverse=True,
            )
            del encontrados[LIMITE_FONTES:]
        return encontrados[:LIMITE_FONTES]

    def _retrieve_embeddings(
        self, query: str, sessao: Session, cliente: genai.Client
    ) -> list[_DocumentoRecuperado]:
        vetor_query: list[float] | None = None
        melhores_resultados: list[_DocumentoRecuperado] = []

        for documentos in self._iterar_documentos(sessao):
            if vetor_query is None:
                vetor_query = self._criar_embeddings(
                    cliente, [query], "RETRIEVAL_QUERY"
                )[0]

            with self._lock:
                ids_contas = [
                    documento.conta.idMovimentoContas for documento in documentos
                ]
                registros_existentes = {
                    registro.idMovimentoContas: registro
                    for registro in sessao.scalars(
                        select(VetorNota).where(
                            VetorNota.idMovimentoContas.in_(ids_contas)
                        )
                    )
                }
                vetores: dict[int, list[float]] = {}
                pendentes: list[_Documento] = []
                for documento in documentos:
                    id_conta = documento.conta.idMovimentoContas
                    existente = registros_existentes.get(id_conta)
                    if (
                        existente is not None
                        and existente.hashConteudo == documento.hash_texto
                        and existente.modeloEmbedding == MODELO_EMBEDDING
                    ):
                        vetores[id_conta] = existente.vetor
                    else:
                        pendentes.append(documento)

                if pendentes:
                    novos_vetores = self._criar_embeddings(
                        cliente,
                        [doc.texto_embedding for doc in pendentes],
                        "RETRIEVAL_DOCUMENT",
                    )
                    for documento, vetor in zip(pendentes, novos_vetores, strict=True):
                        id_conta = documento.conta.idMovimentoContas
                        registro = registros_existentes.get(id_conta)
                        if registro is None:
                            registro = VetorNota(
                                idMovimentoContas=id_conta, vetor=vetor
                            )
                            sessao.add(registro)
                        registro.hashConteudo = documento.hash_texto
                        registro.modeloEmbedding = MODELO_EMBEDDING
                        registro.vetor = vetor
                        vetores[id_conta] = vetor
                    sessao.commit()

            for documento in documentos:
                similaridade = self._similaridade_cosseno(
                    vetor_query, vetores[documento.conta.idMovimentoContas]
                )
                if similaridade >= LIMIAR_SIMILARIDADE:
                    melhores_resultados.append(
                        _DocumentoRecuperado(documento, similaridade)
                    )
            melhores_resultados.sort(key=lambda item: item.relevancia, reverse=True)
            del melhores_resultados[LIMITE_RESULTADOS:]

        return melhores_resultados[:LIMITE_FONTES]

    @staticmethod
    def _combinar_recuperacoes(
        semanticos: list[_DocumentoRecuperado],
        palavras_chave: list[_DocumentoRecuperado],
    ) -> list[_DocumentoRecuperado]:
        por_id = {
            item.documento.conta.idMovimentoContas: item for item in semanticos
        }
        for item in palavras_chave:
            id_conta = item.documento.conta.idMovimentoContas
            semantico = por_id.get(id_conta)
            if semantico is None:
                por_id[id_conta] = item
            else:
                por_id[id_conta] = _DocumentoRecuperado(
                    documento=semantico.documento,
                    relevancia=max(semantico.relevancia, item.relevancia),
                    palavras=item.palavras,
                )
        return sorted(
            por_id.values(),
            key=lambda item: (
                item.relevancia,
                item.documento.conta.dataEmissao,
                item.documento.conta.idMovimentoContas,
            ),
            reverse=True,
        )[:LIMITE_FONTES]

    @staticmethod
    def _formatar_reais(valor: Decimal) -> str:
        parte_inteira, centavos = f"{valor:,.2f}".split(".")
        return f"R$ {parte_inteira.replace(',', '.')},{centavos}"

    def _montar_resultado(
        self,
        estrategia: str,
        pergunta: str,
        recuperados: list[_DocumentoRecuperado],
    ) -> ResultadoRAG:
        fontes = [
            FonteRAG(
                idMovimentoContas=item.documento.conta.idMovimentoContas,
                numeroNotaFiscal=item.documento.conta.numeroNotaFiscal,
                dataEmissao=item.documento.conta.dataEmissao,
                valorTotal=float(item.documento.conta.valorTotal),
                fornecedor=item.documento.conta.fornecedorCliente.razaoSocial,
                descricao=item.documento.conta.descricao,
                classificacoes=[
                    classificacao.descricao
                    for classificacao in item.documento.conta.classificacoes
                ],
                relevancia=round(item.relevancia, 4),
                palavrasCorrespondentes=list(item.palavras),
            )
            for item in recuperados
        ]
        total = sum(
            (
                Decimal(item.documento.conta.valorTotal)
                for item in recuperados
            ),
            start=Decimal("0"),
        )
        intencao = self._intencao(pergunta)
        termos = self._termos_chave(pergunta)
        if not fontes:
            if estrategia == "simples" and not self._termos_chave(pergunta):
                resposta = (
                    "Informe um produto, fornecedor ou categoria para a busca por "
                    "palavras-chave."
                )
            elif estrategia == "simples":
                resposta = (
                    "A busca por palavras-chave não encontrou notas com os termos "
                    f"{', '.join(termos)}."
                )
            else:
                resposta = "Não encontrei notas relacionadas à pergunta."
        elif intencao == "situacao_pagamento":
            resposta = (
                "O banco não registra se as contas foram pagas ou continuam em aberto; "
                "por isso não posso confirmar a situação do pagamento."
            )
        elif intencao == "fornecedores":
            fornecedores = sorted({fonte.fornecedor for fonte in fontes})
            resposta = "Fornecedores encontrados: " + "; ".join(fornecedores) + "."
        elif intencao == "maiores_fornecedores":
            totais_por_fornecedor: dict[str, Decimal] = {}
            for item in recuperados:
                fornecedor = item.documento.conta.fornecedorCliente.razaoSocial
                totais_por_fornecedor[fornecedor] = (
                    totais_por_fornecedor.get(fornecedor, Decimal("0"))
                    + Decimal(item.documento.conta.valorTotal)
                )
            maiores = sorted(
                totais_por_fornecedor.items(),
                key=lambda item: item[1],
                reverse=True,
            )[:5]
            resposta = "Maiores fornecedores pelo valor total das notas recuperadas: " + "; ".join(
                f"{fornecedor} ({self._formatar_reais(total)})"
                for fornecedor, total in maiores
            ) + "."
        elif intencao == "quantidade":
            resposta = (
                "A base não armazena quantidades por produto. As notas relacionadas "
                "estão listadas nas fontes abaixo."
            )
        elif intencao == "itens":
            itens = sorted(
                {
                    item.strip()
                    for fonte in fontes
                    if fonte.descricao
                    for item in fonte.descricao.split(";")
                    if item.strip()
                }
            )
            resposta = "Itens registrados: " + "; ".join(itens) + "."
        elif intencao == "total":
            tokens_pergunta = set(self._tokens(pergunta))
            if tokens_pergunta & TERMOS_ITEMIZADOS:
                limite_dado = (
                    "A base não armazena quantidades nem preços unitários por produto; "
                    "os valores são totais das notas."
                )
            else:
                limite_dado = (
                    "A base armazena o valor total da nota, não o preço de cada produto."
                )
            resposta = (
                f"Soma dos valores totais das {len(fontes)} notas recuperadas: "
                f"{self._formatar_reais(total)}. {limite_dado}"
            )
        else:
            registros = [
                f"{fonte.numeroNotaFiscal or fonte.idMovimentoContas}: "
                f"{fonte.fornecedor} — {fonte.descricao or 'descrição não informada'}"
                for fonte in fontes
            ]
            resposta = "Registros encontrados: " + " | ".join(registros)
        return ResultadoRAG(
            estrategia=estrategia,
            resposta=resposta,
            valorTotalNotas=float(total),
            fontes=fontes,
        )

    def run_query(
        self,
        user_query: str,
        sessao: Session,
        api_key: str | None,
        modo: str = "embeddings",
    ) -> RespostaRAG:
        pergunta = user_query.strip()
        if not pergunta:
            raise ValueError("Informe uma pergunta para consultar.")
        if modo not in {"simples", "embeddings", "comparar"}:
            raise ValueError("Modo de consulta RAG inválido.")
        cliente = None
        if modo != "simples":
            if not api_key:
                raise RuntimeError("Informe a chave da API do Gemini antes de consultar.")
            cliente = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=TIMEOUT_MS,
                    retry_options=types.HttpRetryOptions(
                        attempts=1, http_status_codes=STATUS_REPETIVEIS
                    ),
                ),
            )

        resultados: list[ResultadoRAG] = []
        palavras_chave = self._retrieve_keywords(pergunta, sessao)
        if modo in {"simples", "comparar"}:
            resultados.append(
                self._montar_resultado("simples", pergunta, palavras_chave)
            )
        if modo in {"embeddings", "comparar"}:
            if cliente is None:
                raise RuntimeError("Informe a chave da API do Gemini antes de consultar.")
            semanticos = self._retrieve_embeddings(pergunta, sessao, cliente)
            recuperados = self._combinar_recuperacoes(semanticos, palavras_chave)
            resultados.append(
                self._montar_resultado("embeddings", pergunta, recuperados)
            )

        logger.info(
            "Consulta RAG concluída no modo %s, com %d estratégia(s).",
            modo,
            len(resultados),
        )
        return RespostaRAG(modo=modo, resultados=resultados)
