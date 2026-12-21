# AI Limits Monitor for Linux — GNOME Shell

Este guia cobre a instalação manual por usuário no Ubuntu 24.04 LTS com GNOME
Shell 46. A extensão lê `~/.cache/ai-limits-widget/usage.json`; o serviço do
usuário continua sendo `ai-limits-widget.service` para preservar compatibilidade.

## Pré-requisitos

- o repositório clonado em `~/ai-limits-monitor-linux`;
- Node.js 22+, pnpm, `claude` e `codex` instalados e autenticados;
- Python 3, PyGObject e GTK 3 para abrir o editor de contas:

  ```bash
  sudo apt install python3-gi gir1.2-gtk-3.0
  ```

Autentique os perfis pelos comandos oficiais `claude auth login` e `codex login`.
A extensão não instala os CLIs nem inicia ou armazena autenticação.

O daemon é independente do GNOME Shell e deve estar ativo como serviço do
usuário. Na raiz do clone, instale as dependências, crie `config/accounts.json`
e gere a compilação:

```bash
cd ~/ai-limits-monitor-linux
pnpm install
cp config/accounts.example.json config/accounts.json
pnpm check
pnpm build
mkdir -p ~/.config/systemd/user
cp systemd/ai-limits-monitor-linux.service.example \
  ~/.config/systemd/user/ai-limits-widget.service
```

O template usa `~/.local/bin/node`. Nesta validação Ubuntu 24.04.5, Node.js
22.22.2 está em `~/.nvm/versions/node/v22.22.2/bin/node` e o link
`~/.local/bin/node` não existe. O systemd não carrega os arquivos de inicialização
do shell; se usar NVM, ajuste a unidade copiada antes de habilitar: use o caminho
de `command -v node` em `ExecStart` e acrescente o diretório `bin` correspondente
ao `PATH`:

```ini
Environment=PATH=%h/.nvm/versions/node/v22.22.2/bin:%h/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=%h/.nvm/versions/node/v22.22.2/bin/node %h/ai-limits-monitor-linux/dist/index.js watch
```

Depois, habilite o serviço de usuário:

```bash
systemctl --user daemon-reload
systemctl --user enable --now ai-limits-widget.service
```

Edite `config/accounts.json` para corresponder às sessões autenticadas dos CLIs.
Após o daemon gravar o primeiro snapshot, ele inclui `configPath`, usado pelo
editor para localizar essa configuração.

## Instalar e habilitar

Na raiz do clone, instale a extensão e o editor compartilhado no diretório de
extensões do usuário:

```bash
cd ~/ai-limits-monitor-linux
scripts/gnome-extension.sh install
```

A extensão usa um carregador versionado ([ADR-003](../docs/adr/003-carregador-versionado-gnome.md)).
Na raiz de `~/.local/share/gnome-shell/extensions/ai-limits-monitor@vlduggen`
ficam `metadata.json`, o carregador `extension.js`, as preferências `prefs.js` e o editor
(`configure.py`, `config_paths.py`, `account_config.py`, `project_updates.py`
e a pasta `themes/`). O tema GTK 3 incluído acompanha a preferência clara ou
escura e preserva o alto contraste do sistema. O código do painel,
o `stylesheet.css`, os ícones e `shared/snapshot.js` (como `snapshot.js`) ficam
em `versions/<id>/`, e `current-version` indica a versão ativa. O instalador
mantém só a versão atual e a anterior.

Na primeira instalação, encerre e inicie novamente a sessão GNOME para que o
Shell descubra a nova extensão. Depois habilite-a:

```bash
gnome-extensions enable ai-limits-monitor@vlduggen
```

O painel exibe um ícone por provedor. Em **Configurar… → Painel**,
escolha os dois períodos por conta (`CP 28·5`), o limite mais crítico por conta
(`CP 5%`) ou o resumo por provedor (`5% ×2`). O editor salva o
[modo do painel](../README.md#exibição-no-painel) automaticamente para GNOME
e Cinnamon. A extensão relê a preferência ao abrir o menu e a cada atualização
do painel. O daemon continua responsável pelas consultas.

Clique no indicador para ver a idade do snapshot, contas, planos, períodos e
horários de reset em qualquer modo. Snapshots antigos são marcados como
**antigo** no painel e como desatualizados no menu.

**Configurar…** no popup ou **Configurações** no app Extensões abre o editor
GTK em uma janela separada. A página de preferências permite reabri-lo com
**Abrir editor de contas**. Na aba **Contas**, use **Adicionar conta** e a
engrenagem de cada linha para configurar os perfis. O editor detecta os perfis padrão
dos CLIs e permite adicionar/trocar pastas existentes, ativar/desativar/remover
contas, editar rótulos/modos e avisar quando o último snapshot observa o mesmo
e-mail em mais de um perfil. Mantenha pelo menos uma conta monitorada. É
necessário ter uma configuração existente; a interface não cria o primeiro
`config/accounts.json`. **Salvar** grava as alterações nas contas e reinicia
o serviço uma única vez. **Descartar** restaura as contas salvas. Ao fechar com
pendências, escolha salvar, descartar ou cancelar. Desativar ou remover uma
conta do monitor preserva a pasta e a sessão do CLI. Nenhuma dessas ações exige logout/login.

A aba **Atualizações** verifica commits do clone e permite escolher a pasta do
projeto, guardando a preferência fora de `accounts.json`. Aplicar pede confirmação,
exige clone limpo e fast-forward possível, instala dependências bloqueadas, compila,
sincroniza somente esta extensão e solicita o restart do serviço existente. Uma
falha depois do pull não descarta nem reverte os commits; a tela informa a etapa e
se o checkout avançou.

Separadamente, **Sincronizar** substitui, após confirmação,
todo o pacote runtime desta extensão pelos arquivos atuais do clone. A ação só
prossegue com o clone limpo e atualizado; se houver commits upstream pendentes,
use **Aplicar atualização** primeiro. Ela não instala dependências, não compila e
não reinicia o serviço. Depois, **Recarregar extensão** ativa a versão nova sem
sair da sessão. O botão aparece quando o GNOME Shell em execução já carregou o
carregador versionado; logo após a primeira instalação dele, encerre a sessão
uma vez.

## Atualizar

**Atualização pelo editor anterior ao GNOME 19.** O editor antigo não copia
a pasta `themes/`. Reabra o editor, use **Atualizações → Sincronizar** e
reabra a janela para carregar o tema. A instalação pelo script já inclui a pasta.

**Transição da versão 16 para a 17.** O editor da versão 16 usa a lista de
arquivos que carregou ao abrir. Se você aplicou a atualização por ele, feche
o editor, abra de novo pela engrenagem e use **Atualizações → Sincronizar**
para copiar também `prefs.js`. Outra opção é reinstalar com o script abaixo.
Depois, encerre a sessão GNOME e entre novamente. O Shell verifica `hasPrefs`
ao criar a extensão. **Recarregar extensão** atualiza o painel, mas o botão
de preferências pode continuar ausente até a nova sessão.

O editor de contas permite escolher coleta híbrida, somente local ou somente
consultas e definir intervalo remoto por conta. O intervalo legado explícito
vale só para contas sem intervalo próprio. **Usar recomendados** remove o
intervalo global e preserva os individuais. Confirme com **Salvar**.
A integração Claude é habilitada separadamente, após prévia e confirmação.
Salvar contas preserva a statusline.

Na raiz do clone atualizado, instale de novo:

```bash
scripts/gnome-extension.sh install
```

Com o carregador já ativo na sessão, o script recarrega a extensão e a versão
nova entra em uso na hora, sem logout. Se a sessão ainda roda a extensão anterior
ao carregador, o script avisa que é preciso encerrar a sessão uma vez.

Atualize o daemon separadamente com `pnpm install`, `pnpm build` e reinicie
`systemctl --user restart ai-limits-widget.service` se o código do daemon mudou.
Não substitua a unidade instalada se ela tiver caminhos próprios para uma
instalação anterior.

O item **Atualizar agora** envia um pedido UUID privado ao coletor sem reiniciar
o serviço. Só o resultado desse ID confirma o processamento; cooldown é informado
como bloqueio, não como quota nova. A extensão observa o cache com debounce de
150 ms; o timer de 30 segundos continua como fallback. Os cartões mantêm foco e
scroll, com contagem local de 15 segundos sem consultas. A ação fica desabilitada
enquanto aguarda o resultado e informa falhas/timeout. Não é preciso
fazer logout para alterar contas ou solicitar uma consulta. Ao instalar código
JavaScript novo, use o fluxo de atualização acima.

### Claude: limites temporariamente indisponíveis

O Claude Code pode responder ao SDK com percentuais antigos quando a consulta de
uso recebe HTTP 429. O daemon descarta essa resposta como nova leitura. Se houver
uma leitura válida anterior, o painel conserva o último número com `~` e aviso
`!`; o menu mostra idade, fonte, motivo da falha e horário da próxima tentativa.
Sem leitura anterior, a conta permanece como `--% (erro)`. O horário geral do
snapshot não significa que todas as contas foram atualizadas com sucesso.

O daemon respeita o maior prazo entre o CLI e 15/30/60 minutos progressivos, com
jitter positivo de até 10%, e tenta novamente no próximo ciclo elegível após
esse prazo. Outras falhas temporárias aguardam 5 minutos. As outras contas
continuam sendo consultadas normalmente. Reiniciar o serviço não elimina o
bloqueio que o próprio CLI lembra para a autenticação; não use reinícios
repetidos para tentar contorná-lo.

## Testar mudanças em um GNOME Shell aninhado

Para validar uma mudança antes de instalá-la, abra um GNOME Shell aninhado em
uma janela, com uma cópia isolada da extensão:

```bash
scripts/gnome-extension.sh nested            # janela 1366x768
scripts/gnome-extension.sh nested 1920x1080
```

A cópia fica em `~/.cache/ai-limits-gnome-dev/` e só o Shell aninhado a usa;
a sessão em uso e a extensão instalada não mudam. O popup lê o cache real do
daemon. Erros da extensão aparecem no terminal.

## Remover

Desabilite e remova apenas a extensão GNOME:

```bash
UUID=ai-limits-monitor@vlduggen
gnome-extensions disable "$UUID"
rm -r "$HOME/.local/share/gnome-shell/extensions/$UUID"
```

Isso não remove o serviço, o cache ou `config/accounts.json`. Para também parar o
daemon, use `systemctl --user disable --now ai-limits-widget.service` e remova
manualmente a unidade de usuário somente se não precisar mais dela.

## Teste de fumaça manual

1. Confirme que `systemctl --user is-active ai-limits-widget.service` retorna
   `active` e que `~/.cache/ai-limits-widget/usage.json` contém `configPath`.
2. Confirme que o cache contém dados de uso e que suas permissões são restritas
   (`stat -c '%a' ~/.cache/ai-limits-widget/usage.json` deve retornar `600`).
3. Confira os valores Claude/Codex no painel e abra o menu para verificar contas,
   detalhes dos períodos e horário da última atualização.
4. Abra **Configurar…** e confirme que contas, rótulos, modos e ações disponíveis
   correspondem à configuração, sem pressionar **Salvar** ao testar com dados
   reais.
5. Use **Atualizar agora**. Confirme o resultado do mesmo UUID, sem interpretar
   `createdAt` como idade da quota. Verifique atualização sem reiniciar o serviço
   e sem encerrar a sessão. Verifique também no menu os
   estados de cache ausente e snapshot antigo em uma conta de teste isolada.
6. Para verificar erros de CLI ou serviço, use uma configuração/serviço de teste;
   não altere credenciais nem a configuração real apenas para provocar falhas.

Não é necessário habilitar o serviço como root; tanto a extensão como o daemon
pertencem à sessão do usuário.

Confira também [fontes, integração opt-in e rollback](../docs/local-first-monitoring.md).
O novo dashboard ainda não foi validado em sessão: testar teclado, foco/scroll,
tema claro/escuro, escala 100/200% e seis contas sintéticas antes de instalar.
