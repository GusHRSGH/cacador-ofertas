# Caçador de ofertas 🚨

Robô pessoal que varre Amazon, Mercado Livre, KaBuM, Pichau, Terabyte, Magalu
e Casas Bahia atrás de eletrônicos com preço absurdamente baixo e avisa no
Telegram. Roda sozinho de hora em hora no GitHub Actions.

## Como ele decide que é "quase erro"

O "de R$ 2.999 por R$ 999" que a loja mostra é fácil de inflar, então o robô
monta o próprio histórico e compara com ele:

| Sinal | Quando vale | Confiança |
|---|---|---|
| Preço 50%+ abaixo da **mediana dos últimos dias** na mesma loja | depois de 2 dias de histórico | alta |
| Preço 50%+ abaixo do **mesmo EAN em outras lojas** | quando a loja informa o EAN | alta/média |
| Preço 75%+ abaixo do **"de" da própria loja** | produto ainda sem histórico | baixa |

Queda de 95%+ vem marcada como "conferir": às vezes é erro de verdade, às
vezes é o robô que leu o número errado.

Mediana em vez de média porque um dia de promoção (ou um erro anterior) não
puxa a referência.

## Rodar local

```
pip install -r requirements.txt
python -m cacador --dry-run                 # roda tudo e só imprime
python -m cacador --store kabum --pages 1 --dry-run --debug
pytest -q
```

## Configurar

Tudo em `config.yaml`: limites de desconto, preço mínimo, palavras excluídas,
lojas e URLs. A calibragem inicial das lojas está descrita no `CLAUDE.md`.

## Status das lojas (calibragem de 10/12/2026)

Testado a partir de um servidor na nuvem e **confirmado de dentro do GitHub
Actions** (workflow `diagnostico`). Na Pichau, o Actions recebe 403 com uma
página "Site em Manutenção"; nos outros, o mesmo bloqueio da tabela.

Pra repetir o teste: Actions → diagnostico → Run workflow. O HTML baixado fica
como artefato `debug-html` por 7 dias.

| Loja | Status | Detalhe |
|---|---|---|
| KaBuM | ✅ calibrada | 100 produtos/página, paginação ok, preços conferidos na página do produto |
| Amazon | ⛔ bloqueada | HTTP 503 "Algo deu errado" (anti-bot) |
| Mercado Livre | ⛔ bloqueada | HTTP 200, mas é a tela "acesse sua conta". A API oficial (`api.mercadolibre.com`) exige app cadastrado com OAuth |
| Pichau | ⛔ bloqueada | desafio Cloudflare ("Just a moment...") |
| Terabyte | ⛔ bloqueada | desafio Cloudflare ("Just a moment...") |
| Magalu | ⛔ bloqueada | HTTP 403 "Não é possível acessar a página" |
| Casas Bahia | ⛔ bloqueada | HTTP 403 "Ops! Algo deu errado" |

As bloqueadas estão com `ativo: false` e os parsers delas **não foram
calibrados**, porque não deu pra ver o HTML real. O robô não tenta contornar
bloqueio.

**Pra tentar do seu PC** (IP residencial costuma passar):

```
python -m cacador --store pichau --pages 1 --dry-run --debug --db data/teste.db
```

`--store` roda a loja mesmo com `ativo: false`. Se vier HTML de produto em
`debug/`, dá pra calibrar o parser a partir dele.

### Notas da KaBuM

- O preço usado é o do **Pix** (`priceWithDiscount`). Se o produto estiver numa
  campanha relâmpago (`offer`), vale o preço da campanha enquanto ela estiver
  ativa, que é o que a página mostra.
- Preço Prime é ignorado (exige assinatura).
- O "de" (`oldPrice`) da KaBuM costuma ser inflado (ex.: headset "de R$ 333 por
  R$ 59"). Nos primeiros dias, sem histórico, isso gera alertas de confiança
  **baixa**. Se incomodar, suba `desconto_sem_historico` pra 0.85.
- Produtos com `available: false` são ignorados.

## Custo no GitHub Actions

Uma rodada (só KaBuM, 2 páginas × 6 categorias = 1.200 produtos) leva ~1 min.
De hora em hora dá ~720 min/mês, dentro dos 2.000 grátis de repo privado. Repo
privado também não sofre a regra de "desliga o agendamento após 60 dias sem
commit", que vale só pra repo público.

## Avisos

- No Mercado Livre, preço absurdo de vendedor novo e sem reputação costuma ser
  golpe. Olhe o vendedor antes de comprar.
- Loja pode cancelar pedido de erro de preço. Compre sabendo disso.
- Algumas lojas bloqueiam acesso automatizado vindo de servidor. Elas aparecem
  como BLOQUEADA no resumo; o robô não tenta contornar.
