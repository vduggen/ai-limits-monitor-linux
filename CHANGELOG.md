# Changelog

Mudanças notáveis do projeto, registradas por componente. Consulte
[`docs/VERSIONING.md`](docs/VERSIONING.md) para a política de versões e releases.

## Unreleased

- O modelo da unidade systemd usa `Restart=always`: o serviço volta sozinho
  quando outro processo o encerra com SIGTERM, caso em que sai com código 0.
  `systemctl --user stop` continua parando o serviço. Em instalações existentes,
  altere a linha na unidade instalada e execute `systemctl --user daemon-reload`.

- O atualizador do GNOME 21 e do Cinnamon 0.9.2 usa o Node.js do serviço do
  monitor ao instalar e compilar, inclusive quando ele vem do nvm e não está no
  PATH do ambiente gráfico. Sem Node.js, a atualização para antes de alterar o clone.

- O painel do GNOME 20 e do Cinnamon 0.9.1 usa 14 px entre provedores e
  4 px do ícone à primeira conta. Os ícones têm espaçamento próprio e os
  divisores entre contas ganham contraste e 5 px de espaço de cada lado.

- O editor compartilhado pelo GNOME 19 e pelo Cinnamon 0.9.0 inclui o tema
  GTK 3 ZorinBlue, alterna entre claro e escuro com o sistema e preserva os
  temas e a preferência de alto contraste. O campo de nome da conta usa o
  estilo padrão de entrada de texto com o ícone de lápis. Se atualizou pelo
  editor antigo, reabra a janela, use **Atualizações → Sincronizar** para
  copiar o tema e reabra o editor.

- O painel do GNOME 18 e do Cinnamon 0.8.1 amplia o espaço entre provedores e usa iniciais em negrito e divisores entre contas nos modos Completo e Limite mais crítico. O modo Completo espaça os valores e usa um único sinal de porcentagem por conta. O ponto entre valores e os sinais de porcentagem ficam mais discretos.

### Serviço e interfaces compartilhadas

- Permite somente o script de build da versão bloqueada `esbuild@0.28.2` durante
  a instalação; os demais scripts de dependências continuam sujeitos à aprovação.
- Documenta que cada atualização entregue incrementa a versão dos componentes
  afetados, independentemente de uma release formal.
- Prioriza cotas recentes do status line Claude e limita o fallback OAuth por
  perfil com estado persistente; leituras reutilizadas mantêm origem, idade e aviso.
- Consulta o histórico local do Claude Desktop, associa organizações aos perfis
  Claude e seleciona a observação local válida mais recente antes do fallback OAuth.
- Não apresenta a espera normal após uma consulta OAuth bem-sucedida como erro;
  mantém a idade real da leitura e os avisos para falhas efetivas.

### GNOME e interfaces compartilhadas

- O GNOME 17 abre o editor GTK pelo app Extensões. O editor compartilhado
  organiza Contas, Painel e Atualizações em abas, agrupa perfis por provedor e
  mostra a coleta e a integração sob a engrenagem de cada conta.
- A barra de alterações permite salvar ou descartar o rascunho das contas.
  Fechar com pendências pede confirmação. O modo do painel tem prévias e
  continua com salvamento automático. **Usar recomendados** remove apenas o
  intervalo global legado e preserva os intervalos individuais.
- O editor usa uma janela por sessão, detecta alterações externas antes de gravar
  e permite repetir um reinício que falhou. Valida intervalos personalizados e
  exige ao menos uma conta monitorada. Ao trocar o perfil, aguarda um snapshot
  posterior ao salvamento para mostrar uso ou avisos de identidade.
- Na atualização GNOME 16→17 pelo editor antigo, feche e reabra o editor e use
  **Atualizações → Sincronizar** ou reinstale com `scripts/gnome-extension.sh install`
  para copiar `prefs.js`. Inicie uma nova sessão para o Shell detectar as
  preferências, pois `hasPrefs` é avaliado na criação da extensão.

- O painel agrupa contas por provedor e compacta os percentuais de sessão e
  semana (GNOME 16). O editor GTK permite exibir também o limite mais crítico
  por conta ou um resumo por provedor. A preferência é compartilhada com o
  Cinnamon e preserva os cartões do popup.

- O indicador GNOME passa para o lado esquerdo do painel, onde há mais espaço
  para as várias contas (versão 15).
- O popup GNOME passa a seguir o layout e as ações do applet Cinnamon: cabeçalho
  com Configurar, Atualizar agora e Reiniciar serviço; cartões com plano, e-mail,
  fonte, erro, nova tentativa e janelas empilhadas com duração, barra na cor do
  provedor, reset e detalhes no tooltip. Os textos dos cartões vêm de
  `buildAccountCardView` em `shared/snapshot.js`, usado pelas duas interfaces.
- No GNOME, o resultado de **Atualizar agora** é verificado a cada segundo, a
  notificação traz o mesmo resumo do Cinnamon e o cache é relido ao abrir o menu.
- A extensão GNOME passa a usar um carregador versionado (ADR-003): cada
  instalação vai para `versions/<id>/` e **Recarregar extensão** (ou
  `scripts/gnome-extension.sh install`) ativa a versão nova sem encerrar a sessão.
  A primeira instalação do carregador ainda exige um logout.
- `scripts/gnome-extension.sh nested` abre um GNOME Shell aninhado com uma cópia
  isolada da extensão para validar mudanças.
- Os cartões do popup seguem a ordem do painel (Claude e depois Codex) no Cinnamon
  e no GNOME. No GNOME, as margens laterais ficam simétricas, textos longos quebram
  linha em vez de serem cortados e as barras são desenhadas como no Cinnamon, sem
  "recarregar" ao reabrir o menu.
- No GNOME, os botões do cabeçalho ficam quadrados (32×32) também no hover, os
  tooltips aparecem acima do popup e dentro da tela, e a barra de rolagem cabe no
  espaço reservado à direita dos cartões, independentemente do tema.
- O popup GNOME abre alinhado à borda esquerda do indicador, como no Cinnamon,
  sem sair do monitor.
- Os popups GNOME e Cinnamon acompanham a largura do indicador que os abre, com
  450 px de lista de cartões como mínimo e 600 px como limite; o cálculo fica em
  `popupContentWidth`, no modelo compartilhado.
- Identifica leituras provenientes do Claude Desktop no menu de contas.
- O configurador GTK verifica atualizações do clone e, após confirmação, aplica
  fast-forward seguro, compila e sincroniza somente a extensão GNOME que o abriu.
- Adiciona uma ação independente para sincronizar a extensão GNOME instalada a
  partir de um clone limpo e atualizado, após confirmação e sem build/restart.
- Localiza o pnpm em `PNPM_HOME` ou no diretório padrão do usuário quando ele não
  está no `PATH` herdado pela sessão gráfica.
- Executa `pnpm rebuild --pending` após a instalação para recuperar builds que
  ficaram pendentes em uma tentativa anterior.

### Cinnamon

- O applet 0.8.0 inclui o editor GTK em abas e o botão **Abrir editor de contas**
  nas configurações do Cinnamon. O atalho de teclado continua configurável.

- O applet 0.7.0 usa um ícone por provedor e os três modos do painel do GNOME.
  A engrenagem abre o seletor no editor GTK. Os rótulos com erro mostram
  detalhes por conta ao passar o mouse.

- O configurador GTK verifica atualizações do clone e, após confirmação, aplica
  fast-forward seguro, compila e sincroniza somente o applet Cinnamon que o abriu.
- Adiciona uma ação independente para sincronizar o applet Cinnamon instalado a
  partir de um clone limpo e atualizado, após confirmação e sem build/restart.
- Localiza o pnpm em `PNPM_HOME` ou no diretório padrão do usuário quando ele não
  está no `PATH` herdado pela sessão gráfica.
- Executa `pnpm rebuild --pending` após a instalação para recuperar builds que
  ficaram pendentes em uma tentativa anterior.
- Identifica leituras provenientes do Claude Desktop no cartão da conta.
- O popup passa a organizar cada conta em um cartão com plano, janelas de uso,
  barras de percentual e horários de reset, mantendo estados de erro e ações atuais.
- As ações de configurar e atualizar agora ficam como ícones no cabeçalho; os
  botões textuais do rodapé foram removidos.
- Os controles do cabeçalho têm dimensões quadradas fixas, alinhamento central e
  realce visual ao passar o mouse ou receber foco pelo teclado.
- O texto do popup ganha mais contraste, e os ícones clareiam no hover e no foco.
- Um atalho global editável abre/fecha o popup; o padrão é `Super+Alt+A`.
- O popup acompanha a largura do applet no painel, nos mesmos limites do GNOME, e
  os textos dos cartões ocupam a largura disponível.

## Cinnamon 0.2.1 — 2026-10-26

### Cinnamon

- Aproxima o painel e o menu do GNOME: ícones de 18 px alinhados ao centro,
  tipografia sem negrito no indicador e espaçamento/padding controlados pelo tema
  nativo do Cinnamon.

## Cinnamon 0.2.0 — 2026-10-26

### Interfaces compartilhadas

- O editor de contas pode ativar/desativar contas, trocar perfis existentes e
  sinalizar identidades repetidas observadas no último snapshot.
- GNOME e Cinnamon passam a usar o mesmo modelo de leitura, validação e
  apresentação do snapshot em `shared/snapshot.js`.

### Cinnamon

- O applet acompanha gravações do cache, sinaliza dados antigos e contas com
  erro, e oferece as ações **Atualizar agora** e **Configurar…**.

## GNOME 2 — 2026-10-26

### Interfaces compartilhadas

- O editor de contas pode ativar/desativar contas, trocar perfis existentes e
  sinalizar identidades repetidas observadas no último snapshot.
- GNOME e Cinnamon passam a usar o mesmo modelo de leitura, validação e
  apresentação do snapshot em `shared/snapshot.js`.

### GNOME

- A extensão passa a consumir o modelo compartilhado de snapshot sem mudar o
  formato do cache nem a política de consultas do daemon.
