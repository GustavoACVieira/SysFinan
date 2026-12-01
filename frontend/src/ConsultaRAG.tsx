import { useState } from 'react'
import { consultarRAG, SessaoExpirada } from './api'
import Cabecalho from './Cabecalho'
import type { ModoRAG, RespostaRAG } from './types'

interface Props {
  chaveInformada: boolean
  aoInformarChave: () => void
  aoExpirarSessao: () => void
}

const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })

const MODOS: { id: ModoRAG; titulo: string }[] = [
  { id: 'simples', titulo: 'RAG Simples' },
  { id: 'embeddings', titulo: 'RAG Embeddings' },
  { id: 'comparar', titulo: 'Comparar os dois' },
]

const SUGESTOES = [
  'Quanto foi o kit de bucha?',
  'Quanto gastei com parafuso?',
  'Quais notas mencionam peças de manutenção?',
  'Quais fornecedores registram compras de diesel?',
]

function dataPtBr(data: string): string {
  return new Date(`${data}T00:00:00`).toLocaleDateString('pt-BR')
}

export default function ConsultaRAG({
  chaveInformada,
  aoInformarChave,
  aoExpirarSessao,
}: Props) {
  const [pergunta, setPergunta] = useState('')
  const [modo, setModo] = useState<ModoRAG>('simples')
  const [resultado, setResultado] = useState<RespostaRAG | null>(null)
  const [erro, setErro] = useState<string | null>(null)
  const [carregando, setCarregando] = useState(false)
  const precisaChave = modo !== 'simples'

  async function consultar(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!pergunta.trim()) return

    setCarregando(true)
    setErro(null)
    setResultado(null)
    try {
      setResultado(await consultarRAG(pergunta.trim(), modo))
    } catch (e) {
      if (e instanceof SessaoExpirada) return aoExpirarSessao()
      setErro(e instanceof Error ? e.message : 'Erro inesperado ao consultar as notas')
    } finally {
      setCarregando(false)
    }
  }

  function selecionarModo(novoModo: ModoRAG) {
    setModo(novoModo)
    setResultado(null)
    setErro(null)
  }

  return (
    <>
      <Cabecalho
        titulo="Consultar notas fiscais"
        subtitulo="Pesquise todo o histórico de contas a pagar ativas por palavras-chave ou significado."
      />

      <section className="painel">
        <h2>Consulta financeira</h2>
        <form onSubmit={consultar}>
          <div className="campo">
            <span className="campo-rotulo">Tipo de busca</span>
            <div className="rag-modos" role="group" aria-label="Tipo de busca RAG">
              {MODOS.map((opcao) => (
                <button
                  type="button"
                  key={opcao.id}
                  className={`rag-modo${modo === opcao.id ? ' rag-modo-ativo' : ''}`}
                  aria-pressed={modo === opcao.id}
                  onClick={() => selecionarModo(opcao.id)}
                  disabled={carregando}
                >
                  {opcao.titulo}
                </button>
              ))}
            </div>
          </div>

          <label className="campo">
            <span className="campo-rotulo">Sua pergunta</span>
            <textarea
              className="entrada entrada-rag"
              value={pergunta}
              onChange={(event) => setPergunta(event.target.value)}
              maxLength={2000}
              rows={4}
              placeholder="Ex.: Quanto gastei com parafusos?"
              disabled={carregando}
              required
            />
          </label>

          <div className="rag-sugestoes" aria-label="Sugestões de perguntas">
            {SUGESTOES.map((sugestao) => (
              <button
                type="button"
                key={sugestao}
                className="rag-sugestao"
                onClick={() => setPergunta(sugestao)}
                disabled={carregando}
              >
                {sugestao}
              </button>
            ))}
          </div>

          <button
            type="submit"
            className="botao-primario"
            disabled={carregando || !pergunta.trim() || (precisaChave && !chaveInformada)}
          >
            {carregando ? 'Consultando…' : 'Consultar'}
          </button>
        </form>

        {carregando && (
          <p className="dica">
            Pesquisando as contas ativas. A primeira consulta com embeddings pode levar mais
            tempo para indexar o histórico.
          </p>
        )}
        {precisaChave && !chaveInformada && (
          <p className="dica">
            Para usar embeddings ou comparar as buscas,{' '}
            <button type="button" className="botao-link" onClick={aoInformarChave}>
              informe a chave da API do Gemini
            </button>
            .
          </p>
        )}
        {erro && <p className="erro">{erro}</p>}
      </section>

      {resultado && (
        <div className="resultados-rag">
          {resultado.resultados.map((item) => (
            <section className="painel painel-rag-resultado" key={item.estrategia}>
              <h2>
                {item.estrategia === 'simples'
                  ? 'RAG Simples (palavras-chave)'
                  : 'RAG Embeddings (busca semântica)'}
              </h2>
              <p className="resposta-rag">{item.resposta}</p>
              <p className="rag-total">
                Soma dos valores totais das notas:{' '}
                <strong>{moeda.format(item.valorTotalNotas)}</strong>
              </p>

              <details className="rag-contexto" open>
                <summary>Ver contexto recuperado do banco ({item.fontes.length})</summary>
                {item.fontes.length ? (
                  <ul className="fontes-rag">
                    {item.fontes.map((fonte) => (
                      <li key={fonte.idMovimentoContas}>
                        <strong>
                          {fonte.numeroNotaFiscal
                            ? `Nota fiscal ${fonte.numeroNotaFiscal}`
                            : `Conta ${fonte.idMovimentoContas}`}
                        </strong>
                        <span>
                          {fonte.fornecedor} · {dataPtBr(fonte.dataEmissao)} ·{' '}
                          {moeda.format(fonte.valorTotal)}
                        </span>
                        {fonte.descricao && <span>Itens registrados: {fonte.descricao}</span>}
                        {fonte.classificacoes.length > 0 && (
                          <span>Classificação: {fonte.classificacoes.join(', ')}</span>
                        )}
                        <span>
                          {item.estrategia === 'simples'
                            ? `Correspondência por palavras-chave: ${fonte.palavrasCorrespondentes.join(', ')} (${(fonte.relevancia * 100).toFixed(0)}%)`
                            : `Similaridade semântica: ${(fonte.relevancia * 100).toFixed(1)}%`}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="dica">Nenhuma nota foi recuperada por esta estratégia.</p>
                )}
              </details>
            </section>
          ))}
        </div>
      )}
    </>
  )
}
