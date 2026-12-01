"""Etapa do Agent2: classificar a despesa a partir dos dados ja extraidos pelo Agent1."""

import json
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, create_model

import categorias
from models import NovaCategoria

from ..etapa import Contexto, Etapa
from .verificacao import verificar_classificacao

AGENTE = "Agent2"

INSTRUCAO_CLASSIFICACAO = """Você é um agente especialista em classificação de despesas
de propriedades rurais. Você recebe os dados já extraídos de uma nota fiscal de
CONTAS A PAGAR (fornecedor e itens, com quantidade e valores) e deve classificar a despesa.

tiposDespesa NÃO é um campo extraído do documento: interprete-o a partir dos itens
(e, como apoio, do ramo do fornecedor e dos valores), escolhendo entre as categorias
cadastradas:

{categorias}

- Considere a finalidade da compra em uma propriedade rural, não apenas o nome do item.
- Devolva a categoria que melhor representa a nota como um todo (normalmente uma só).
  Inclua mais de uma apenas quando a nota misturar itens de categorias claramente distintas
  e com peso relevante no valor da nota.

Criação de categoria (exceção, não regra):
- Use SEMPRE uma categoria da lista quando alguma representar a despesa, mesmo que de forma
  aproximada. As categorias são propositalmente amplas.
- Somente se NENHUMA categoria da lista servir, deixe tiposDespesa vazio e preencha
  novaCategoria com um nome curto em MAIÚSCULAS, no estilo das existentes, e uma descrição
  do que entra nela. Em qualquer outro caso, novaCategoria deve ser null.

Exemplos:
- Compra de óleo diesel -> MANUTENÇÃO E OPERAÇÃO
- Graxa, rolamentos, buchas e peças de reposição -> MANUTENÇÃO E OPERAÇÃO
- Compra de material hidráulico -> INFRAESTRUTURA E UTILIDADES
- Cimento, tijolos, telhas -> INFRAESTRUTURA E UTILIDADES
- Sementes de soja, adubo, herbicida, calcário -> INSUMOS AGRÍCOLAS
- Trator, plantadeira ou caminhão novos -> INVESTIMENTOS
- Frete de grãos -> SERVIÇOS OPERACIONAIS
"""


def instrucao_classificacao() -> str:
    ativas = categorias.repositorio.ativas()
    return INSTRUCAO_CLASSIFICACAO.format(
        categorias="\n".join(
            f"- {c.nome}: {c.descricao}" if c.descricao else f"- {c.nome}" for c in ativas
        )
    )


def esquema_classificacao() -> type[BaseModel]:
    """Esquema da classificacao com as categorias ativas como enumeracao."""
    nomes = [c.nome for c in categorias.repositorio.ativas()]
    Opcoes = Enum("CategoriaAtiva", {f"C{i}": nome for i, nome in enumerate(nomes)}, type=str)
    return create_model(
        "EsquemaClassificacao",
        tiposDespesa=(
            list[Opcoes],
            Field(description="Categorias da lista que representam a despesa da nota"),
        ),
        novaCategoria=(
            NovaCategoria | None,
            Field(
                default=None,
                description="Somente se NENHUMA categoria da lista servir; caso contrario, null",
            ),
        ),
    )


class ClassificacaoVerificada(BaseModel):
    tiposDespesa: list[str]
    novaCategoria: NovaCategoria | None = None
    categoriaInativa: str | None = Field(default=None, exclude=True)
    observacoes: list[str] = Field(default_factory=list, exclude=True)


def _normalizar_classificacao(dados: Any) -> ClassificacaoVerificada:
    """Converte a resposta do Gemini e resolve a categoria nova, se ele propos uma."""
    tipos = [t.value if isinstance(t, Enum) else str(t) for t in dados.tiposDespesa]
    resultado = ClassificacaoVerificada(tiposDespesa=list(dict.fromkeys(tipos)))
    proposta = dados.novaCategoria
    if proposta is None or not proposta.nome.strip():
        return resultado

    nome = categorias.formatar_nome(proposta.nome)
    if resultado.tiposDespesa:
        resultado.observacoes.append(
            f"O agent sugeriu a categoria “{nome}”, mas a nota já se enquadra em categorias "
            "existentes; nada foi criado."
        )
        return resultado

    existente = categorias.repositorio.buscar(nome)
    if existente is None:
        resultado.novaCategoria = NovaCategoria(nome=nome, descricao=proposta.descricao.strip())
        resultado.tiposDespesa.append(nome)
    elif existente.ativa:
        resultado.observacoes.append(
            f"A categoria sugerida “{nome}” já existe como “{existente.nome}”; foi usada a existente."
        )
        resultado.tiposDespesa.append(existente.nome)
    else:
        resultado.categoriaInativa = existente.nome
    return resultado


def _pedido_classificacao(contexto: Contexto) -> str:
    fornecedor = contexto["fornecedor"]
    dados = {
        "fornecedor": fornecedor["razaoSocial"],
        "fantasia": fornecedor.get("fantasia"),
        "itens": [
            {
                "descricao": item["descricao"],
                "quantidade": item.get("quantidade"),
                "unidade": item.get("unidade"),
                "valorTotal": item.get("valorTotal"),
            }
            for item in contexto["itens"]
        ],
        "valorTotalNota": contexto.get("valorTotal"),
    }
    return "Classifique a despesa desta nota:\n" + json.dumps(dados, ensure_ascii=False, indent=2)


ETAPA_CLASSIFICACAO = Etapa(
    id="classificacao",
    titulo="Classificação da despesa",
    agente=AGENTE,
    esquema=esquema_classificacao,
    instrucao=instrucao_classificacao,
    usa_pdf=False,
    pedido=_pedido_classificacao,
    verificar=lambda dados, _: verificar_classificacao(dados),
    normalizar=_normalizar_classificacao,
)
