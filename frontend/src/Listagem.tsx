import { useEffect, useRef, useState } from 'react'
import { SessaoExpirada } from './api'
import Confirmacao from './Confirmacao'
import type { Consulta, Direcao, Pagina, Status } from './types'

/** Opções de "itens por página"; o back-end aceita até 100. */
const TAMANHOS = [10, 20, 50, 100]
const TAMANHO_PADRAO = 20
// Preferência de quem usa (vale para todas as listagens), guardada só neste navegador.
const CHAVE_TAMANHO = 'sysfinan:itens-por-pagina'

function tamanhoSalvo(): number {
  try {
    const salvo = Number(localStorage.getItem(CHAVE_TAMANHO))
    return TAMANHOS.includes(salvo) ? salvo : TAMANHO_PADRAO
  } catch {
    return TAMANHO_PADRAO
  }
}

function salvarTamanho(tamanho: number) {
  try {
    localStorage.setItem(CHAVE_TAMANHO, String(tamanho))
  } catch {
    // Sem armazenamento (ex.: janela privada): vale só até recarregar a página.
  }
}

export interface Coluna<T> {
  titulo: string
  /** Campo de ordenação no back-end (`ordem=`); sem ele a coluna não ordena. */
  ordem?: string
  valor: (item: T) => React.ReactNode
  /** 'numero' alinha à direita. */
  classe?: string
}

export interface Ordem {
  ordem: string
  direcao: Direcao
}

/** Pedido do formulário, depois de salvar: refaz a última consulta e mostra a mensagem. */
export interface Recarga {
  mensagem: string
}

/** Filtro por tipo ao lado da busca (ex.: Fornecedor, Cliente, Faturado). */
export interface Filtro {
  rotulo: string
  /** Texto da opção sem filtro, ex.: "Todos os tipos". */
  todos: string
  opcoes: { valor: string; texto: string }[]
}

interface ConsultaFeita {
  busca: string
  status: Status
  /** '' = todos os tipos. */
  tipo: string
  /** A partir de 1. */
  pagina: number
}

interface Props<T> {
  tituloBusca: string
  tituloLista: string
  /** Nome do cadastro no singular, ex.: "fornecedor". */
  rotulo: string
  placeholder: string
  colunas: Coluna<T>[]
  ordemPadrao: Ordem
  listar: (consulta: Consulta & { pagina: number; tamanho: number }) => Promise<Pagina<T>>
  inativar: (id: number) => Promise<unknown>
  reativar: (id: number) => Promise<unknown>
  id: (item: T) => number
  nome: (item: T) => string
  aoEditar: (item: T) => void
  /** Recebe o tipo filtrado, para o formulário já vir com ele. */
  aoInserir: (tipo: string) => void
  textoInserir: string
  recarga: Recarga | null
  filtro?: Filtro
  /** Já abre buscando este termo (ex.: vindo do lançamento da nota). */
  buscaInicial?: string | null
  tipoInicial?: string | null
  /** O que a exclusão lógica faz com este cadastro, na janela de confirmação. */
  explicacaoExclusao?: React.ReactNode
  aoExpirarSessao: () => void
}

const EXPLICACAO_PADRAO = (
  <>
    O registro não é apagado: fica <strong>INATIVO</strong>, sai das listas e não pode ser usado
    em novas contas. Para desfazer, reative-o em <strong>Inativos</strong>.
  </>
)

/**
 * Listagem dos cadastros, conforme a recomendação de layout:
 * tabela vazia ao abrir; carga pela Busca (vários termos) ou por TODOS (só ATIVOS);
 * ordenação por coluna; ações Editar e Excluir (lógico: o registro fica INATIVO).
 * Os inativos aparecem em "Inativos", onde a ação passa a ser Reativar.
 * Paginada no back-end: 20 por página por padrão, e quem usa pode trocar o tamanho.
 */
export default function Listagem<T>({
  tituloBusca,
  tituloLista,
  rotulo,
  placeholder,
  colunas,
  ordemPadrao,
  listar,
  inativar,
  reativar,
  id,
  nome,
  aoEditar,
  aoInserir,
  textoInserir,
  recarga,
  filtro,
  buscaInicial,
  tipoInicial,
  explicacaoExclusao = EXPLICACAO_PADRAO,
  aoExpirarSessao,
}: Props<T>) {
  const [termo, setTermo] = useState(buscaInicial ?? '')
  const [tipo, setTipo] = useState(tipoInicial ?? '')
  // Última consulta pedida (refeita ao ordenar ou salvar) e a que trouxe os itens na tela.
  const [feita, setFeita] = useState<ConsultaFeita | null>(null)
  const [exibida, setExibida] = useState<ConsultaFeita | null>(null)
  const [ordem, setOrdem] = useState(ordemPadrao)
  const [tamanho, setTamanho] = useState(tamanhoSalvo)
  const [itens, setItens] = useState<T[] | null>(null)
  // Registros da consulta exibida, somando todas as páginas.
  const [total, setTotal] = useState(0)
  const [carregando, setCarregando] = useState(false)
  const [erro, setErro] = useState<string | null>(null)
  const [aviso, setAviso] = useState<string | null>(null)
  const [excluindo, setExcluindo] = useState<T | null>(null)
  const [ocupado, setOcupado] = useState<number | null>(null)
  // Só a resposta do último pedido vale (cliques seguidos em Buscar/Todos/colunas).
  const pedido = useRef(0)

  function tratarErro(e: unknown, padrao: string) {
    if (e instanceof SessaoExpirada) return aoExpirarSessao()
    setErro(e instanceof Error ? e.message : padrao)
  }

  async function carregar(
    consulta: ConsultaFeita,
    novaOrdem: Ordem = ordem,
    novoTamanho: number = tamanho,
  ) {
    const numero = ++pedido.current
    setFeita(consulta)
    setCarregando(true)
    setErro(null)
    try {
      const pagina = await listar({
        busca: consulta.busca,
        status: consulta.status,
        tipo: consulta.tipo,
        ...novaOrdem,
        pagina: consulta.pagina,
        tamanho: novoTamanho,
      })
      if (numero !== pedido.current) return
      const ultima = Math.max(1, Math.ceil(pagina.total / novoTamanho))
      // A página pedida deixou de existir (ex.: o último registro dela foi inativado).
      if (pagina.itens.length === 0 && consulta.pagina > ultima) {
        return carregar({ ...consulta, pagina: ultima }, novaOrdem, novoTamanho)
      }
      setItens(pagina.itens)
      setTotal(pagina.total)
      setExibida(consulta)
    } catch (e) {
      if (numero === pedido.current) tratarErro(e, 'Não foi possível carregar os registros')
    } finally {
      if (numero === pedido.current) setCarregando(false)
    }
  }

  useEffect(() => {
    if (buscaInicial) carregar({ busca: buscaInicial, status: 'ATIVO', tipo, pagina: 1 })
  }, [])

  useEffect(() => {
    if (!recarga) return
    // Depois de salvar, refaz a mesma consulta na mesma página.
    carregar(feita ?? { busca: '', status: 'ATIVO', tipo, pagina: 1 })
    setAviso(recarga.mensagem)
  }, [recarga])

  function buscar(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setAviso(null)
    carregar({ busca: termo.trim(), status: 'ATIVO', tipo, pagina: 1 })
  }

  function todos() {
    setTermo('')
    setAviso(null)
    carregar({ busca: '', status: 'ATIVO', tipo, pagina: 1 })
  }

  function inativos() {
    setAviso(null)
    carregar({ busca: termo.trim(), status: 'INATIVO', tipo, pagina: 1 })
  }

  /** Trocar o tipo refaz a consulta da tela (se já houver uma) só com esse tipo. */
  function filtrar(novo: string) {
    setTipo(novo)
    if (feita) carregar({ ...feita, tipo: novo, pagina: 1 })
  }

  function ordenar(campo: string) {
    const nova: Ordem = {
      ordem: campo,
      direcao: ordem.ordem === campo && ordem.direcao === 'asc' ? 'desc' : 'asc',
    }
    setOrdem(nova)
    if (feita) carregar({ ...feita, pagina: 1 }, nova)
  }

  function irParaPagina(pagina: number) {
    if (exibida) carregar({ ...exibida, pagina })
  }

  /** Trocar o tamanho volta à página 1 e fica salvo para as próximas listagens. */
  function alterarTamanho(novo: number) {
    setTamanho(novo)
    salvarTamanho(novo)
    if (feita) carregar({ ...feita, pagina: 1 }, ordem, novo)
  }

  async function alterarStatus(item: T, acao: 'inativar' | 'reativar') {
    setOcupado(id(item))
    setErro(null)
    setAviso(null)
    try {
      await (acao === 'inativar' ? inativar : reativar)(id(item))
      // Saiu da situação listada (ativos ou inativos): recarrega a página para completá-la.
      setItens((atual) => atual?.filter((i) => id(i) !== id(item)) ?? null)
      setTotal((atual) => Math.max(0, atual - 1))
      if (exibida) carregar(exibida)
      setAviso(
        acao === 'inativar'
          ? `Registro inativado: ${nome(item)}. Ele continua no banco e pode ser reativado em Inativos.`
          : `Registro reativado: ${nome(item)}.`,
      )
    } catch (e) {
      tratarErro(e, acao === 'inativar' ? 'Não foi possível excluir' : 'Não foi possível reativar')
    } finally {
      setOcupado(null)
      setExcluindo(null)
    }
  }

  const vendoInativos = exibida?.status === 'INATIVO'
  const paginaAtual = exibida?.pagina ?? 1
  const ultimaPagina = Math.max(1, Math.ceil(total / tamanho))
  const primeiroDaPagina = total === 0 ? 0 : (paginaAtual - 1) * tamanho + 1
  const ultimoDaPagina = Math.min(total, (paginaAtual - 1) * tamanho + (itens?.length ?? 0))
  const tipoExibido = filtro?.opcoes.find((o) => o.valor === exibida?.tipo)?.texto
  const resumo =
    itens &&
    exibida &&
    `${total} ${total === 1 ? 'registro' : 'registros'} ` +
      (vendoInativos ? (total === 1 ? 'inativo' : 'inativos') : total === 1 ? 'ativo' : 'ativos') +
      (tipoExibido ? ` · ${tipoExibido}` : '') +
      (exibida.busca ? ` para “${exibida.busca}”` : '')

  return (
    <>
      <section className="painel">
        <h2>{tituloBusca}</h2>
        <form className="busca" role="search" onSubmit={buscar}>
          <input
            className="entrada"
            type="search"
            placeholder={placeholder}
            value={termo}
            onChange={(e) => setTermo(e.target.value)}
            aria-label={tituloBusca}
          />
          {filtro && (
            <select
              className="entrada busca-filtro"
              value={tipo}
              onChange={(e) => filtrar(e.target.value)}
              aria-label={filtro.rotulo}
              title={filtro.rotulo}
            >
              <option value="">{filtro.todos}</option>
              {filtro.opcoes.map((o) => (
                <option key={o.valor} value={o.valor}>
                  {o.texto}
                </option>
              ))}
            </select>
          )}
          <div className="busca-botoes">
            <button type="submit" className="botao-primario">
              Buscar
            </button>
            <button type="button" className="botao-secundario" onClick={todos}>
              Todos
            </button>
            <button
              type="button"
              className="botao-secundario"
              onClick={inativos}
              title="Registros inativos (excluídos), para reativar"
            >
              Inativos
            </button>
          </div>
        </form>
        <p className="dica">
          Separe os termos por espaço para buscar por mais de um. <strong>Todos</strong> traz os
          registros ativos.
        </p>
      </section>

      <section className="painel">
        <div className="painel-cabecalho">
          <h2>{tituloLista}</h2>
          {resumo && <span className={vendoInativos ? 'selo selo-inativa' : 'selo'}>{resumo}</span>}
        </div>

        <div aria-live="polite">
          {aviso && <p className="mensagem-sucesso mensagem-topo">{aviso}</p>}
          {erro && <p className="erro erro-topo">{erro}</p>}
        </div>

        <div className="tabela-rolagem">
          <table className={carregando && itens ? 'tabela tabela-carregando' : 'tabela'} aria-busy={carregando}>
            <thead>
              <tr>
                {colunas.map((coluna) => {
                  const ativa = coluna.ordem === ordem.ordem
                  return (
                    <th
                      key={coluna.titulo}
                      scope="col"
                      className={coluna.classe}
                      aria-sort={ativa ? (ordem.direcao === 'asc' ? 'ascending' : 'descending') : undefined}
                    >
                      {coluna.ordem ? (
                        <button
                          type="button"
                          className={ativa ? 'ordenar ordenar-ativa' : 'ordenar'}
                          onClick={() => ordenar(coluna.ordem!)}
                          title={`Ordenar por ${coluna.titulo.toLowerCase()}`}
                        >
                          {coluna.titulo}
                          <span className="ordenar-seta" aria-hidden="true">
                            {ativa ? (ordem.direcao === 'asc' ? '▲' : '▼') : '↕'}
                          </span>
                        </button>
                      ) : (
                        coluna.titulo
                      )}
                    </th>
                  )
                })}
                <th scope="col" className="coluna-acoes">
                  Ações
                </th>
              </tr>
            </thead>
            <tbody>
              {itens && itens.length > 0 ? (
                itens.map((item) => (
                  <tr key={id(item)}>
                    {colunas.map((coluna) => (
                      <td key={coluna.titulo} className={coluna.classe}>
                        {coluna.valor(item)}
                      </td>
                    ))}
                    <td className="coluna-acoes">
                      <div className="acoes-linha">
                        <button
                          type="button"
                          className="botao-pequeno"
                          onClick={() => aoEditar(item)}
                          disabled={ocupado !== null}
                        >
                          Editar
                        </button>
                        {vendoInativos ? (
                          <button
                            type="button"
                            className="botao-pequeno"
                            onClick={() => alterarStatus(item, 'reativar')}
                            disabled={ocupado !== null}
                          >
                            {ocupado === id(item) ? 'Reativando…' : 'Reativar'}
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="botao-pequeno botao-pequeno-perigo"
                            onClick={() => setExcluindo(item)}
                            disabled={ocupado !== null}
                            title="Exclusão lógica: o registro fica INATIVO"
                          >
                            Excluir
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={colunas.length + 1} className="tabela-vazia">
                    {carregando
                      ? 'Carregando…'
                      : itens
                        ? 'Nenhum registro encontrado.'
                        : 'Nenhum registro carregado. Use a busca ou clique em Todos.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {itens && exibida && (
          <nav className="paginacao" aria-label="Paginação">
            <span className="paginacao-info" aria-live="polite">
              {total === 0
                ? 'Nenhum registro'
                : `Mostrando ${primeiroDaPagina}–${ultimoDaPagina} de ${total}`}
            </span>
            <div className="paginacao-navegacao">
              <button
                type="button"
                className="botao-pequeno"
                onClick={() => irParaPagina(1)}
                disabled={carregando || paginaAtual <= 1}
                aria-label="Primeira página"
                title="Primeira página"
              >
                «
              </button>
              <button
                type="button"
                className="botao-pequeno"
                onClick={() => irParaPagina(paginaAtual - 1)}
                disabled={carregando || paginaAtual <= 1}
              >
                ‹ Anterior
              </button>
              <span className="paginacao-pagina">
                Página {paginaAtual} de {ultimaPagina}
              </span>
              <button
                type="button"
                className="botao-pequeno"
                onClick={() => irParaPagina(paginaAtual + 1)}
                disabled={carregando || paginaAtual >= ultimaPagina}
              >
                Próxima ›
              </button>
              <button
                type="button"
                className="botao-pequeno"
                onClick={() => irParaPagina(ultimaPagina)}
                disabled={carregando || paginaAtual >= ultimaPagina}
                aria-label="Última página"
                title="Última página"
              >
                »
              </button>
            </div>
            <label className="paginacao-tamanho">
              Itens por página
              <select
                className="entrada"
                value={tamanho}
                onChange={(e) => alterarTamanho(Number(e.target.value))}
              >
                {TAMANHOS.map((opcao) => (
                  <option key={opcao} value={opcao}>
                    {opcao}
                  </option>
                ))}
              </select>
            </label>
          </nav>
        )}
      </section>

      <div className="rodape-lista">
        <button type="button" className="botao-primario" onClick={() => aoInserir(tipo)}>
          + {textoInserir}
        </button>
      </div>

      <Confirmacao
        aberta={excluindo !== null}
        titulo={`Excluir ${rotulo}`}
        textoConfirmar="Excluir"
        ocupada={ocupado !== null}
        aoConfirmar={() => excluindo && alterarStatus(excluindo, 'inativar')}
        aoCancelar={() => setExcluindo(null)}
      >
        <p>
          Excluir <strong>{excluindo ? nome(excluindo) : ''}</strong>?
        </p>
        <p className="dica">{explicacaoExclusao}</p>
      </Confirmacao>
    </>
  )
}
