export interface Fornecedor {
  razaoSocial: string | null
  fantasia: string | null
  cnpj: string | null
}

export interface Faturado {
  nomeCompleto: string | null
  cpf: string | null
}

export interface Parcela {
  numero: number
  dataVencimento: string | null
  valor: number | null
}

/** Item da nota (linha de DADOS DOS PRODUTOS/SERVIÇOS). */
export interface ItemNota {
  descricao: string
  unidade: string | null
  quantidade: number | null
  valorUnitario: number | null
  /** Total do item (quantidade × valor unitário), não o total da nota. */
  valorTotal: number | null
}

/**
 * Contrato do JSON devolvido pelos Agents a partir do PDF da nota fiscal:
 * o Agent1 extrai os dados e o Agent2 classifica a despesa (tiposDespesa).
 */
export interface NotaFiscalExtraida {
  fornecedor: Fornecedor
  faturado: Faturado
  numeroNotaFiscal: string | null
  dataEmissao: string | null
  itens: ItemNota[]
  quantidadeParcelas: number
  parcelas: Parcela[]
  valorTotal: number | null
  tiposDespesa: string[]
}

export interface StatusChaveApi {
  informada: boolean
  /** Só o final da chave, ex.: "••••abcd". */
  mascara: string | null
  /** Quando o Google aceitou a chave. */
  verificadaEm: string | null
}

export type ModoRAG = 'simples' | 'embeddings' | 'comparar'

export interface FonteRAG {
  /** "item:<id>" ou "nota:<id>" (nota lançada sem itens detalhados). */
  chave: string
  idMovimentoContas: number
  idItemContas: number | null
  numeroNotaFiscal: string | null
  dataEmissao: string
  fornecedor: string
  descricao: string | null
  unidade: string | null
  quantidade: number | null
  valorUnitario: number | null
  valorTotal: number
  classificacoes: string[]
  relevancia: number
  palavrasCorrespondentes: string[]
  /** O modelo usou este documento na resposta. */
  considerado: boolean
}

export interface ResultadoRAG {
  estrategia: Exclude<ModoRAG, 'comparar'>
  resposta: string
  /** Soma dos valores dos documentos usados na resposta (calculada no back-end). */
  valorTotal: number | null
  documentosRecuperados: number
  documentosTotal: number
  duracaoSegundos: number
  modelo: string | null
  tokensEntrada: number
  tokensSaida: number
  tokensTotal: number
  fontes: FonteRAG[]
}

export interface InterpretacaoRAG {
  categorias: string[]
  termos: string[]
  fornecedor: string | null
  modelo: string | null
  duracaoSegundos: number
  tokensEntrada: number
  tokensSaida: number
}

export interface RespostaRAG {
  modo: ModoRAG
  interpretacao: InterpretacaoRAG
  resultados: ResultadoRAG[]
}

export type StatusEtapa = 'concluida' | 'falhou' | 'nao_executada'

export interface VerificacaoEtapa {
  etapa: string
  titulo: string
  /** Agent que executou a etapa (Agent1, Agent2...). */
  agente: string | null
  status: StatusEtapa
  tentativas: number
  modelo: string | null
  duracaoMs: number
  problemas: string[]
  avisos: string[]
}

export interface Categoria {
  nome: string
  descricao: string
  /** true para as 9 categorias fixas do sistema. */
  padrao: boolean
  ativa: boolean
  criadaEm: string | null
  notaOrigem: string | null
}

/** `dados` só vem quando todas as etapas concluíram. */
export interface ResultadoExtracao {
  concluida: boolean
  etapas: VerificacaoEtapa[]
  dados: NotaFiscalExtraida | null
  categoriaCriada: Categoria | null
}

// ---------------------------------------------------------------------------
// Cadastros e contas (back-end: pessoas.py, classificacoes.py, contas.py)
// ---------------------------------------------------------------------------

export type Status = 'ATIVO' | 'INATIVO'
export type TipoPessoa = 'CLIENTE' | 'FORNECEDOR' | 'FATURADO'
export type TipoClassificacao = 'RECEITA' | 'DESPESA'
export type TipoMovimento = 'APAGAR' | 'ARECEBER'
export type Direcao = 'asc' | 'desc'

/** Filtros do GET de listagem. Sem `status`, o back-end traz só os ATIVOS. */
export interface Consulta {
  busca?: string
  tipo?: string
  status?: Status
  ordem?: string
  direcao?: Direcao
  /** Página pedida, a partir de 1 (só vale com `tamanho`). */
  pagina?: number
  /** Registros por página; sem ele, o back-end devolve todos. */
  tamanho?: number
}

/** Uma página da listagem e o total de registros da consulta (todas as páginas). */
export interface Pagina<T> {
  itens: T[]
  total: number
}

/** Sem status: o CREATE grava ATIVO e o UPDATE não o altera. */
export interface PessoaEntrada {
  tipo: TipoPessoa
  razaoSocial: string
  fantasia: string | null
  /** CPF ou CNPJ; o back-end devolve com máscara. */
  documento: string
}

export interface Pessoa extends PessoaEntrada {
  idPessoas: number
  status: Status
}

export interface ClassificacaoEntrada {
  tipo: TipoClassificacao
  descricao: string
}

export interface Classificacao extends ClassificacaoEntrada {
  idClassificacao: number
  status: Status
}

export interface ParcelaEntrada {
  dataVencimento: string
  valorParcela: number
}

export interface ContaEntrada {
  tipo: TipoMovimento
  numeroNotaFiscal: string | null
  dataEmissao: string
  descricao: string | null
  valorTotal: number
  /** FORNECEDOR na conta a pagar; CLIENTE na a receber. */
  idFornecedorCliente: number
  idFaturado: number
  /** DESPESAS na conta a pagar; RECEITAS na a receber. */
  idClassificacoes: number[]
  parcelas: ParcelaEntrada[]
}

export interface ParcelaConta {
  idParcelaContas: number
  /** ÚNICA, 1/3, 2/3... (gerada pelo back-end, em ordem de vencimento). */
  identificacao: string
  dataVencimento: string
  valorParcela: number
}

export interface Conta {
  idMovimentoContas: number
  tipo: TipoMovimento
  numeroNotaFiscal: string | null
  dataEmissao: string
  descricao: string | null
  valorTotal: number
  status: Status
  fornecedorCliente: Pessoa
  faturado: Pessoa
  classificacoes: Classificacao[]
  parcelas: ParcelaConta[]
  itens: ItemConta[]
}

/** Item da conta gravado em T003_ITEMCONTAS. */
export interface ItemConta {
  idItemContas: number
  numero: number
  descricao: string
  unidade: string | null
  quantidade: number
  valorUnitario: number
  valorTotal: number
}

// ---------------------------------------------------------------------------
// 2ª etapa: análise e lançamento da nota (back-end: lancamento.py)
// ---------------------------------------------------------------------------

export interface ConsultaPessoa {
  razaoSocial: string | null
  documento: string | null
  existe: boolean
  id: number | null
  status: Status | null
}

export interface ConsultaDespesa {
  descricao: string
  existe: boolean
  id: number | null
  status: Status | null
}

export interface Analise {
  fornecedor: ConsultaPessoa
  faturado: ConsultaPessoa
  despesas: ConsultaDespesa[]
  /** ID da conta, se esta nota deste fornecedor já foi lançada. */
  contaJaLancada: number | null
}

export interface Lancamento {
  mensagem: string
  conta: Conta
}
