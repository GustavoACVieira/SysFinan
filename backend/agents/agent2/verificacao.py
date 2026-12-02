"""Verificacao da classificacao da despesa (Agent2)."""

from categorias import TAMANHO_NOME

from ..etapa import Resultado


def verificar_classificacao(dados) -> Resultado:
    problemas: list[str] = []
    avisos: list[str] = list(getattr(dados, "observacoes", []))
    inativa = getattr(dados, "categoriaInativa", None)
    nova = getattr(dados, "novaCategoria", None)

    if inativa:
        problemas.append(
            f"A categoria “{inativa}” foi inativada pelo administrador e não pode ser "
            "recriada; use uma das categorias da lista."
        )
    elif not dados.tiposDespesa:
        problemas.append("Nenhuma categoria de despesa foi atribuída.")

    if nova:
        minimo, maximo = TAMANHO_NOME
        if not minimo <= len(nova.nome) <= maximo:
            problemas.append(
                f"O nome da nova categoria deve ter de {minimo} a {maximo} caracteres: “{nova.nome}”."
            )
        elif not nova.descricao:
            problemas.append(f"A nova categoria “{nova.nome}” precisa de uma descrição.")
        else:
            avisos.append(f"Categoria nova proposta pelo agent: {nova.nome} — {nova.descricao}")

    if len(dados.tiposDespesa) > 2:
        avisos.append(f"Nota classificada em {len(dados.tiposDespesa)} categorias; revise.")
    return problemas, avisos


def verificar_categorias(tipos: list[str], categorias_validas: set[str]) -> list[str]:
    """Problemas para cada categoria que nao esta entre as validas (ativas ou a sugerida)."""
    return [
        f"Categoria desconhecida ou inativa na nota: “{tipo}”."
        for tipo in tipos
        if tipo not in categorias_validas
    ]
