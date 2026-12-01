import { useState } from 'react'
import { consultarRAG, SessaoExpirada } from './api'
import Cabecalho from './Cabecalho'
import type { FonteRAG, ModoRAG, ResultadoRAG, RespostaRAG } from './types'

interface Props {
  chaveInformada: boolean
  aoInformarChave: () => void
  aoExpirarSessao: () => void
}

const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })
const numero = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 4 })
const inteiro = new Intl.NumberFormat('pt-BR')

const MODOS: { id: ModoRAG; titulo: string }[] = [
  { id: 'simples', titulo: 'RAG Simples' },
  { id: 'embeddings', titulo: 'RAG Embeddings' },
  { id: 'comparar', titulo: 'Comparar os dois' },
]

const ROTULOS = {
  simples: { selo: 'SIMPLES', titulo: 'RAG Simples (palavras-chave)' },
  embeddings: { selo: 'EMBEDDINGS', titulo: 'RAG Embeddings (busca semântica)' },
} as const

function dataPtBr(data: string): string {
  return new Date(`${data}T00:00:00`).toLocaleDateString('pt-BR')
}

/** Destaca as citações [item:12, movimento:3] que o modelo coloca na resposta. */
function comCitacoes(texto: string) {
  return texto.split(/(\[(?:item|nota|movimento):[^\]]*\])/g).map((parte, i) =>
    parte.startsWith('[') ? (
      <span className="rag-citacao" key={i}>
        {parte}
      </span>
    ) : (
      parte
    ),
  )
}

/** Parágrafos e marcadores ("- ") da resposta, sem precisar de uma biblioteca de Markdown. */
function Resposta({ texto }: { texto: string }) {
  const blocos: { tipo: 'p' | 'ul'; linhas: string[] }[] = []
  for (const linha of texto.split('\n').map((l) => l.trim())) {
    if (!linha) continue
    const marcador = /^[-•*]\s+/.test(linha)
    const tipo = marcador ? 'ul' : 'p'
    const conteudo = marcador ? linha.replace(/^[-•*]\s+/, '') : linha
    const ultimo = blocos[blocos.length - 1]
    if (tipo === 'ul' && ultimo?.tipo === 'ul') ultimo.linhas.push(conteudo)
    else blocos.push({ tipo, linhas: [conteudo] })
  }
  return (
    <div className="rag-resposta">
      {blocos.map((bloco, i) =>
        bloco.tipo === 'ul' ? (
          <ul key={i}>
            {bloco.linhas.map((l, j) => (
              <li key={j}>{comCitacoes(l)}</li>
            ))}
          </ul>
        ) : (
          <p key={i}>{comCitacoes(bloco.linhas[0])}</p>
        ),
      )}
    </div>
  )
}

function Fonte({ fonte, estrategia }: { fonte: FonteRAG; estrategia: ResultadoRAG['estrategia'] }) {
  return (
    <li>
      <strong>
        {fonte.descricao ?? 'Sem descrição'}
        {fonte.considerado && <span className="rag-usado">usado na resposta</span>}
      </strong>
      <span>
        {fonte.quantidade !== null && fonte.valorUnitario !== null
          ? `${numero.format(fonte.quantidade)} ${fonte.unidade ?? 'UN'} × ${moeda.format(fonte.valorUnitario)} = `
          : 'Nota sem itens detalhados: '}
        {moeda.format(fonte.valorTotal)}
      </span>
      <span>
        {fonte.numeroNotaFiscal ? `NF ${fonte.numeroNotaFiscal}` : `Conta ${fonte.idMovimentoContas}`} ·{' '}
        {dataPtBr(fonte.dataEmissao)} · {fonte.fornecedor}
      </span>
      {fonte.classificacoes.length > 0 && <span>Categoria: {fonte.classificacoes.join(', ')}</span>}
      <span>
        {estrategia === 'simples'
          ? `Palavras encontradas: ${fonte.palavrasCorrespondentes.join(', ') || 'categoria identificada'}`
          : `Similaridade semântica: ${(fonte.relevancia * 100).toFixed(1)}%`}
      </span>
    </li>
  )
}

function CartaoResultado({
  item,
  interpretacao,
}: {
  item: ResultadoRAG
  interpretacao: RespostaRAG['interpretacao']
}) {
  const rotulo = ROTULOS[item.estrategia]
  return (
    <section className="rag-cartao">
      <h2>
        <span className={`rag-selo rag-selo-${item.estrategia}`}>{rotulo.selo}</span>
        {rotulo.titulo}
      </h2>
      <Resposta texto={item.resposta} />
      <p className="rag-rodape">
        {item.documentosRecuperados} de {item.documentosTotal} documentos recuperados ·{' '}
        {item.duracaoSegundos.toLocaleString('pt-BR', { minimumFractionDigits: 1 })} s
        {item.modelo && (
          <>
            {' '}
            · {item.modelo} · tokens: {inteiro.format(item.tokensEntrada)} entrada,{' '}
            {inteiro.format(item.tokensSaida)} saída (total {inteiro.format(item.tokensTotal)})
          </>
        )}
      </p>
      <details className="rag-contexto">
        <summary>Ver contexto recuperado do banco</summary>
        <p className="rag-interpretacao">
          Categoria identificada:{' '}
          <strong>{interpretacao.categorias.join(', ') || 'nenhuma específica'}</strong>
          {interpretacao.termos.length > 0 && <> · Termos: {interpretacao.termos.join(', ')}</>}
          {interpretacao.fornecedor && <> · Fornecedor: {interpretacao.fornecedor}</>}
        </p>
        {item.fontes.length ? (
          <ul className="fontes-rag">
            {item.fontes.map((fonte) => (
              <Fonte key={fonte.chave} fonte={fonte} estrategia={item.estrategia} />
            ))}
          </ul>
        ) : (
          <p className="dica">Nenhum documento foi recuperado por esta estratégia.</p>
        )}
      </details>
    </section>
  )
}

export default function ConsultaRAG({ chaveInformada, aoInformarChave, aoExpirarSessao }: Props) {
  const [pergunta, setPergunta] = useState('')
  const [modo, setModo] = useState<ModoRAG>('simples')
  const [enviada, setEnviada] = useState<string | null>(null)
  const [resultado, setResultado] = useState<RespostaRAG | null>(null)
  const [erro, setErro] = useState<string | null>(null)
  const [carregando, setCarregando] = useState(false)

  async function consultar(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const texto = pergunta.trim()
    if (!texto || carregando) return

    setCarregando(true)
    setErro(null)
    setResultado(null)
    setEnviada(texto)
    try {
      setResultado(await consultarRAG(texto, modo))
    } catch (e) {
      if (e instanceof SessaoExpirada) return aoExpirarSessao()
      setErro(e instanceof Error ? e.message : 'Erro inesperado ao consultar as notas')
    } finally {
      setCarregando(false)
    }
  }

  function selecionarModo(novo: ModoRAG) {
    setModo(novo)
    setResultado(null)
    setEnviada(null)
    setErro(null)
  }

  return (
    <>
      <Cabecalho
        titulo="Consultar notas fiscais"
        subtitulo="Pergunte sobre as compras: o sistema encontra a categoria e os itens nas notas."
      />

      <section className="painel">
        <h2>Pergunta</h2>
        <p className="dica">Escolha o tipo de busca e digite a pergunta</p>
        <form onSubmit={consultar}>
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

          <textarea
            className="entrada entrada-rag"
            aria-label="Sua pergunta"
            value={pergunta}
            onChange={(event) => setPergunta(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
            maxLength={2000}
            rows={3}
            disabled={carregando}
            required
          />

          <button
            type="submit"
            className="botao-primario rag-consultar"
            disabled={carregando || !pergunta.trim() || !chaveInformada}
          >
            {carregando ? 'CONSULTANDO…' : 'CONSULTAR'}
          </button>
        </form>

        {!chaveInformada && (
          <p className="dica">
            Para consultar,{' '}
            <button type="button" className="botao-link" onClick={aoInformarChave}>
              informe a chave da API do Gemini
            </button>
            .
          </p>
        )}
        {erro && <p className="erro">{erro}</p>}
      </section>

      {enviada && (
        <div className="rag-conversa">
          <p className="rag-pergunta">{enviada}</p>
          {carregando && (
            <p className="dica" role="status">
              Pesquisando nas notas fiscais. Na primeira consulta com embeddings, a indexação dos
              itens pode levar mais tempo.
            </p>
          )}
          {resultado && (
            <div className="resultados-rag">
              {resultado.resultados.map((item) => (
                <CartaoResultado
                  key={item.estrategia}
                  item={item}
                  interpretacao={resultado.interpretacao}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </>
  )
}
