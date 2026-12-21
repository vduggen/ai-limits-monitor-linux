# ADR-005: Tema GTK 3 ZorinBlue no editor de contas

**Status:** Aceito
**Data:** 2026-12-21

## Contexto

O editor de contas compartilhado por Cinnamon e GNOME herdava o tema GTK 3
da sessão. Cores, dimensões e legibilidade dos controles variavam entre
instalações. Queremos o mesmo visual sem exigir que o usuário instale um tema.

## Decisão

Distribuir o GTK 3 das variantes ZorinBlue-Light e ZorinBlue-Dark em
`themes/` ao lado de `configure.py`, fora do runtime versionado do painel
descrito no [ADR-003](003-carregador-versionado-gnome.md).

O editor carrega `gtk.css` pelo caminho local com `Gtk.CssProvider`. Uma regra
de reset logo abaixo do tema evita herdar propriedades como a cor do título
do Nordic. Ambas ficam acima da prioridade de configurações e abaixo dos
estilos da aplicação e do usuário. Só afetam o processo do editor.

O editor preserva o tema da sessão, sem reset, se o nome for `HighContrast`
ou `HighContrastInverse` ou se `org.gnome.desktop.a11y.interface high-contrast`
estiver ativo. Nos demais casos, segue esta ordem de preferência.

1. Usar `prefer-dark` ou `prefer-light` da chave `color-scheme` de
   `org.x.apps.portal` no Cinnamon e de `org.gnome.desktop.interface` nos
   demais ambientes. Consultar somente schemas e chaves disponíveis.
2. Com `default` ou sem a chave, usar escuro se o GTK solicitar
   `gtk-application-prefer-dark-theme`.
3. Comparar a luminância de `theme_bg_color` e `theme_fg_color` do GTK
   original, após remover os estilos do editor. Fundo mais escuro que o
   texto indica um tema escuro, inclusive no Nordic.
4. Sem essas cores, usar escuro para os sufixos `-dark` ou `:dark` e claro
   nos demais casos.

A janela acompanha em tempo real as duas preferências do GSettings, o nome
do tema e a preferência escura do GTK. Desconecta os sinais ao fechar.

## Alternativas consideradas

- CSS próprio exigiria manter os estilos e estados de cada controle.
- WebKitGTK acrescentaria uma dependência e exigiria reimplementar a interface.
- Usar o tema só quando instalado manteria as diferenças entre distribuições.

## Consequências

O tema de terceiros segue a GPL-2+ e acompanha o código MIT como agregado.
A instalação inclui a licença e a atribuição. Ao atualizar o pacote de origem,
é preciso conferir os caminhos dos assets, rever os [avisos de terceiros](../../THIRD-PARTY-NOTICES.md)
e repetir os testes visuais. A sincronização valida as imagens referenciadas
pelos CSS antes de substituir a instalação. Clones anteriores ao GNOME 19 ou
Cinnamon 0.9.0 podem não conter a pasta do tema. Sem o CSS, o editor usa o
tema do sistema.
Fontes, ícones simbólicos e decoração externa continuam sujeitos ao ambiente.
