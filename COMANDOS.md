# Comandos do bot no Telegram 🤖

O bot lê os comandos **no começo de cada rodada** (de 30 em 30 min), então a
resposta pode demorar até ~30 min. Ele só obedece o seu chat: comando de
qualquer outra pessoa é ignorado.

Esses comandos também aparecem no menu do Telegram quando você digita `/`.

Com o **ouvinte** ligado no seu PC a resposta chega na hora: veja [OUVINTE.md](OUVINTE.md).

## Lista de desejos
| Comando | O que faz |
|---|---|
| `/desejo rtx 4070 3000` | avisa quando achar "rtx 4070" por até R$ 3.000 |
| `/remover 2` | apaga o desejo nº 2 (número no `/lista`) |

## Seguir produto
| Comando | O que faz |
|---|---|
| `/seguir <link>` | vigia o produto e avisa **qualquer** queda (só lojas que o robô consegue ler) |
| `/parar 1` | para de seguir o nº 1 (número no `/lista`) |

## Ver o que está configurado
| Comando | O que faz |
|---|---|
| `/status` | tô vivo? última rodada, quantos produtos li, lojas fora do ar |
| `/lista` | desejos, produtos seguidos, palavras ignoradas, mínimo e se está pausado |

## Consultar preço
| Comando | O que faz |
|---|---|
| `/preco iphone 17` | menor preço já visto + gráfico de 30 dias |
| `/top` | as 10 maiores quedas de hoje |

## Filtros
| Comando | O que faz |
|---|---|
| `/ignorar soundbar` | nunca mais alerta nada com essa palavra (`/ignorar` sozinho lista) |
| `/liberar soundbar` | desfaz o `/ignorar` |
| `/minimo 300` | só alerta produto de R$ 300 pra cima (`/minimo 0` desliga) |
| `/maximo 500` | só alerta produto até R$ 500 (`/maximo 0` desliga). Desejos e seguidos não são afetados |
| `/usado ps5 2500` | vigia **usado** no Facebook Marketplace e na OLX de Maringá até R$ 2.500 (`/usado` lista, `/usado apagar 2` apaga). Precisa do `usados.bat` rodando no PC, veja USADOS.md |

## Silêncio
| Comando | O que faz |
|---|---|
| `/pausar 3h` | silêncio por 3h (aceita `30m`, `3h`, `2d`) |
| `/voltar` | acaba a pausa antes da hora |

Se passar 3h sem nenhuma mensagem, o bot manda um "🟢 tô vivo" **sem som** com o resumo
(`telegram.boletim_horas` no `config.yaml`; 0 desliga).

Qualquer outro comando (`/start`, `/ajuda`) mostra a ajuda.

Backup: desejos, seguidos, `/ignorar`, `/minimo` e `/maximo` ficam salvos em
`estado/usuario.json` (público, como o resto do repo).
