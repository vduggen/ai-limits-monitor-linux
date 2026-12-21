# AI Limits Monitor for Linux — Cinnamon

O coletor prioriza fontes locais e conserva quota útil com aviso/idade em falhas.
O novo visual foi reservado ao GNOME; Cinnamon recebe compatibilidade mínima.
Veja [limites, opt-in e rollback](../docs/local-first-monitoring.md). A apresentação
de quota retida ainda exige smoke test em uma sessão Cinnamon real.

O applet lê o snapshot gerado pelo daemon em:

```text
~/.cache/ai-limits-widget/usage.json
```

Depois de instalar as dependências e criar a configuração, execute o daemon em
outro terminal:

```bash
cd ~/ai-limits-monitor-linux
pnpm watch
```

Para instalar manualmente no Cinnamon:

No configurador aberto pela engrenagem do applet, **Recarregar applet** solicita
ao Cinnamon que recarregue apenas o AI Limits, sem encerrar a sessão ou reiniciar
o coletor. Após sincronizar a interface ou aplicar uma atualização, use esse
botão e abra novamente o menu no painel. A recarga usa o método D-Bus
`org.Cinnamon.LookingGlass.ReloadExtension`; falhas são apresentadas na janela,
sem reiniciar automaticamente o desktop. Feche e reabra o configurador para
carregar também alterações no próprio editor Python.

```bash
TARGET="$HOME/.local/share/cinnamon/applets/ai-limits-widget@vlduggen"
mkdir -p "$TARGET"
cp cinnamon/metadata.json cinnamon/applet.js cinnamon/settings-schema.json \
  cinnamon/configure.py cinnamon/config_paths.py cinnamon/account_config.py \
  cinnamon/project_updates.py \
  cinnamon/claude.svg cinnamon/codex.svg "$TARGET/"
cp -R cinnamon/themes "$TARGET/"
cp shared/snapshot.js "$TARGET/ai_limits_snapshot.js"
```

O comando acima deve ser executado a partir da raiz do projeto. Os módulos
`configure.py`, `config_paths.py`, `account_config.py`, `project_updates.py`
e a pasta `themes/` precisam ficar lado a lado no diretório instalado.
O editor usa o tema GTK 3 incluído, acompanha a preferência clara ou escura
e preserva o alto contraste do sistema. Se atualizar pelo editor anterior ao
Cinnamon 0.9.0, reabra o editor, use **Atualizações → Sincronizar** para
copiar o tema e reabra a janela.

Depois, abra **Configurações do Sistema → Applets**, procure por **AI Limits Monitor for Linux** e
adicione-o ao painel. O menu de contexto do applet (**Configurar…**) permite
alterar o atalho global para abrir/fechar o popup. O padrão é `Super+Alt+A`, uma
combinação fácil no ABNT2 que usa a tecla A e não depende de pontuação.

O UUID `ai-limits-widget@vlduggen` identifica o applet. Se uma versão anterior
estiver instalada, remova-a antes de adicionar esta versão para evitar duas
entradas no Cinnamon.

## Gerenciar contas

Abra a engrenagem do popup ou use **Configurar… → Abrir editor de contas**
no menu de contexto. Na aba **Contas**, o menu **Adicionar conta** oferece os
perfis padrão detectados e outras pastas existentes. Edite o nome, o percentual
(`% restante` ou `% usado`) e o estado de monitoramento na linha da conta.
O aviso **mesmo e-mail** identifica perfis com a mesma identidade observada.
Mantenha pelo menos uma conta monitorada.

A engrenagem da conta permite trocar a pasta, escolher a coleta e o intervalo
remoto ou remover a conta. **Usar recomendados** remove apenas o intervalo
global legado. Contas sem intervalo próprio voltam ao padrão do provedor.
Os intervalos individuais são preservados. **Descartar**
restaura as contas salvas. **Salvar** grava as alterações e solicita um único
reinício do serviço. Ao fechar com pendências, escolha salvar, descartar ou
cancelar. A integração Claude exige prévia e confirmação separadas. Planos
Team podem não fornecer cotas pela statusline.

A aba **Atualizações** verifica commits upstream do clone configurado. Você
pode escolher a pasta do projeto; essa preferência fica fora de `accounts.json`.
Aplicar exige confirmação, clone limpo e fast-forward possível; o configurador
instala dependências bloqueadas, compila, sincroniza este applet e reinicia o
serviço existente. Se uma etapa falhar depois do pull, não há rollback automático.
Para ativar JavaScript já carregado, talvez seja necessário recarregar a sessão
do Cinnamon.

Separadamente, **Sincronizar** substitui, após confirmação,
todo o pacote runtime deste applet pelos arquivos atuais do clone. A ação só
prossegue com o clone limpo e atualizado; se houver commits upstream pendentes,
use **Aplicar atualização** primeiro. Ela não instala dependências, não compila e
não reinicia o serviço. Para ativar JavaScript já carregado, talvez seja necessário
recarregar a sessão do Cinnamon.

A autenticação é feita pelos CLIs oficiais (`claude auth login` e `codex login`).
O gerenciador não instala CLIs nem acessa tokens. Desativar ou remover uma conta
do monitor não apaga a pasta nem encerra a sessão do CLI. É necessário
que `config/accounts.json` já exista; siga a instalação rápida do README raiz
para criar a configuração inicial. Salvar alterações não exige logout da sessão.
Se o daemon estiver rodando no terminal com `pnpm watch`, sem a unidade systemd
instalada, o JSON será salvo mas o pedido de restart automático mostrará erro;
reinicie esse processo manualmente. Com `ai-limits-widget.service` instalado, o
gerenciador solicitará o restart do serviço.

Na aba **Painel**, escolha os dois períodos por conta (`CP 28·5`),
o limite mais crítico por conta (`CP 5%`) ou o resumo por provedor (`5% ×2`).
Cada provedor tem um único ícone. O editor salva o [modo do painel](../README.md#exibição-no-painel)
automaticamente para Cinnamon e GNOME. Abra o popup para ver a mudança.
Os cartões continuam mostrando identificação, plano, barras de percentual,
horários de reset e erros de consulta.

O applet acompanha gravações do cache e atualiza o painel imediatamente, mantendo
uma leitura periódica como fallback. O popup identifica cache ausente, inválido
ou antigo e deixa contas com erro visíveis; leituras reutilizadas são marcadas
como antigas e incluem idade e fonte. Use o ícone de atualizar no cabeçalho para solicitar uma consulta ao
serviço do usuário; é necessário ter `ai-limits-widget.service` instalado e ativo
para essa ação.

Para escolher o percentual usado ou restante por conta, também é possível editar
`config/accounts.json`. Cada conta pode usar:

```json
"displayMode": "remaining"
```

ou:

```json
"displayMode": "used"
```

O padrão é `remaining`. Contas com status `unsupported` continuam na
configuração para referência, mas não aparecem no popup de detalhes.

As fontes dos logomarks estão documentadas em `BRAND-SOURCES.md`.
