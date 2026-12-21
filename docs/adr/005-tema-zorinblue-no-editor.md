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

O editor acompanha `org.gnome.desktop.interface color-scheme` em tempo real.
Usa escuro para `prefer-dark` e claro para os outros valores. Sem schema ou
chave, consulta a preferência escura do GTK ou o sufixo `-dark` do tema,
com claro como padrão. Com `HighContrast` ou `HighContrastInverse`, mantém o
tema do sistema e dispensa também o reset.

## Alternativas consideradas

- CSS próprio exigiria manter os estilos e estados de cada controle.
- WebKitGTK acrescentaria uma dependência e exigiria reimplementar a interface.
- Usar o tema só quando instalado manteria as diferenças entre distribuições.

## Consequências

O tema de terceiros segue a GPL-2+ e acompanha o código MIT como agregado.
A instalação inclui a licença e a atribuição. Ao atualizar o pacote de origem,
é preciso conferir os caminhos dos assets, rever os [avisos de terceiros](../../THIRD-PARTY-NOTICES.md)
e repetir os testes visuais. Sem o CSS, o editor usa o tema do sistema.
Fontes, ícones simbólicos e decoração externa continuam sujeitos ao ambiente.
