# Ouvinte no PC: comandos respondidos na hora ⚡

> **Com o plantão ligado (`plantao.ativo: true` no `config.yaml`), você NÃO
> precisa disso**: o próprio GitHub fica escutando o Telegram. Não rode os dois
> ao mesmo tempo, porque eles disputam as mensagens. O ouvinte no PC só faz
> sentido se você desligar o plantão.

Sem o ouvinte, o bot só lê seus comandos quando o GitHub roda (de 30 em 30 min,
às vezes mais). Com o ouvinte ligado no seu PC, a resposta chega em ~1 segundo.

- PC desligado? Tudo continua funcionando, só volta a ter o atraso.
- A **caçada** (varrer as lojas e mandar alerta) continua no GitHub, de 30 em 30 min.
  O ouvinte só responde comandos.
- O que você configura (desejos, seguidos, `/ignorar`, `/minimo`, `/pausar`) vai
  pro `estado/usuario.json` no GitHub, e a caçada lê de lá em toda rodada.
- `/preco` e `/top` usam os dados do painel. Por isso o Pages precisa estar ligado
  (Settings > Pages > Source: **GitHub Actions**).

## Instalar (uma vez só, ~10 min)

**1. Instalar o Git.** Baixe em <https://git-scm.com/download/win> e vá dando
"Next" em tudo (as opções padrão servem).

**2. Baixar o projeto com o Git.** A pasta do .zip não serve, porque o ouvinte
precisa conseguir enviar seus comandos pro GitHub. Abra o **PowerShell** e cole:

```powershell
cd $HOME\Documents
git clone https://github.com/GusHRSGH/cacador-ofertas.git
cd cacador-ofertas
py -m pip install -r requirements.txt
```

(Se `py` der erro, troque por `python`.)

**3. Colocar o token.** Ainda no PowerShell:

```powershell
notepad .env
```

O Bloco de Notas pergunta se quer criar o arquivo: **Sim**. Escreva uma linha só,
com o token do bot (o mesmo que tá no secret do GitHub), salve e feche:

```
TELEGRAM_BOT_TOKEN=123456789:ABCdef...
```

O `.env` nunca vai pro GitHub (está no `.gitignore`).

**4. Testar.** Abra a pasta `Documentos\cacador-ofertas` e dê dois cliques em
**`ouvir.bat`**. Deve aparecer `👂 Ouvinte ligado`. Mande `/lista` no Telegram:
a resposta chega na hora.

No primeiro comando que muda algo (ex.: `/desejo ...`), o Git abre o navegador
pedindo pra **entrar no GitHub**. Entre e autorize. É só dessa vez.

**5. Ligar junto com o Windows (opcional, recomendado).**
1. Aperte `Win + R`, digite `shell:startup` e Enter. Abre uma pasta.
2. Na pasta do projeto, clique com o botão direito em **`iniciar_escondido.vbs`**
   > *Mostrar mais opções* > *Criar atalho*.
3. Arraste o atalho pra pasta que abriu no passo 1.

Pronto: toda vez que o PC ligar, o ouvinte liga sozinho, sem janela. O que ele
escreve fica em `data\ouvinte.log`.

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| `Falta o token` | o `.env` não foi criado na pasta certa, ou a linha tá escrita diferente |
| `No module named cacador` | o `ouvir.bat` tem que estar dentro da pasta do projeto (ele já entra nela sozinho) |
| `git pull falhou` | normal sem internet; ele tenta de novo sozinho |
| `/preco` responde "Não consegui ler o painel" | ligue o Pages (Settings > Pages > Source: GitHub Actions) e espere uma rodada |
| quer desligar | feche a janela do `ouvir.bat`; se estiver escondido: Gerenciador de Tarefas > *Python* > Finalizar |
