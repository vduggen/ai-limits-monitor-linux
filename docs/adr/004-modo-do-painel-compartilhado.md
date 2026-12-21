# ADR-004: Modo de exibição do painel compartilhado

**Status:** Aceito
**Data:** 2026-12-21

## Contexto

O Cinnamon e o GNOME usam o mesmo editor GTK e o mesmo modelo de apresentação.
Com várias contas, repetir o ícone e os percentuais pode truncar o indicador.
O modo de exibição vale para o painel inteiro e independe da coleta.

## Decisão

Guardar `panelMode` (`full`, `max` ou `summary`) junto de `projectPath` no
arquivo de preferências por usuário do [ADR-001](001-atualizador-de-projeto-configuravel.md),
em `$XDG_CONFIG_HOME/ai-limits-monitor-linux/settings.json` ou, por padrão,
`~/.config/ai-limits-monitor-linux/settings.json`. O editor GTK salva a escolha
automaticamente, preserva as outras chaves e substitui o arquivo atomicamente.

Os adaptadores leem a preferência ao atualizar o painel. Conforme o
[ADR-002](002-coleta-local-prioritaria-e-dashboard-gnome.md), `shared/snapshot.js`
monta os grupos e rótulos e usa `full` se a preferência faltar ou for inválida.

## Alternativas consideradas

- Configurar cada Shell separadamente exigiria manter dois mecanismos de
  configuração e sincronizar as escolhas.
- Usar `accounts.json` exigiria localizar a configuração de contas nos dois
  Shells ou transportar uma preferência visual pelo cache do daemon.

## Consequências

A mudança aparece ao abrir o popup ou na próxima atualização periódica, em até
30 segundos. O serviço, o cache e os cartões permanecem independentes do modo.
As duas interfaces do mesmo usuário compartilham a escolha. Se o JSON estiver
corrompido, o editor informa a falha ao salvar e preserva o arquivo.
