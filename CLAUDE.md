# Caçador de ofertas: instruções para o Claude Code

Projeto pessoal do Gustavo: um robô que varre lojas brasileiras de eletrônicos
atrás de preços absurdamente baixos (quase erro de publicação) e avisa no
Telegram. Roda de hora em hora no GitHub Actions. Uso pessoal, sem afiliado,
sem grupo, sem revenda.

Fale com ele em português, de forma direta e informal. Explique o porquê das
decisões, ele quer aprender e não só receber pronto.

## Como o código está organizado

- `cacador/__main__.py`: orquestra a rodada (coleta, detecção, alerta, resumo)
- `cacador/stores.py`: uma classe por loja. Parser específico (CSS) primeiro,
  depois fallback genérico
- `cacador/extract.py`: extração genérica (JSON-LD, `__NEXT_DATA__`, estado
  pré-carregado) e `parse_brl`
- `cacador/detect.py`: regra de "quase erro" (histórico próprio, outras lojas
  por EAN, preço "de" da loja)
- `cacador/db.py`: SQLite com UM resumo por produto por dia (mantém o banco pequeno)
- `cacador/notify.py`: Telegram
- `config.yaml`: lojas, URLs e limites

## Sua missão, em ordem

### 1. Ambiente
```
python -m venv .venv && source .venv/bin/activate   # no Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -q
```

### 2. Calibrar cada loja (a parte principal)
O código foi escrito SEM acesso às páginas reais. Seletores CSS, URLs de
categoria, paginação e campos de JSON marcados com `VALIDAR` são palpites
educados. Para cada loja (`amazon mercadolivre kabum pichau terabyte magalu casasbahia`):

1. `python -m cacador --store <loja> --pages 1 --dry-run --debug --db data/teste.db`
2. Abra o HTML salvo em `debug/` e descubra onde estão os produtos (procure um
   preço que aparece na página, ex. `grep -o "1.299" debug/*.html`, e olhe o
   contexto: é JSON embutido? JSON-LD? card HTML?).
3. Ajuste a classe da loja em `stores.py` até extrair **título, preço à vista,
   preço "de" (se houver), id estável e link do produto**. Rode de novo.
4. Confira 3 produtos manualmente: o preço extraído bate com o do site?
5. Teste a página 2 (`--pages 2`) e corrija `page_url` se vier repetida ou vazia.
6. Salve um trecho pequeno do HTML real em `tests/fixtures/<loja>.html` e
   crie um teste em `tests/test_stores.py` que garanta o parser.

Critério de pronto por loja: >= 20 produtos por página, preços conferidos, ids
estáveis entre duas execuções.

### Regras importantes da calibragem
- **Preço errado gera alerta falso.** Nunca use valor de parcela ("12x de
  R$ 99") como preço. Se a loja tem preço Pix/à vista e preço cartão, use
  sempre o mesmo (de preferência à vista) pra o histórico ser consistente.
- Se a loja manda preço em centavos no JSON, use `cents = True` na classe.
- Prefira JSON embutido a classe CSS quando der: quebra menos.
- **Bloqueio/captcha: não contorne.** Nada de resolver captcha, rotacionar
  proxy ou burlar proteção anti-bot. Se uma loja bloquear (403, captcha,
  página de "verifique que você é humano"), registre no README que ela é
  bloqueada a partir do GitHub Actions e deixe `ativo: false`, ou sugira ao
  Gustavo rodar essa loja localmente. Mantenha as pausas entre requisições.
- Se encontrar uma API pública documentada/oficial da loja que entregue os
  mesmos dados, pode usar, explicando pro Gustavo.

### 3. Telegram
Guie o Gustavo:
1. No Telegram, falar com `@BotFather`, `/newbot`, copiar o token.
2. Mandar um "oi" pro bot novo.
3. `TELEGRAM_BOT_TOKEN=... python -m cacador.telegram_setup` mostra o chat id.
4. Testar: `TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python -c "from cacador.notify import send; send('teste ✅')"`

Nunca grave o token em arquivo versionado.

### 4. GitHub
1. Criar o repositório (perguntar se ele quer público ou privado, ver abaixo).
2. `gh secret set TELEGRAM_BOT_TOKEN` e `gh secret set TELEGRAM_CHAT_ID`.
3. Push, e rodar uma vez com `gh workflow run cacador-de-ofertas`.
4. Ver o log com `gh run watch` e conferir o resumo por loja.

**Público vs privado:** repositório público tem minutos de Actions ilimitados;
privado tem cota mensal gratuita (2.000 min no plano Free), que uma rodada por
hora pode estourar. Se ele quiser privado, meça a duração de uma rodada e ajuste
o cron (ex. a cada 2h: `"7 */2 * * *"`). Em repo público, o GitHub desativa
agendamentos após 60 dias sem commits; avisar isso.

### 5. Primeiros dias
A detecção por histórico só liga depois de `min_dias_historico` dias. Antes
disso só valem os sinais "outras lojas (EAN)" e "'de' da loja com 75%+".
Depois de 2 ou 3 dias rodando, revisar com ele os alertas que chegaram e
ajustar `config.yaml` (preço mínimo, palavras excluídas, limites).
