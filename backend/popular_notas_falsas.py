"""Popula o banco com notas fiscais FALSAS (contas a pagar) para testar o projeto.

Uso (a partir da pasta backend/, com o DATABASE_URL do .env apontando para o banco):

    python popular_notas_falsas.py                 # completa ate 150 notas falsas
    python popular_notas_falsas.py --quantidade 200
    python popular_notas_falsas.py --limpar        # remove so o que este script criou

O que cria, seguindo as regras do sistema:
- fornecedores e faturados (CNPJ/CPF com digitos verificadores validos; se o documento
  ja existir no banco, ele e reaproveitado);
- contas a pagar (T001) com 1 ou mais categorias de despesa JA EXISTENTES, parcelas (T002)
  de vencimentos distintos cuja soma e o total, e itens (T003) com quantidade x valor
  unitario = valor total do item; o total da nota e a soma dos itens;
- numeros de nota no formato 999.000.001, 999.000.002... (o prefixo 999. identifica as
  notas falsas: e por ele que --limpar as encontra). Rodar de novo so completa a quantidade.

A semente fixa (--semente) gera sempre os mesmos dados, para testes repetiveis.
"""

import argparse
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

from sqlalchemy import delete, func, select  # noqa: E402

import banco  # noqa: E402
from agents.agent3.Agent3 import VetorDocumento  # noqa: E402  (registra a tabela dos vetores do RAG)
from tabelas import (  # noqa: E402
    Classificacao,
    ItemContas,
    MovimentoContas,
    Pessoa,
    Status,
    TipoClassificacao,
    TipoMovimento,
    TipoPessoa,
)

PREFIXO_NOTA = "999."
INICIO = date(2025, 1, 6)
FIM = date(2026, 11, 27)
CENTAVO = Decimal("0.01")

# ---------------------------------------------------------------------------
# Documentos validos
# ---------------------------------------------------------------------------


def _digito(digitos: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def gerar_cnpj(base: int, filial: int = 1) -> str:
    d = [int(c) for c in f"{base:08d}{filial:04d}"]
    d.append(_digito(d, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    d.append(_digito(d, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]))
    s = "".join(map(str, d))
    return f"{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}"


def gerar_cpf(base: int) -> str:
    d = [int(c) for c in f"{base:09d}"]
    d.append(_digito(d, [10, 9, 8, 7, 6, 5, 4, 3, 2]))
    d.append(_digito(d, [11, 10, 9, 8, 7, 6, 5, 4, 3, 2]))
    s = "".join(map(str, d))
    return f"{s[:3]}.{s[3:6]}.{s[6:9]}-{s[9:]}"


# ---------------------------------------------------------------------------
# Catalogo: itens por categoria (descricao, unidade, (qtd min, max, casas), (preco min, max))
# ---------------------------------------------------------------------------

Item = tuple[str, str, tuple[float, float, int], tuple[float, float]]

INSUMOS = "INSUMOS AGRÍCOLAS"
MANUTENCAO = "MANUTENÇÃO E OPERAÇÃO"
RH = "RECURSOS HUMANOS"
SERVICOS = "SERVIÇOS OPERACIONAIS"
INFRA = "INFRAESTRUTURA E UTILIDADES"
ADMIN = "ADMINISTRATIVAS"
SEGUROS = "SEGUROS E PROTEÇÃO"
IMPOSTOS = "IMPOSTOS E TAXAS"
INVEST = "INVESTIMENTOS"

CATALOGO: dict[str, list[Item]] = {
    INSUMOS: [
        ("SEMENTE DE SOJA TMG 7063 IPRO", "SC", (20, 300, 0), (280, 420)),
        ("SEMENTE DE MILHO HIBRIDO 30F35", "SC", (10, 120, 0), (520, 780)),
        ("FERTILIZANTE NPK 04-14-08", "TN", (4, 60, 1), (3200, 3900)),
        ("UREIA 45% N", "TN", (3, 40, 1), (2800, 3500)),
        ("CLORETO DE POTASSIO KCL", "TN", (3, 40, 1), (3000, 3700)),
        ("CALCARIO DOLOMITICO", "TN", (20, 150, 1), (130, 200)),
        ("HERBICIDA GLIFOSATO 480 SL", "L", (50, 800, 0), (22, 38)),
        ("FUNGICIDA TEBUCONAZOL 200 EC", "L", (20, 300, 0), (65, 140)),
        ("INSETICIDA LAMBDA-CIALOTRINA", "L", (20, 250, 0), (48, 110)),
        ("ADJUVANTE ESPALHANTE ADESIVO", "L", (10, 120, 0), (18, 40)),
    ],
    MANUTENCAO: [
        ("OLEO DIESEL S10", "L", (300, 6000, 0), (5.8, 6.95)),
        ("GASOLINA COMUM", "L", (40, 400, 0), (6.1, 7.2)),
        ("OLEO LUBRIFICANTE 15W40 BALDE 20L", "BD", (1, 10, 0), (380, 560)),
        ("GRAXA DE POLIUREIA MP SD 400G", "UN", (4, 40, 0), (22, 38)),
        ("KIT DA BUCHA", "PC", (1, 3, 0), (900, 1500)),
        ("ROLAMENTO DE ESFERAS", "PC", (1, 8, 0), (120, 720)),
        ("PARAFUSO SEXTAVADO M10 X 50", "UN", (10, 200, 0), (1.2, 4.5)),
        ("PARAFUSO FLANGEADO M12 X 40", "UN", (10, 150, 0), (1.8, 5.5)),
        ("PARAFUSO CABECA ABAULADA M8", "UN", (20, 300, 0), (0.6, 2.2)),
        ("PORCA SEXTAVADA M10", "UN", (20, 300, 0), (0.4, 1.5)),
        ("ARRUELA LISA M10", "UN", (50, 500, 0), (0.1, 0.6)),
        ("FILTRO DE OLEO MOTOR", "UN", (1, 10, 0), (45, 160)),
        ("FILTRO DE AR PRIMARIO", "UN", (1, 6, 0), (120, 420)),
        ("CORREIA EM V B-75", "UN", (1, 8, 0), (35, 120)),
        ("PNEU AGRICOLA 18.4-34", "UN", (1, 4, 0), (4500, 9000)),
        ("BICO PULVERIZADOR LEQUE", "UN", (5, 60, 0), (9, 32)),
        ("MANGUEIRA HIDRAULICA 1/2", "M", (3, 40, 0), (28, 75)),
        ("ELETRODO DE SOLDA 6013", "KG", (2, 30, 0), (22, 38)),
        ("CORRENTE DE ROLOS ASA 80", "M", (1, 15, 0), (95, 210)),
    ],
    RH: [
        ("DIARIA DE TRABALHADOR RURAL", "DIA", (5, 60, 0), (120, 190)),
        ("OPERADOR DE MAQUINAS TEMPORARIO", "DIA", (5, 40, 0), (220, 340)),
        ("MAO DE OBRA PARA COLHEITA MANUAL", "DIA", (10, 80, 0), (130, 200)),
    ],
    SERVICOS: [
        ("COLHEITA TERCEIRIZADA DE SOJA", "HA", (50, 500, 0), (180, 260)),
        ("PULVERIZACAO TERRESTRE", "HA", (50, 600, 0), (14, 28)),
        ("PULVERIZACAO AEREA", "HA", (60, 800, 0), (30, 52)),
        ("SECAGEM DE GRAOS", "TN", (40, 600, 1), (38, 65)),
        ("ARMAZENAGEM DE GRAOS", "TN", (40, 800, 1), (22, 48)),
        ("FRETE DE FERTILIZANTE", "TN", (10, 120, 1), (85, 170)),
        ("FRETE DE GRAOS", "TN", (20, 300, 1), (70, 150)),
    ],
    INFRA: [
        ("ENERGIA ELETRICA CONSUMO", "KWH", (3000, 20000, 0), (0.72, 1.02)),
        ("CIMENTO CP II 50KG", "SC", (20, 200, 0), (34, 48)),
        ("TUBO PVC 100MM", "BR", (10, 60, 0), (62, 112)),
        ("ARAME FARPADO ROLO 500M", "RL", (2, 20, 0), (380, 560)),
        ("MOURAO DE EUCALIPTO TRATADO", "UN", (20, 200, 0), (28, 55)),
        ("TELHA DE FIBROCIMENTO 2,44M", "UN", (20, 150, 0), (62, 105)),
        ("REGISTRO E CONEXOES HIDRAULICAS", "KIT", (2, 25, 0), (45, 180)),
    ],
    ADMIN: [
        ("HONORARIOS CONTABEIS MENSAIS", "MES", (1, 1, 0), (1200, 2600)),
        ("HONORARIOS AGRONOMICOS - RECEITUARIO E ACOMPANHAMENTO", "UN", (1, 1, 0), (800, 3200)),
        ("HONORARIOS ADVOCATICIOS", "UN", (1, 1, 0), (1500, 5000)),
        ("TARIFA BANCARIA E JUROS DE CONTA", "UN", (1, 1, 0), (90, 780)),
    ],
    SEGUROS: [
        ("SEGURO AGRICOLA - SAFRA", "UN", (1, 1, 0), (4000, 26000)),
        ("SEGURO DE MAQUINAS E VEICULOS", "UN", (1, 1, 0), (2200, 11000)),
        ("SEGURO PRESTAMISTA", "UN", (1, 1, 0), (900, 4800)),
    ],
    IMPOSTOS: [
        ("ITR - IMPOSTO TERRITORIAL RURAL", "UN", (1, 1, 0), (900, 6500)),
        ("IPVA CAMINHONETE", "UN", (1, 1, 0), (1800, 4200)),
        ("IPTU", "UN", (1, 1, 0), (600, 3200)),
        ("CCIR - INCRA", "UN", (1, 1, 0), (180, 520)),
    ],
    INVEST: [
        ("TRATOR AGRICOLA 140CV", "UN", (1, 1, 0), (320000, 540000)),
        ("PLANTADEIRA 24 LINHAS", "UN", (1, 1, 0), (110000, 240000)),
        ("PULVERIZADOR AUTOPROPELIDO", "UN", (1, 1, 0), (480000, 780000)),
        ("CARRETA AGRICOLA BASCULANTE", "UN", (1, 2, 0), (42000, 88000)),
        ("CAMINHONETE DIESEL 4X4", "UN", (1, 1, 0), (230000, 330000)),
    ],
}

# Peso de cada categoria no sorteio das notas e quantidade de itens por nota.
PESOS = {
    MANUTENCAO: 30, INSUMOS: 22, SERVICOS: 12, INFRA: 10, ADMIN: 8,
    RH: 6, SEGUROS: 4, IMPOSTOS: 4, INVEST: 4,
}
ITENS_POR_NOTA = {
    MANUTENCAO: (1, 5), INSUMOS: (1, 4), SERVICOS: (1, 3), INFRA: (1, 4), ADMIN: (1, 2),
    RH: (1, 2), SEGUROS: (1, 2), IMPOSTOS: (1, 1), INVEST: (1, 2),
}

# (razao social, fantasia, base do CNPJ, categorias que fornece). O primeiro e o
# fornecedor do exemplo do README (CNPJ real da nota de teste): se ja existir, e reaproveitado.
FORNECEDORES: list[tuple[str, str, str | int, list[str]]] = [
    ("IGUACU MAQUINAS AGRICOLAS LTDA", "IGUACU MAQUINAS", "33.656.729/0023-85", [MANUTENCAO]),
    ("AGRO CENTRO SUL INSUMOS LTDA", "AGRO CENTRO SUL", 11200301, [INSUMOS]),
    ("CAMPO FORTE FERTILIZANTES S/A", "CAMPO FORTE", 11200402, [INSUMOS]),
    ("SEMENTES VALE VERDE LTDA", "VALE VERDE SEMENTES", 11200503, [INSUMOS]),
    ("AUTO PECAS E PARAFUSOS RIO VERDE LTDA", "PARAFUSOS RIO VERDE", 11200604, [MANUTENCAO]),
    ("POSTO CERRADO COMBUSTIVEIS LTDA", "POSTO CERRADO", 11200705, [MANUTENCAO]),
    ("PNEUS E FILTROS PLANALTO LTDA", "PLANALTO PNEUS", 11200806, [MANUTENCAO]),
    ("FERRAGENS SANTA LUZIA LTDA", "SANTA LUZIA FERRAGENS", 11200907, [MANUTENCAO, INFRA]),
    ("TRANSPORTADORA ESTRELA DO SUL LTDA", "ESTRELA DO SUL", 11201008, [SERVICOS]),
    ("COLHEITAS E SERVICOS AGRICOLAS GOIAS LTDA", "COLHEITAS GOIAS", 11201109, [SERVICOS]),
    ("ARMAZENS GRAOS DO CERRADO S/A", "GRAOS DO CERRADO", 11201210, [SERVICOS]),
    ("COOPERATIVA DE ENERGIA RURAL VALE DO RIO VERDE", "ENERGIA RURAL VALE", 11201311, [INFRA]),
    ("MATERIAIS DE CONSTRUCAO BOM PASTOR LTDA", "BOM PASTOR", 11201412, [INFRA]),
    ("ESCRITORIO CONTABIL FIDELIDADE S/C LTDA", "FIDELIDADE CONTABIL", 11201513, [ADMIN]),
    ("AGRONOMIA CONSULTORIA CAMPO LTDA", "CAMPO CONSULTORIA", 11201614, [ADMIN]),
    ("AGENCIA DE SEGUROS PROTEGE AGRO LTDA", "PROTEGE AGRO", 11201715, [SEGUROS]),
    ("MAO DE OBRA RURAL TEMPORARIA LTDA", "RURAL TEMPORARIA", 11201816, [RH]),
    ("PREFEITURA MUNICIPAL DE RIO VERDE", "PREFEITURA", 11201917, [IMPOSTOS]),
    ("SECRETARIA DA FAZENDA - TRIBUTOS RURAIS", "FAZENDA TRIBUTOS", 11202018, [IMPOSTOS]),
    ("REVENDA DE MAQUINAS TERRA FIRME LTDA", "TERRA FIRME MAQUINAS", 11202119, [INVEST]),
]

FATURADOS: list[tuple[str, int]] = [
    ("JOAO CARLOS PEREIRA", 123456001),
    ("MARIA APARECIDA SOUZA", 123456002),
    ("ANTONIO RIBEIRO DE LIMA", 123456003),
]


def arredondar(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Cadastros
# ---------------------------------------------------------------------------


def obter_pessoa(sessao, tipo: TipoPessoa, razao: str, fantasia: str | None, documento: str) -> Pessoa:
    pessoa = sessao.scalar(
        select(Pessoa).where(Pessoa.tipo == tipo, Pessoa.documento == documento)
    )
    if pessoa is None:
        pessoa = Pessoa(
            tipo=tipo, razaoSocial=razao, fantasia=fantasia, documento=documento,
            status=Status.ATIVO,
        )
        sessao.add(pessoa)
        sessao.flush()
    return pessoa


def documentos_falsos() -> tuple[list[str], list[str]]:
    cnpjs = [b if isinstance(b, str) else gerar_cnpj(b) for _, _, b, _ in FORNECEDORES]
    return cnpjs, [gerar_cpf(b) for _, b in FATURADOS]


# ---------------------------------------------------------------------------
# Geracao das notas
# ---------------------------------------------------------------------------


def sortear_itens(rng: random.Random, categoria: str, quantidade: int) -> list[tuple]:
    escolhidos = rng.sample(CATALOGO[categoria], min(quantidade, len(CATALOGO[categoria])))
    itens = []
    for descricao, unidade, (qmin, qmax, casas), (pmin, pmax) in escolhidos:
        if casas:
            qtd = Decimal(str(round(rng.uniform(qmin, qmax), casas)))
        else:
            qtd = Decimal(rng.randint(int(qmin), int(qmax)))
        preco = arredondar(Decimal(str(rng.uniform(pmin, pmax))))
        if preco == 0:
            preco = CENTAVO
        itens.append((descricao, unidade, qtd, preco, arredondar(qtd * preco)))
    return itens


def dividir(total: Decimal, partes: int) -> list[Decimal]:
    base = (total / partes).quantize(CENTAVO, rounding="ROUND_DOWN")
    valores = [base] * partes
    valores[-1] = total - base * (partes - 1)
    return valores


def numero_de_parcelas(rng: random.Random, total: Decimal) -> int:
    if total > 20000:
        return rng.choice([1, 2, 3, 4, 5, 6])
    return rng.choices([1, 2, 3], weights=[60, 25, 15])[0]


def data_aleatoria(rng: random.Random) -> date:
    return INICIO + timedelta(days=rng.randint(0, (FIM - INICIO).days))


def criar_notas(sessao, quantidade: int, semente: int) -> dict[str, int]:
    rng = random.Random(semente)
    categorias = {
        c.descricao: c
        for c in sessao.scalars(
            select(Classificacao).where(Classificacao.tipo == TipoClassificacao.DESPESA)
        )
    }
    faltando = [c for c in CATALOGO if c not in categorias]
    if faltando:
        raise SystemExit(f"Categorias de despesa não encontradas no banco: {', '.join(faltando)}")

    fornecedores = [
        (obter_pessoa(
            sessao, TipoPessoa.FORNECEDOR, razao, fantasia,
            base if isinstance(base, str) else gerar_cnpj(base),
        ), cats)
        for razao, fantasia, base, cats in FORNECEDORES
    ]
    faturados = [
        obter_pessoa(sessao, TipoPessoa.FATURADO, nome, None, gerar_cpf(base))
        for nome, base in FATURADOS
    ]

    ultimo = sessao.scalar(
        select(func.max(MovimentoContas.numeroNotaFiscal)).where(
            MovimentoContas.numeroNotaFiscal.like(f"{PREFIXO_NOTA}%")
        )
    )
    proximo = int(ultimo.replace(".", "")) - 999_000_000 + 1 if ultimo else 1
    # Avanca a sequencia do sorteio, para rodadas seguintes nao repetirem as anteriores.
    for _ in range((proximo - 1) * 12):
        rng.random()

    por_categoria: dict[str, int] = {}
    nomes = list(PESOS)
    pesos = list(PESOS.values())
    for _ in range(quantidade):
        principal = rng.choices(nomes, weights=pesos)[0]
        candidatos = [(f, c) for f, c in fornecedores if principal in c]
        fornecedor, cats_fornecedor = rng.choice(candidatos)

        # Fornecedores de duas categorias podem vender as duas na mesma nota (~25%).
        usadas = [principal]
        if len(cats_fornecedor) > 1 and rng.random() < 0.25:
            usadas = list(cats_fornecedor)

        itens = []
        for categoria in usadas:
            minimo, maximo = ITENS_POR_NOTA[categoria]
            itens += sortear_itens(rng, categoria, rng.randint(minimo, maximo))
        total = sum((i[4] for i in itens), Decimal(0))

        emissao = data_aleatoria(rng)
        n = rng.choice(faturados)
        numero = f"{PREFIXO_NOTA}{proximo // 1000:03d}.{proximo % 1000:03d}"
        proximo += 1

        movimento = MovimentoContas(
            tipo=TipoMovimento.APAGAR,
            numeroNotaFiscal=numero,
            dataEmissao=emissao,
            descricao="; ".join(i[0] for i in itens),
            valorTotal=total,
            idFornecedorCliente=fornecedor.idPessoas,
            idFaturado=n.idPessoas,
            status=Status.ATIVO,
        )
        movimento.classificacoes = [categorias[c] for c in usadas]
        for ordem, (descricao, unidade, qtd, preco, valor) in enumerate(itens, start=1):
            movimento.itens.append(
                ItemContas(
                    numero=ordem, descricao=descricao, unidade=unidade,
                    quantidade=qtd, valorUnitario=preco, valorTotal=valor,
                )
            )

        partes = numero_de_parcelas(rng, total)
        valores = dividir(total, partes)
        vencimento = emissao + timedelta(days=rng.randint(10, 45))
        from tabelas import ParcelaContas  # noqa: PLC0415

        for i, valor in enumerate(valores, start=1):
            movimento.parcelas.append(
                ParcelaContas(
                    identificacao="ÚNICA" if partes == 1 else f"{i}/{partes}",
                    dataVencimento=vencimento,
                    valorParcela=valor,
                )
            )
            vencimento += timedelta(days=30)

        sessao.add(movimento)
        for c in usadas:
            por_categoria[c] = por_categoria.get(c, 0) + 1
    sessao.flush()
    return por_categoria


def limpar(sessao) -> tuple[int, int]:
    """Remove as notas falsas (e seus itens/parcelas) e as pessoas falsas que ficaram sem uso."""
    ids = list(
        sessao.scalars(
            select(MovimentoContas.idMovimentoContas).where(
                MovimentoContas.numeroNotaFiscal.like(f"{PREFIXO_NOTA}%")
            )
        )
    )
    if ids:
        # vetores do RAG dos itens que vao embora
        ids_itens = list(
            sessao.scalars(select(ItemContas.idItemContas).where(ItemContas.idMovimentoContas.in_(ids)))
        )
        chaves = [f"item:{i}" for i in ids_itens]
        for pedaco in range(0, len(chaves), 500):
            sessao.execute(
                delete(VetorDocumento).where(
                    VetorDocumento.chaveDocumento.in_(chaves[pedaco : pedaco + 500])
                )
            )
        for movimento in sessao.scalars(
            select(MovimentoContas).where(MovimentoContas.idMovimentoContas.in_(ids))
        ):
            movimento.classificacoes = []
            sessao.delete(movimento)  # itens e parcelas saem em cascata
        sessao.flush()

    cnpjs, cpfs = documentos_falsos()
    # O fornecedor do exemplo do README pode ser cadastro real do usuario: nao e removido.
    cnpjs = [c for c in cnpjs if c != "33.656.729/0023-85"]
    removidas = 0
    for tipo, docs in ((TipoPessoa.FORNECEDOR, cnpjs), (TipoPessoa.FATURADO, cpfs)):
        for pessoa in sessao.scalars(
            select(Pessoa).where(Pessoa.tipo == tipo, Pessoa.documento.in_(docs))
        ):
            em_uso = sessao.scalar(
                select(func.count()).select_from(MovimentoContas).where(
                    (MovimentoContas.idFornecedorCliente == pessoa.idPessoas)
                    | (MovimentoContas.idFaturado == pessoa.idPessoas)
                )
            )
            if not em_uso:
                sessao.delete(pessoa)
                removidas += 1
    return len(ids), removidas


def main() -> None:
    ap = argparse.ArgumentParser(description="Popula o banco com notas fiscais falsas.")
    ap.add_argument("--quantidade", type=int, default=150, help="total de notas falsas (padrão 150)")
    ap.add_argument("--semente", type=int, default=2026, help="semente do sorteio (padrão 2026)")
    ap.add_argument("--limpar", action="store_true", help="remove as notas falsas e sai")
    args = ap.parse_args()

    banco.criar_tabelas()
    with banco.SessionLocal() as sessao:
        if args.limpar:
            notas, pessoas = limpar(sessao)
            sessao.commit()
            print(f"Removidas {notas} notas falsas e {pessoas} cadastros falsos sem uso.")
            return

        existentes = sessao.scalar(
            select(func.count()).select_from(MovimentoContas).where(
                MovimentoContas.numeroNotaFiscal.like(f"{PREFIXO_NOTA}%")
            )
        )
        criar = args.quantidade - existentes
        if criar <= 0:
            print(f"Já existem {existentes} notas falsas (meta: {args.quantidade}). Nada a fazer.")
            return
        por_categoria = criar_notas(sessao, criar, args.semente + existentes)
        sessao.commit()

    print(f"Criadas {criar} notas falsas (total agora: {existentes + criar}).")
    for categoria, n in sorted(por_categoria.items(), key=lambda x: -x[1]):
        print(f"  {n:3d}  {categoria}")
    print("Para o RAG: a 1ª consulta com embeddings indexa os itens novos (pode demorar).")


if __name__ == "__main__":
    main()
