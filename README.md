# Caçador de ofertas 🚨

Robô pessoal que varre 12 lojas de eletrônicos (tabela abaixo) atrás de preço
absurdamente baixo e avisa no Telegram. Roda sozinho de 30 em 30 min no GitHub
Actions e publica um painel com todos os produtos no GitHub Pages.

## Como ele decide que é "quase erro"

O "de R$ 2.999 por R$ 999" que a loja mostra é fácil de inflar, então o robô
monta o próprio histórico e compara com ele:

| Sinal | Quando vale | Confiança |
|---|---|---|
| Preço 50%+ abaixo da **mediana dos últimos dias** na mesma loja | depois de 2 dias de histórico | alta |
| Preço 50%+ abaixo da **loja mais barata** entre 2+ outras com o mesmo EAN | quando a loja informa o EAN e o histórico próprio não diz que é preço normal | alta/média |
| Preço 50%+ abaixo do **menor preço do mercado na Zoom**, casando pelo título | produto sem EAN que a Zoom também lista | média |
| Preço 75%+ abaixo do **"de" da própria loja** | produto ainda sem histórico | baixa |
| 💡 **Promo boa**: menor preço já visto na loja e 15%+ abaixo da mediana | não é erro, é promoção de verdade | promo (sem som) |

O casamento por título é exigente de propósito: números e palavras de modelo
(17, 256gb, pro, max, ti, super...) têm que ser **iguais**, e o resto do título
precisa bater pelo menos pela metade. "iPhone 17 Pro 256GB" nunca casa com
"iPhone 17 Pro Max 256GB". Perder um alerta é melhor que inventar um.

Queda de 95%+ vem marcada como "conferir": às vezes é erro de verdade, às
vezes é o robô que leu o número errado.

**Validação do "de" inflado.** Na Americanas 98% dos produtos têm um "de", com
desconto mediano de 32%: é marketing, não referência. Medido em 8 mil produtos
reais, TODO desconto de 75%+ só pelo "de" era capa, película, mouse de R$ 40 ou
jogo velho. Então o sinal "só o de" agora exige:
1. produto de R$ 300 pra cima (`sem_historico_preco_minimo`);
2. desconto acima do **hábito da loja** (percentil 99 do "de" naquela loja, na
   rodada) + 10 pontos: na KaBuM, que mostra até 73%, precisa de 83%+;
3. **trava de realidade**: se qualquer outra loja (ou a Zoom) vende o mesmo
   produto por um preço parecido, não é erro. Vale pra todos os sinais menos o
   histórico da própria loja.

Resultado no replay: 6 alertas lixo → 0. Erro de 70% injetado em 200 produtos
caros: o bot pega 181 quando o produto já tem histórico (o normal), e 44 quando
é a primeira vez que vê o produto (aí só tem o "de" pra comparar).

**💡 Quedas reais (promo, sem som).** A própria loja cobrava mais e baixou
15%+, é o menor preço já visto lá e nenhuma outra loja vende mais barato. Preço
real contra preço real, sem "de". Vale já com 1 dia de histórico (antes exigia
2 e o bot ficou cego nos primeiros dias). Até R$ 1.000 (`promo_preco_maximo`; Zoom fica de fora). Com 3+ na rodada vira
uma mensagem só. Medido num dia real: ~67 quedas (Harman Kardon Onyx 9 de
R$ 2.399 por R$ 949, Razer Huntsman V3 Pro pela metade...).

**Variedade.** Promo do mesmo tipo (memória, SSD, monitor...) vem no máximo
2 por rodada e 4 por dia; anúncios quase iguais do mesmo produto viram 1 (o
mais barato). Erro de preço, desejo, seguido e prioridade nunca são cortados.
Config em `alerta.variedade`.

**Cards.** Cada alerta chega como imagem no estilo post (foto num card branco,
preço gigante em verde, selo "R$ X a menos", "em vez de R$ Y" riscado) e o
resumo das quedas vira "Os N achados saem por R$ X". A comparação é sempre do
MESMO produto, antes x agora. Fonte Inter Display (OFL, em `cacador/fontes/`).
`telegram.cards: false` volta pra foto da loja.

**Irmãs na mesma loja.** "iPhone 17 256GB Azul" a R$ 2.999 e o Preto a
R$ 6.999 na mesma loja é erro de cadastro clássico, e dá pra ver no 1º dia
(os dois são preços que a loja cobra AGORA, não o "de"). Regra dura: tirando a
cor, o título tem que ter exatamente as mesmas palavras; título idêntico não
conta (Dell "Pro 16" i3 x i9), nem "Par de", "Kit", usado, S26 x S26+. Só de
R$ 300 pra cima (`irmas_preco_minimo`). No replay com 8 mil produtos: 0 alarme falso.

**Reconferência.** Antes de mandar erro (alta/média/conferir), o bot abre a
página do produto uma vez: se esgotou ou o preço já subiu mais de 25%, não
manda. Se não der pra ler a página (Havan, Kalunga, Samsung, ChipArt não
publicam o preço no JSON-LD), manda com "⚠️ não consegui reconferir". Nas
outras 7 lojas testadas o preço da página bateu certinho. Config em
`alerta.reconferir`.

Por que a loja **mais barata** e não a média: uma loja sozinha cobrando o
triplo (a Colombo vendia uma cadeira de R$ 787 por R$ 2.399,99) fazia produto
normal parecer erro. Erro de preço é estar muito abaixo de quem vende mais
barato. E se a Zoom conhece o produto e o preço não está bem abaixo do menor
preço de lá, os sinais fracos (outras lojas, "de") são descartados.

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
| WAZ | ✅ novo | API de vitrine VTEX (só disponíveis) | `spotPrice` (Pix, ~15% off) |
| Fujioka | ✅ novo | API de vitrine VTEX (só disponíveis) | `spotPrice` (Pix, ~7% off) |
| Sam's Club | ✅ novo | API de vitrine VTEX (só disponíveis) | preço de **sócio** (precisa ser membro) |
| Motorola | ✅ novo | API de vitrine VTEX (só disponíveis) | `spotPrice` (Pix) |
| Lojas MM | ✅ novo | API de vitrine VTEX (só disponíveis) | `spotPrice` (Pix) |
| Amazon, Mercado Livre, Pichau, Terabyte, Magalu, Casas Bahia | ⛔ bloqueadas | — | — |
| Lenovo, Pato Loco | ⛔ sem dado no HTML (100% JavaScript) | — | — |
| Le Biscuit, Gazin, Ponto, Extra, Mercadão | ⛔ bloqueiam servidor (403) | — | — |
| Brastemp, Consul, Philco, Polishop, Atacadão | ➖ VTEX, mas sem eletrônico relevante | — | — |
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

**Plantão (100% independente).** Cada rodada caça as ofertas (~3 min), fica
escutando o Telegram até fechar ~30 min (comando respondido em ~1s, com o banco
de preços à mão) e dispara a próxima rodada sozinha. Não depende de PC nem do
cron do GitHub (que vira só rede de segurança). Se a caçada quebrar, a próxima
rodada ainda espera fechar os 30 min, então um erro nunca vira loop em cima das
lojas.

⚠️ Isso ocupa uma máquina do GitHub quase o tempo todo, e os termos do GitHub
Actions não gostam de uso "servidor". Se o GitHub reclamar, mude
`plantao.ativo` pra `false`: volta a ser rodada de 3 min a cada 30 pelo cron.
Pra parar a corrente na hora: Actions > a rodada em andamento > *Cancel workflow*.

- **Uma thread por loja.** A pausa de 2–5s entre requisições vale dentro de
  cada site (é o que evita sobrecarregar a loja), mas as lojas rodam ao mesmo
  tempo. 12 lojas em sequência levavam 20+ min; em paralelo, ~2 min.
- **Páginas quentes + rotação.** Páginas 1–2 de cada categoria toda rodada; mais
  10 páginas fundas por loja em rodízio, até varrer o catálogo todo.
- Repo **público** = minutos de Actions ilimitados, então roda de 30 em 30 min.
- O GitHub desliga agendamentos de repo público depois de 60 dias sem commit.
  O workflow `manter-vivo` faz um commit por mês (`estado/keepalive.txt`) só pra
  isso não acontecer.

## Telegram

Alerta com foto, botão "Abrir oferta", histórico, vendedor, outras lojas e
economia. Produtos da lista `prioridade` do `config.yaml` vêm com 🔥 e primeiro.
Quando um produto alertado volta a subir 15%+, chega um "❌ Acabou".

**Som:** só toca pra confiança alta/média/conferir, prioridade, desejo e produto
seguido. Os de confiança baixa (só o "de" da loja) chegam **juntos numa mensagem
só**, sem foto e sem som. A promo boa 💡 chega com foto, mas sem som.

Comandos (lidos no começo de cada rodada, então a resposta demora até ~30 min).
Colinha separada: [COMANDOS.md](COMANDOS.md). Quer resposta **na hora**? Liga o ouvinte no PC: [OUVINTE.md](OUVINTE.md).

| Comando | O que faz |
|---|---|
| `/desejo rtx 4070 3000` | avisa quando achar "rtx 4070" por até R$ 3.000 |
| `/lista` | mostra os desejos (e se está pausado) |
| `/remover 2` | apaga o desejo nº 2 |
| `/pausar 3h` | silêncio por 3h (aceita `30m`, `3h`, `2d`) |
| `/voltar` | acaba a pausa |
| `/preco iphone 17` | menor preço que o robô já viu disso + gráfico de 30 dias |
| `/top` | as 10 maiores quedas de hoje |
| `/seguir <link>` | vigia esse produto e avisa **qualquer** queda (só lojas que funcionam) |
| `/parar 1` | para de seguir o nº 1 do `/lista` |
| `/ignorar soundbar` | nunca mais alerta nada com "soundbar" (`/ignorar` sozinho lista) |
| `/liberar soundbar` | desfaz o `/ignorar` |
| `/minimo 300` | só alerta produto de R$ 300 pra cima (`/minimo 0` desliga) |

O bot só obedece o `chat_id` do `config.yaml`; mensagem de qualquer outra pessoa
é ignorada.

**Backup:** o histórico de preços fica no cache do Actions. O que você configurou
pelo Telegram (desejos, seguidos, `/ignorar`, `/minimo`) também vai pra
`estado/usuario.json`, commitado pelo próprio workflow quando muda. Se o cache
sumir, o robô restaura dali. ⚠️ O repo é público, então esse arquivo também é:
qualquer um vê seus desejos e links seguidos. Nada de dado pessoal vai lá.

## Painel (GitHub Pages)

A cada rodada o robô gera um site estático em `site/` e publica no Pages:
tema escuro com cards e fotos, busca, filtro por loja e faixa de preço,
ordenação (mais abaixo da mediana, maior queda em 24h, preço, nome), gráfico de
30 dias por produto (passa o dedo/mouse pra ver o preço do dia, ou "ver como
tabela"), maiores quedas do dia, alertas recentes e status de cada loja.

Pra ligar (uma vez só): **Settings > Pages > Build and deployment > Source:
GitHub Actions**. O endereço fica `https://gushrsgh.github.io/cacador-ofertas/`.

Pra ver local: `python -m cacador --dry-run --painel site` e depois
`python -m http.server -d site`.

## Filtro de acessórios

`excluir_palavras` (qualquer lugar do título) e `excluir_se_comecar_com` (só no
começo) comparam **palavra inteira, sem acento e sem maiúscula**. Comparar
pedaço de palavra dava ruim: "capa" pegava "capa**cidade**", "case" pegava
"Show**case**". No primeiro teste com as 12 lojas, os alertas caíram de 18 pra 6
e só sobrou produto de verdade. Vale também pra lista de desejos, a não ser que
a palavra esteja no próprio desejo (`/desejo capa iphone 17 100` acha capa).

## Avisos

- No Mercado Livre, preço absurdo de vendedor novo e sem reputação costuma ser
  golpe. Olhe o vendedor antes de comprar.
- Loja pode cancelar pedido de erro de preço. Compre sabendo disso.
- Algumas lojas bloqueiam acesso automatizado vindo de servidor. Elas aparecem
  como BLOQUEADA no resumo; o robô não tenta contornar.
