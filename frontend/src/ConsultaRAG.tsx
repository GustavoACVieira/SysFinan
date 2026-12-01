import { useState } from 'react'
import { consultarRAG, SessaoExpirada } from './api'
import Cabecalho from './Cabecalho'
import type { RespostaRAG } from './types'

interface Props {
  chaveInformada: boolean
  aoInformarChave: () => void
  aoExpirarSessao: () => void
}

const moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })

function dataPtBr(data: string): string {
  return new Date(`${data}T00:00:00`).toLocaleDateString('pt-BR')
}

export default function ConsultaRAG({
  chaveInformada,
  aoInformarChave,
  aoExpirarSessao,
}: Props) {
  const [pergunta, setPergunta] = useState('')
  const [resultado, setResultado] = useState<RespostaRAG | null>(null)
  const [erro, setErro] = useState<string | null>(null)
  const [carregando, setCarregando] = useState(false)

  async function consultar(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!pergunta.trim()) return

    setCarregando(true)
    setErro(null)
    setResultado(null)
    try {
      setResultado(await consultarRAG(pergunta.trim()))
    } catch (e) {
      if (e instanceof SessaoExpirada) return aoExpirarSessao()
      setErro(e instanceof Error ? e.message : 'Erro inesperado ao consultar as notas')
    } finally {
      setCarregando(false)
    }
  }

  return (
    <>
      <Cabecalho
        titulo="Consultar notas fiscais"
        subtitulo="Faça perguntas sobre as contas a pagar ativas. A resposta usa busca semântica e apresenta as notas consultadas."
      />

      <section className="painel">
        <h2>Consulta financeira</h2>
        <form onSubmit={consultar}>
          <label className="campo">
            <span className="campo-rotulo">Sua pergunta</span>
            <textarea
              className="entrada entrada-rag"
              value={pergunta}
              onChange={(event) => setPergunta(event.target.value)}
              maxLength={2000}
              rows={4}
              placeholder="Ex.: Quanto foi gasto com manutenção no último mês?"
              disabled={carregando}
              required
            />
          </label>
          <button
            type="submit"
            className="botao-primario"
            disabled={carregando || !pergunta.trim() || !chaveInformada}
          >
            {carregando ? 'Consultando…' : 'Consultar'}
          </button>
        </form>

        {carregando && (
          <p className="dica">
            Analisando as notas ativas e consultando o Gemini. Isso pode levar alguns segundos.
          </p>
        )}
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

      {resultado && (
        <>
          <section className="painel">
            <h2>Resposta</h2>
            <p className="resposta-rag">{resultado.resposta}</p>
          </section>
          <section className="painel">
            <h2>Fontes consultadas</h2>
            {resultado.fontes.length ? (
              <ul className="fontes-rag">
                {resultado.fontes.map((fonte) => (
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
                    <span>
                      Similaridade semântica: {(fonte.similaridade * 100).toFixed(1)}%
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="dica">Nenhuma conta ativa foi encontrada para consulta.</p>
            )}
          </section>
        </>
      )}
    </>
  )
}
