# Usados em Maringá (Facebook Marketplace + OLX)

Roda no **seu PC**, com **o seu navegador logado**. O GitHub não consegue: os
dois sites mostram a tela de login (Facebook) ou captcha (OLX) pra servidor.

## Primeira vez (5 minutos)
1. Abra o Prompt de Comando na pasta do projeto e rode `usados.bat login`
   (instala o Playwright se precisar e abre uma janela do Chrome/Edge).
2. Nessa janela, entre no **Facebook**. No Marketplace, clique em **Localização**:
   **Maringá, raio 10 km** (pega Sarandi).
3. Na outra aba, entre na **OLX** se ela pedir.
4. Feche a janela. O login fica salvo em `data/navegador` (essa pasta NÃO vai
   pro GitHub: tem os cookies das suas contas).

## No dia a dia
- No Telegram: `/usado ps5 2500` → vigia PS5 até R$ 2.500. `/usado` lista,
  `/usado apagar 2` apaga.
- No PC: dois cliques em `usados.bat`. A cada ~30 min ele abre o navegador,
  olha cada busca devagar (20 a 45 s entre buscas), manda o que é novo e fecha.
- Anúncio já avisado não repete (a não ser que baixe 5%+). Fica de fora: acima
  do teto, preço-isca (abaixo de 15% do teto), "troco", "defeito", "peças", capa...

## Regras de segurança
- **Não contorna nada.** Se aparecer login, checagem de segurança ou captcha,
  aquele site para por 6h e você recebe um aviso. Resolva na mão com
  `usados.bat login` e feche.
- **O risco é da sua conta.** Automatizar o Facebook vai contra os termos dele.
  O volume aqui é baixo, do jeito que uma pessoa usaria, mas isso diminui o
  risco, não zera. Se o Facebook reclamar, desligue (`usados: ativo: false`
  no config.yaml) e use a busca salva do próprio app.
- Golpe: combine retirada em mão, teste na hora, nunca pague adiantado.

## Config (`config.yaml`, seção `usados`)
`ativo`, `intervalo_minutos`, `pausa_entre_buscas`, `facebook`, `olx`,
`olx_url` (região), `piso_fracao`, `excluir`.
