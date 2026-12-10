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

Testado a partir de servidor e confirmado no GitHub Actions (workflow `diagnostico`).

| Loja | Status | Como lê | Preço usado |
|---|---|---|---|
| KaBuM | ✅ | JSON do Next.js | Pix (ou da campanha relâmpago) |
| Americanas | ✅ | API de vitrine VTEX | `spotPrice` (Pix) |
| Carrefour | ✅ | API de vitrine VTEX | `spotPrice` (Pix, -8%) |
| Fast Shop | ✅ | API de vitrine VTEX | `spotPrice` (Pix) |
| Colombo | ✅ | JSON-LD (codificado 2x) | Pix/boleto |
| Zoom | ✅ | JSON do Next.js | menor preço entre lojas (Amazon, Magalu...) |
| Havan | ✅ | cards Magento | preço do card (sem Pix separado) |
| Kalunga | ✅ | cards HTML | "à vista" do card (NÃO o JSON de analytics) |
| eFácil | ✅ | JSON do Next.js | `precoPor` (à vista)* |
| ChipArt | ✅ | JSON do Next.js | `precoVenda` (Pix) |
| Dell | ⚠️ instável | JSON por card | `dellPrice` (o Actions às vezes leva 403; quando bloqueia, a loja é pulada na rodada) |
| Samsung | ✅ | JSON-LD | preço da página |
| Amazon, Mercado Livre, Pichau, Terabyte, Magalu, Casas Bahia | ⛔ bloqueadas | — | — |
| Lenovo, Pato Loco | ⛔ sem dado no HTML (100% JavaScript) | — | — |
| Submarino, Shoptime | ➡️ viraram Americanas | — | — |

\* A listagem da eFácil vem de um índice de busca que pode atrasar alguns
minutos em relação à página do produto (vimos R$ 815,90 na lista e R$ 797,90 no
produto). Atrasa a detecção, não inventa alerta.

Amazon e Magalu aparecem indiretamente pela **Zoom** (que mostra qual loja tem o
menor preço).

**Pra tentar as bloqueadas do seu PC** (IP residencial costuma passar):

```
python -m cacador --store pichau --pages 1 --dry-run --debug --db data/teste.db
```

### Notas da KaBuM

- O preço usado é o do **Pix** (`priceWithDiscount`). Se o produto estiver numa
  campanha relâmpago (`offer`), vale o preço da campanha enquanto ela estiver
  ativa, que é o que a página mostra.
- Preço Prime é ignorado (exige assinatura).
- O "de" (`oldPrice`) da KaBuM costuma ser inflado (ex.: headset "de R$ 333 por
  R$ 59"). Nos primeiros dias, sem histórico, isso gera alertas de confiança
  **baixa**. Se incomodar, suba `desconto_sem_historico` pra 0.85.
- Produtos com `available: false` são ignorados.

## Como a rodada funciona

- **Uma thread por loja.** A pausa de 2–5s entre requisições vale dentro de
  cada site (é o que evita sobrecarregar a loja), mas as lojas rodam ao mesmo
  tempo. 12 lojas em sequência levavam 20+ min; em paralelo, ~2 min.
- **Páginas quentes + rotação.** Páginas 1–2 de cada categoria toda rodada; mais
  10 páginas fundas por loja em rodízio, até varrer o catálogo todo.
- Repo **público** = minutos de Actions ilimitados, então roda de 30 em 30 min.
  Atenção: o GitHub pausa agendamentos de repo público depois de 60 dias sem
  commit. Se os alertas sumirem, faça qualquer commit (ou rode o workflow na mão).
  Atenção: o GitHub pausa agendamentos de repo público depois de 60 dias sem
  commit. Se os alertas sumirem, faça qualquer commit (ou rode o workflow na mão).

## Telegram

Alerta com foto, botão "Abrir oferta", histórico, vendedor, outras lojas e
economia. Produtos da lista `prioridade` do `config.yaml` vêm com 🔥 e primeiro.
Quando um produto alertado volta a subir 15%+, chega um "❌ Acabou".

Comandos (lidos no começo de cada rodada, então a resposta demora até ~30 min):

| Comando | O que faz |
|---|---|
| `/desejo rtx 4070 3000` | avisa quando achar "rtx 4070" por até R$ 3.000 |
| `/lista` | mostra os desejos (e se está pausado) |
| `/remover 2` | apaga o desejo nº 2 |
| `/pausar 3h` | silêncio por 3h (aceita `30m`, `3h`, `2d`) |
| `/voltar` | acaba a pausa |
| `/preco iphone 17` | menor preço que o robô já viu disso |

O bot só obedece o `chat_id` do `config.yaml`; mensagem de qualquer outra pessoa
é ignorada. Desejos e histórico ficam no banco salvo no cache do Actions
(se o cache se perder, refaça os `/desejo`).

## Filtro de acessórios

`excluir_palavras` (qualquer lugar do título) e `excluir_se_comecar_com` (só no
começo) comparam **palavra inteira, sem acento e sem maiúscula**. Comparar
pedaço de palavra dava ruim: "capa" pegava "capa**cidade**", "case" pegava
"Show**case**". No primeiro teste com as 12 lojas, os alertas caíram de 18 pra 6
e só sobrou produto de verdade. O filtro não vale pra lista de desejos.

## Avisos

- No Mercado Livre, preço absurdo de vendedor novo e sem reputação costuma ser
  golpe. Olhe o vendedor antes de comprar.
- Loja pode cancelar pedido de erro de preço. Compre sabendo disso.
- Algumas lojas bloqueiam acesso automatizado vindo de servidor. Elas aparecem
  como BLOQUEADA no resumo; o robô não tenta contornar.
