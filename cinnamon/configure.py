#!/usr/bin/python3

import copy
from datetime import datetime, timezone
import json
import logging
import os
import shutil
import subprocess
from threading import Thread
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gtk, Pango

from account_config import (
    ConfigChangedError,
    account_snapshot,
    add_account,
    config_content,
    discover_default_profiles,
    load_config,
    parse_config,
    provider_cli_available,
    remove_account,
    restart_user_service,
    save_config,
    update_account_enabled,
    update_account_profile,
    update_collection_settings,
)
from config_paths import resolve_config_path
from project_updates import (
    ProjectUpdater,
    load_settings,
    project_settings_path,
    save_settings,
)


APP_NAME = "AI Limits Monitor for Linux"
THEMES_DIR = Path(__file__).resolve().parent / "themes"
CACHE_PATH = Path(
    os.environ.get(
        "AI_LIMITS_CACHE",
        str(Path.home() / ".cache" / "ai-limits-widget" / "usage.json"),
    )
).expanduser()
SOURCE_TREE_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent / "config" / "accounts.json"
)
HOME_INSTALL_CONFIG_PATH = (
    Path.home() / "ai-limits-monitor-linux" / "config" / "accounts.json"
)
PREVIOUS_HOME_INSTALL_CONFIG_PATH = (
    Path.home() / "ai-limits-monitor" / "config" / "accounts.json"
)
LEGACY_HOME_INSTALL_CONFIG_PATH = (
    Path.home() / "linux-mint-ai-limits-applet" / "config" / "accounts.json"
)
OLDER_HOME_INSTALL_CONFIG_PATH = (
    Path.home() / "ai-limits-widget" / "config" / "accounts.json"
)


def select_editor_theme(color_scheme, system_theme_name, prefer_dark=False,
                        dark_background=None, high_contrast=False) -> str | None:
    name = (system_theme_name or "").casefold()
    if high_contrast or name.partition(":")[0] in ("highcontrast", "highcontrastinverse"):
        return None
    if color_scheme in ("prefer-dark", "prefer-light"):
        dark = color_scheme == "prefer-dark"
    elif prefer_dark:
        dark = True
    elif dark_background is not None:
        dark = dark_background
    else:
        dark = name.endswith(("-dark", ":dark"))
    return "ZorinBlue-Dark" if dark else "ZorinBlue-Light"


def desktop_settings(schema_id, key):
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(schema_id, True) if source else None
    if schema is None or not schema.has_key(key):
        return None
    return Gio.Settings.new_full(schema, None, None)


def color_scheme_settings():
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
    if "x-cinnamon" in desktops or "cinnamon" in desktops:
        return desktop_settings("org.x.apps.portal", "color-scheme")
    return desktop_settings("org.gnome.desktop.interface", "color-scheme")


def _relative_luminance(color):
    def linear(channel):
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(color.red) + 0.7152 * linear(color.green) + 0.0722 * linear(color.blue)


def _dark_background(context):
    has_bg, background = context.lookup_color("theme_bg_color")
    has_fg, foreground = context.lookup_color("theme_fg_color")
    if not has_bg or not has_fg:
        return None
    return _relative_luminance(background) < _relative_luminance(foreground)


def _editor_theme_providers(theme):
    if theme is None:
        return ()
    style = Gtk.CssProvider()
    try:
        style.load_from_path(str(THEMES_DIR / theme / "gtk-3.0" / "gtk.css"))
    except GLib.Error as error:
        # An older updater copies the Python editor without its theme.
        logging.warning("Tema do editor indisponível, usando o tema do sistema: %s", error)
        return ()

    # Reset properties the bundled CSS leaves implicit (e.g. Nordic's header
    # text). Keep both layers below application and user styles.
    reset = Gtk.CssProvider()
    reset.load_from_data(b"* { all: unset; }")
    return reset, style


def apply_editor_theme(window):
    screen = window.get_screen()
    settings = window.get_settings()
    interface = color_scheme_settings()
    accessibility = desktop_settings("org.gnome.desktop.a11y.interface", "high-contrast")
    providers = []

    def clear():
        for provider in providers:
            Gtk.StyleContext.remove_provider_for_screen(screen, provider)
        providers.clear()

    def refresh(*_args):
        # GTK_THEME overrides the active theme without updating gtk-theme-name.
        name = os.environ.get("GTK_THEME") or settings.props.gtk_theme_name
        scheme = interface.get_string("color-scheme") if interface else None
        # Read the original GTK colors, never the previous editor variant.
        clear()
        theme = select_editor_theme(
            scheme, name,
            prefer_dark=settings.props.gtk_application_prefer_dark_theme,
            dark_background=_dark_background(window.get_style_context()),
            high_contrast=accessibility and accessibility.get_boolean("high-contrast"),
        )
        providers.extend(_editor_theme_providers(theme))
        for priority, provider in enumerate(providers, Gtk.STYLE_PROVIDER_PRIORITY_SETTINGS + 1):
            Gtk.StyleContext.add_provider_for_screen(screen, provider, priority)

    signals = []
    for source, signal in (
        (settings, "notify::gtk-theme-name"),
        (settings, "notify::gtk-application-prefer-dark-theme"),
        (interface, "changed::color-scheme"),
        (accessibility, "changed::high-contrast"),
    ):
        if source is not None:
            signals.append((source, source.connect(signal, refresh)))

    def dispose(_window):
        for source, handler in signals:
            source.disconnect(handler)
        clear()

    window.connect("destroy", dispose)
    refresh()


def config_path():
    return resolve_config_path(
        os.environ.get("AI_LIMITS_CONFIG"),
        CACHE_PATH,
        (
            SOURCE_TREE_CONFIG_PATH,
            HOME_INSTALL_CONFIG_PATH,
            PREVIOUS_HOME_INSTALL_CONFIG_PATH,
            LEGACY_HOME_INSTALL_CONFIG_PATH,
            OLDER_HOME_INSTALL_CONFIG_PATH,
        ),
    )


def read_config(path):
    return load_config(path)


def run_in_background(operation, on_success, on_error):
    def worker():
        try:
            result = operation()
        except Exception as error:
            GLib.idle_add(on_error, error)
        else:
            GLib.idle_add(on_success, result)

    Thread(target=worker, name="project-update", daemon=True).start()


DEFAULT_INTERVALS = {"claude": 600, "codex": 120}
COLLECTION_MODES = {
    "hybrid": ("Híbrido", "Prioriza dados locais e consulta o serviço quando necessário."),
    "local-only": ("Somente local", "Usa apenas os dados disponíveis no computador."),
    "remote-only": ("Somente consultas", "Consulta o serviço do provedor no intervalo definido."),
}


def valid_interval(text):
    return text.isascii() and text.isdecimal() and len(text) <= 5 and 30 <= int(text) <= 86400


def profile_paths(config):
    return {
        item["id"]: item["configDir" if item["provider"] == "claude" else "homeDir"]
        for item in config["accounts"]
    }


def label(text="", *, dim=False):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    if dim:
        widget.get_style_context().add_class("dim-label")
    return widget


def heading(text):
    widget = label()
    widget.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")
    return widget


def button(title, callback, *args):
    widget = Gtk.Button(label=title, valign=Gtk.Align.CENTER)
    widget.connect("clicked", callback, *args)
    return widget


def boxed_list():
    group = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    group.get_style_context().add_class("boxed-list")
    group.get_style_context().add_class("frame")
    group.set_header_func(lambda row, before: row.set_header(Gtk.Separator() if before else None))
    return group


def provider_icon(provider):
    root = Path(__file__).resolve().parent
    try:
        # GNOME keeps icons beside the active version of main.js (ADR-003).
        version = (root / "current-version").read_text(encoding="utf-8").strip()
        if len(version) == 12 and all(char in "0123456789abcdef" for char in version):
            root = root / "versions" / version
    except (OSError, UnicodeError):
        pass
    try:
        icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(root / f"{provider}.svg"), 26, 26, True)
    except GLib.Error:
        return Gtk.Image.new_from_icon_name("avatar-default-symbolic", Gtk.IconSize.LARGE_TOOLBAR)
    return Gtk.Image.new_from_pixbuf(icon)


class AccountRow(Gtk.ListBoxRow):
    def __init__(self, editor, account):
        super().__init__(activatable=False, selectable=False)
        self.editor = editor
        self.account_id = account["id"]
        self.provider = account["provider"]
        self.path = account["configDir" if self.provider == "claude" else "homeDir"]
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=10)
        self.add(content)
        self.details = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        content.add(self._summary(account))
        self.details.add(self._details(account))
        content.add(self.details)

    def _summary(self, account):
        row = Gtk.Box(spacing=10)
        row.add(provider_icon(self.provider))
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                           hexpand=True, valign=Gtk.Align.CENTER)
        row.add(identity)
        self.name_entry = Gtk.Entry(text=account["label"], width_chars=10,
                                    placeholder_text="Rótulo da conta", tooltip_text="Editar nome")
        self.name_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "document-edit-symbolic")
        self.name_entry.set_icon_activatable(Gtk.EntryIconPosition.SECONDARY, False)
        self.name_entry.connect("changed", self.editor._on_label_changed, self.account_id)
        self.name_entry.connect("focus-out-event", self._refresh_labels)
        identity.add(self.name_entry)
        path = Path(self.path)
        if path.is_relative_to(self.editor.home):
            path = Path("~") / path.relative_to(self.editor.home)
        subtitle = label(str(path), dim=True)
        subtitle.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        subtitle.set_margin_start(8)
        subtitle.set_tooltip_text(self.path)
        identity.add(subtitle)

        self.badge = label()
        self.badge.set_valign(Gtk.Align.CENTER)
        self.badge.get_style_context().add_class("usage-badge")
        row.add(self.badge)
        self.display = Gtk.ComboBoxText(valign=Gtk.Align.CENTER)
        self.display.append("remaining", "% restante")
        self.display.append("used", "% usado")
        self.display.set_active_id(account.get("displayMode", "remaining"))
        self.display.connect("changed", self.editor.on_mode_changed, self.account_id)
        row.add(self.display)
        monitor_label = label("Monitorar")
        row.add(monitor_label)
        self.monitor = Gtk.Switch(active=account.get("enabled", True), valign=Gtk.Align.CENTER)
        self.monitor.connect("notify::active", self.editor._on_enabled_toggled, self.account_id)
        monitor_label.set_mnemonic_widget(self.monitor)
        row.add(self.monitor)
        gear = Gtk.ToggleButton(valign=Gtk.Align.CENTER, relief=Gtk.ReliefStyle.NONE,
                                tooltip_text="Detalhes da conta")
        gear.add(Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON))
        gear.connect("toggled", lambda toggle: self.details.set_reveal_child(toggle.get_active()))
        gear.set_active(self.account_id in self.editor.interval_edits)
        row.add(gear)
        return row

    def _refresh_labels(self, _entry, _event):
        self.editor._refresh_account_states()
        return False

    def _details(self, account):
        grid = Gtk.Grid(column_spacing=16, row_spacing=10, margin_top=14, margin_start=36)
        folder = Gtk.Box(spacing=8)
        path = label(self.path, dim=True)
        path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        path.set_tooltip_text(self.path)
        folder.pack_start(path, True, True, 0)
        folder.add(button("Trocar pasta…", self.editor._choose_replacement_profile, self.account_id))
        grid.attach(label("Pasta do perfil"), 0, 0, 1, 1)
        grid.attach(folder, 1, 0, 1, 1)

        controls = Gtk.Box(spacing=10, hexpand=True)
        self.collection = Gtk.ComboBoxText(valign=Gtk.Align.CENTER)
        for mode, (title, _) in COLLECTION_MODES.items():
            self.collection.append(mode, title)
        mode = account.get("collectionMode", "hybrid")
        self.collection.set_active_id(mode)
        self.hint = label(COLLECTION_MODES[mode][1], dim=True)
        controls.add(self.collection)
        controls.pack_start(self.hint, True, True, 0)
        grid.attach(label("Coleta"), 0, 1, 1, 1)
        grid.attach(controls, 1, 1, 1, 1)
        grid.attach(label("Intervalo remoto"), 0, 2, 1, 1)
        grid.attach(self._interval_controls(account), 1, 2, 1, 1)

        self.external_path = None
        if self.provider == "claude":
            integration = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.external_path = Gtk.Entry(
                text=account.get("externalUsagePath", ""),
                placeholder_text="Exportação claude-hud (opcional, caminho absoluto)",
            )
            integration.add(self.external_path)
            action = button("Configurar integração…", self.editor._choose_integration, self.account_id)
            action.set_halign(Gtk.Align.START)
            integration.add(action)
            grid.attach(label("Statusline / claude-hud"), 0, 3, 1, 1)
            grid.attach(integration, 1, 3, 1, 1)
            self.external_path.connect("changed", self._collection_changed)
        self.remove_button = button("Remover conta", self.editor._remove_account, self.account_id)
        self.remove_button.set_halign(Gtk.Align.END)
        self.remove_button.get_style_context().add_class("destructive-action")
        grid.attach(self.remove_button, 1, 4, 1, 1)
        self.collection.connect("changed", self._collection_changed)
        return grid

    def _interval_controls(self, account):
        box = Gtk.Box(spacing=8)
        self.interval = Gtk.ComboBoxText()
        default = DEFAULT_INTERVALS[self.provider]
        legacy = self.editor._draft.get("pollIntervalSeconds")
        inherited = f"Global ({legacy} s)" if legacy else f"Padrão ({default // 60} min)"
        self.interval.append("default", inherited)
        for minutes in (1, 2, 5, 10, 30):
            self.interval.append(str(minutes * 60), f"{minutes} min")
        self.interval.append("custom", "Personalizado…")
        seconds = account.get("remotePollIntervalSeconds")
        if not self.interval.set_active_id(str(seconds) if seconds else "default"):
            self.interval.set_active_id("custom")
        box.add(self.interval)
        # A spin button clamps typed input on focus loss, including incomplete edits.
        self.seconds = Gtk.Entry(
            input_purpose=Gtk.InputPurpose.DIGITS, width_chars=7, max_width_chars=9,
            text=self.editor.interval_edits.get(self.account_id, str(seconds or default)),
        )
        self.units = label("segundos")
        self.interval_error = label("Informe de 30 a 86400 segundos.")
        self.interval_error.get_style_context().add_class("interval-error")
        for widget in (self.seconds, self.units, self.interval_error):
            widget.set_no_show_all(True)
            box.add(widget)
        if self.account_id in self.editor.interval_edits:
            self.interval.set_active_id("custom")
        self._show_interval()
        self.interval.connect("changed", self._select_interval)
        self.seconds.connect("changed", self._edit_seconds)
        self.seconds.connect("activate", self.commit_seconds)
        self.seconds.connect("focus-out-event", self.commit_seconds)
        return box

    def _show_interval(self):
        custom = self.interval.get_active_id() == "custom"
        self.seconds.set_visible(custom)
        self.units.set_visible(custom)
        invalid = (
            self.account_id in self.editor.interval_edits
            and not valid_interval(self.seconds.get_text())
        )
        self.interval_error.set_visible(invalid)
        style = self.seconds.get_style_context()
        if invalid:
            style.add_class("error")
        else:
            style.remove_class("error")

    def _edit_seconds(self, entry):
        text = entry.get_text()
        account = self.editor._draft_account(self.account_id)
        if text == str(account.get("remotePollIntervalSeconds")) and valid_interval(text):
            self.editor.interval_edits.pop(self.account_id, None)
        else:
            self.editor.interval_edits[self.account_id] = text
        self._show_interval()
        self.editor._refresh_pending()

    def commit_seconds(self, _entry=None, _event=None):
        text = self.editor.interval_edits.get(self.account_id)
        if text is not None and valid_interval(text):
            del self.editor.interval_edits[self.account_id]
            self._collection_changed(None)
        return False

    def _select_interval(self, _combo):
        if self.interval.get_active_id() == "custom":
            self._edit_seconds(self.seconds)
            return
        self.editor.interval_edits.pop(self.account_id, None)
        self._show_interval()
        self._collection_changed(None)

    def _collection_changed(self, _widget):
        mode = self.collection.get_active_id()
        self.hint.set_text(COLLECTION_MODES[mode][1])
        interval = self.interval.get_active_id()
        if self.account_id in self.editor.interval_edits:
            seconds = self.editor._draft_account(self.account_id).get("remotePollIntervalSeconds")
        elif interval == "custom":
            seconds = int(self.seconds.get_text())
        else:
            seconds = None if interval == "default" else int(interval)
        path = self.external_path.get_text().strip() if self.external_path else None
        self.editor._update_collection(self.account_id, mode, seconds, path)


class ConfigurationWindow(Gtk.Window):
    def __init__(
        self,
        path,
        config,
        *,
        home=None,
        saved_content=None,
        executable_lookup=shutil.which,
        restart_service=restart_user_service,
        cache_path=None,
        project_updater=None,
        background_runner=None,
        choose_project_directory=None,
        confirm_update=None,
        confirm_frontend_sync=None,
    ):
        super().__init__(title=APP_NAME)
        self.set_default_size(760, 600)
        self._apply_style()
        self.path = path
        self.config = config
        self._draft = copy.deepcopy(config)
        self._saved_content = config_content(path) if saved_content is None else saved_content
        # On reopening we have no per-profile edit history. The file's mtime
        # is a conservative lower bound for accepting a new snapshot.
        self._changed_profiles = {}
        if self._saved_content is not None:
            try:
                modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            except OSError:
                # A concurrent removal will also trigger the conflict check on save.
                modified = datetime.now(timezone.utc)
            self._changed_profiles = dict.fromkeys(profile_paths(config), modified)
        self.interval_edits = {}
        self.home = Path.home() if home is None else Path(home)
        self.executable_lookup = executable_lookup
        self.restart_service = restart_service
        self.cache_path = CACHE_PATH if cache_path is None else Path(cache_path)
        self.settings_path = project_settings_path()
        self.project_updater = (
            ProjectUpdater(path, Path(__file__).resolve(), settings_path=self.settings_path)
            if project_updater is None
            else project_updater
        )
        self.background_runner = (
            run_in_background if background_runner is None else background_runner
        )
        self.choose_project_directory = (
            self._choose_project_directory
            if choose_project_directory is None
            else choose_project_directory
        )
        self.confirm_update = (
            self._confirm_project_update
            if confirm_update is None
            else confirm_update
        )
        self.confirm_frontend_sync = (
            self._confirm_frontend_sync
            if confirm_frontend_sync is None
            else confirm_frontend_sync
        )
        self._update_check = None
        self._update_busy = False
        self.connect("delete-event", self._on_delete_event)

        self.stack = Gtk.Stack()
        header = Gtk.HeaderBar(title=APP_NAME, show_close_button=True)
        header.set_custom_title(Gtk.StackSwitcher(stack=self.stack))
        title = heading(APP_NAME)
        title.set_tooltip_text(f"Arquivo: {path}")
        header.pack_start(title)
        self.set_titlebar(header)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)
        outer.pack_start(self.stack, True, True, 0)
        self._build_pending_bar(outer)
        self._build_accounts(self._page("accounts", "Contas"))
        self._render_panel_mode(self._page("panel", "Painel"))
        self._render_project_updates(self._page("updates", "Atualizações"))
        self._watch_cache()

    def _watch_cache(self):
        # A new snapshot can arrive after the service restart has returned.
        try:
            monitor = Gio.File.new_for_path(str(self.cache_path)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
        except GLib.Error:
            return  # The next interaction will still refresh account states.
        monitor.connect("changed", self._on_cache_changed)
        self.connect("destroy", lambda _window: monitor.cancel())

    def _on_cache_changed(self, _monitor, _file, _other_file, event):
        if event in (Gio.FileMonitorEvent.CHANGES_DONE_HINT, Gio.FileMonitorEvent.DELETED):
            self._refresh_account_states()

    def _apply_style(self):
        apply_editor_theme(self)
        self.set_name("ai-limits-editor")
        style = Gtk.CssProvider()
        style.load_from_data(b"""
            #ai-limits-editor .interval-error { font-weight: bold; }
            #ai-limits-editor .boxed-list { border: 1px solid alpha(currentColor, 0.25); border-radius: 8px; }
            #ai-limits-editor .usage-badge { background: alpha(currentColor, 0.09); border-radius: 12px; padding: 4px 9px; font-size: 90%; }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.connect("destroy", lambda window: Gtk.StyleContext.remove_provider_for_screen(
            window.get_screen(), style
        ))

    def _page(self, name, title):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack.add_titled(page, name, title)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        page.pack_start(scroll, True, True, 0)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin=20)
        scroll.add(content)
        return content

    def _build_pending_bar(self, outer):
        self.pending = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        outer.add(self.pending)
        bar = Gtk.ActionBar()
        bar.set_margin_start(12)
        bar.set_margin_end(12)
        self.pending.add(bar)
        self.pending_label = label()
        bar.pack_start(self.pending_label)
        self.save_button = button("Salvar", self.on_save)
        self.save_button.get_style_context().add_class("suggested-action")
        bar.pack_end(self.save_button)
        bar.pack_end(button("Descartar", self._discard))

    def _build_accounts(self, parent):
        intro = Gtk.Box(spacing=16)
        intro.pack_start(label(
            "A autenticação continua nos CLIs. Desativar ou remover não apaga sessões."
        ), True, True, 0)
        self.add_button = Gtk.MenuButton(label="＋ Adicionar conta", valign=Gtk.Align.CENTER)
        intro.add(self.add_button)
        parent.add(intro)
        self.account_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        parent.add(self.account_box)
        self.status = label()
        self.status.set_margin_start(20)
        self.status.set_margin_end(20)
        self.status.set_margin_bottom(8)
        self.status.set_lines(3)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_no_show_all(True)
        self.status.connect("notify::label", self._show_status)
        self.retry_restart = button("Tentar reiniciar novamente", self._restart_monitor)
        self.retry_restart.set_no_show_all(True)
        self.retry_restart.set_margin_end(16)
        footer = Gtk.Box(spacing=8)
        footer.pack_start(self.status, True, True, 0)
        footer.add(self.retry_restart)
        self.stack.get_child_by_name("accounts").add(footer)
        self._render_accounts()

    @staticmethod
    def _show_status(status, _property):
        status.set_visible(bool(status.get_text()))
        status.set_tooltip_text(status.get_text())

    def _render_panel_mode(self, parent):
        parent.add(heading("Exibição no painel"))
        parent.add(label("A escolha é salva automaticamente para o GNOME e o Cinnamon.", dim=True))
        try:
            mode = load_settings(self.settings_path).get("panelMode")
        except (OSError, ValueError):
            mode = None
        self._saved_panel_mode = mode if mode in ("max", "summary") else "full"
        self.panel_modes = {}
        group = boxed_list()
        parent.add(group)
        previous = None
        for mode, title, preview in (
            ("full", "Sessão e semana por conta", "CP 28·5  CB1 0·8"),
            ("max", "Limite mais crítico por conta", "CP 28%  CB1 8%"),
            ("summary", "Resumo por provedor", "28% ×1  14% ×5"),
        ):
            radio = Gtk.RadioButton.new_from_widget(previous)
            line = Gtk.Box(spacing=16, margin=14)
            line.pack_start(label(title), True, True, 0)
            example = label()
            example.set_markup(f"<tt>{preview}</tt>")
            line.add(example)
            radio.add(line)
            group.add(radio)
            self.panel_modes[mode] = radio
            previous = radio
        self.panel_modes[self._saved_panel_mode].set_active(True)
        for mode, radio in self.panel_modes.items():
            radio.connect("toggled", self._on_panel_mode_changed, mode)
        self.panel_status = label()
        parent.add(self.panel_status)

    def _on_panel_mode_changed(self, radio, mode):
        if not radio.get_active() or mode == self._saved_panel_mode:
            return
        try:
            save_settings(self.settings_path, panelMode=mode)
        except (OSError, ValueError) as error:
            self.panel_modes[self._saved_panel_mode].set_active(True)
            self.panel_status.set_text(f"Não foi possível salvar o modo do painel: {error}")
            return
        self._saved_panel_mode = mode
        self.panel_status.set_text("Modo salvo. Abra o menu do painel para ver a mudança.")

    def _render_project_updates(self, parent):
        parent.add(heading("Atualizações"))
        group = boxed_list()
        parent.add(group)

        def add_row(title, state, *actions):
            row = Gtk.Box(spacing=8, margin=14)
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            info.add(heading(title))
            info.add(state)
            row.pack_start(info, True, True, 0)
            for action in actions:
                row.add(action)
            group.add(row)

        self.project_path_label = label(dim=True)
        self.project_path_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.project_path_label.set_selectable(True)
        self.choose_project_button = button("Trocar…", self._on_choose_project)
        add_row("Projeto", self.project_path_label, self.choose_project_button)
        self.update_status = label(dim=True)
        self.check_updates_button = button("Verificar", self._on_check_updates)
        self.apply_update_button = button("Aplicar atualização", self._on_apply_update)
        self.apply_update_button.set_no_show_all(True)
        self.apply_update_button.get_style_context().add_class("suggested-action")
        add_row("Código", self.update_status, self.check_updates_button, self.apply_update_button)
        self.sync_frontend_button = button("Sincronizar", self._on_sync_frontend)
        self.reload_frontend_button = button(
            "Recarregar extensão" if self._is_gnome_frontend() else "Recarregar applet",
            self._on_reload_frontend,
        )
        self.reload_frontend_button.set_no_show_all(True)
        frontend = {"gnome": "Extensão GNOME", "cinnamon": "Applet Cinnamon"}.get(
            getattr(self.project_updater, "frontend", None), "Instalação não identificada"
        )
        self.frontend_status = label(frontend, dim=True)
        add_row("Interface instalada", self.frontend_status,
                self.sync_frontend_button, self.reload_frontend_button)
        self.operation_status = label()
        parent.add(self.operation_status)

        self._refresh_project_path_label()
        if self.project_updater.project_path is not None:
            self.update_status.set_text("Verifique se há commits disponíveis.")
        else:
            detail = getattr(self.project_updater, "project_path_error", None)
            self.update_status.set_text(
                f"Escolha a pasta raiz do clone. {detail}" if detail else
                "Escolha a pasta raiz do clone para verificar atualizações."
            )
        self._refresh_project_update_controls()

    def _refresh_project_path_label(self):
        project_path = self.project_updater.project_path
        self.project_path_label.set_text(
            str(project_path) if project_path is not None else "Projeto não selecionado"
        )

    def _refresh_project_update_controls(self):
        available = not self._update_busy
        has_project = self.project_updater.project_path is not None
        self.choose_project_button.set_sensitive(available)
        for radio in self.panel_modes.values():
            radio.set_sensitive(available)
        self.check_updates_button.set_sensitive(available and has_project)
        can_apply = (
            self._update_check is not None and self._update_check.can_apply
        )
        self.apply_update_button.set_visible(can_apply)
        self.apply_update_button.set_sensitive(available and can_apply)
        can_sync_frontend = getattr(
            self.project_updater, "can_sync_frontend", False
        )
        self.sync_frontend_button.set_sensitive(
            available and has_project and can_sync_frontend
        )
        can_reload = bool(getattr(self.project_updater, "can_reload_frontend", False))
        self.reload_frontend_button.set_visible(can_reload)
        self.reload_frontend_button.set_sensitive(available and can_reload)
        self.retry_restart.set_sensitive(available)
        self.save_button.set_sensitive(available and not self._invalid_intervals())

    def _on_delete_event(self, _window, _event):
        if self._update_busy:
            self.stack.set_visible_child_name("updates")
            self.operation_status.set_text("Uma atualização está em andamento. Aguarde antes de fechar.")
            return True
        if not self._has_changes():
            return False
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            text="Salvar alterações nas contas antes de fechar?",
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Descartar", Gtk.ResponseType.REJECT)
        save = dialog.add_button("Salvar", Gtk.ResponseType.ACCEPT)
        if self._invalid_intervals():
            save.set_sensitive(False)
            dialog.format_secondary_text("Cancele e corrija o intervalo personalizado para salvar.")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            return not self.on_save(None)
        return response != Gtk.ResponseType.REJECT

    def _choose_project_directory(self):
        dialog = Gtk.FileChooserDialog(
            title="Escolher pasta do projeto",
            parent=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Escolher", Gtk.ResponseType.ACCEPT)
        current_path = self.project_updater.project_path
        current_folder = (
            current_path if current_path is not None and current_path.is_dir() else self.home
        )
        dialog.set_current_folder(str(current_folder))
        try:
            response = dialog.run()
            selected_path = (
                dialog.get_filename()
                if response == Gtk.ResponseType.ACCEPT
                else None
            )
        finally:
            dialog.destroy()
        return Path(selected_path) if selected_path else None

    def _confirm_project_update(self, update_check):
        commits = "\n".join(update_check.commits)
        details = (
            f"{update_check.behind} commit(s) serão aplicados em:\n"
            f"{update_check.project_path}\n\n{commits}\n\n"
            "O clone será avançado, as dependências instaladas, o projeto compilado "
            "e o serviço do usuário reiniciado."
        )
        dialog = Gtk.MessageDialog(
            parent=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Aplicar atualização do projeto?",
        )
        dialog.format_secondary_text(details)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Aplicar", Gtk.ResponseType.ACCEPT)
        try:
            return dialog.run() == Gtk.ResponseType.ACCEPT
        finally:
            dialog.destroy()

    def _confirm_frontend_sync(self):
        details = (
            "Os arquivos da interface instalada serão substituídos pelos arquivos "
            f"atuais deste clone:\n{self.project_updater.project_path}\n\n"
            "Nenhum build nem reinício do serviço será executado. "
            + self._frontend_activation_hint()
        )
        dialog = Gtk.MessageDialog(
            parent=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Sincronizar interface instalada?",
        )
        dialog.format_secondary_text(details)
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Sincronizar", Gtk.ResponseType.ACCEPT)
        try:
            return dialog.run() == Gtk.ResponseType.ACCEPT
        finally:
            dialog.destroy()

    def _start_project_operation(self, operation, on_success, *, failure_stage):
        if self._update_busy:
            return
        self._update_busy = True
        self._refresh_project_update_controls()
        try:
            self.background_runner(
                operation,
                on_success,
                lambda error: self._on_project_update_error(error, failure_stage),
            )
        except Exception as error:
            self._on_project_update_error(error, failure_stage)

    def _on_choose_project(self, _button):
        if self._update_busy:
            return
        selected_path = self.choose_project_directory()
        if selected_path is None:
            return
        self._update_check = None
        self.update_status.set_text("Validando a pasta do projeto…")
        self._start_project_operation(
            lambda: self.project_updater.set_project_path(selected_path),
            self._on_project_path_selected,
            failure_stage="caminho",
        )

    def _on_project_path_selected(self, _project_path):
        self._update_busy = False
        self.operation_status.set_text("")
        self._refresh_project_path_label()
        self.update_status.set_text("Projeto selecionado. Verifique se há atualizações.")
        self._refresh_project_update_controls()

    def _on_check_updates(self, _button):
        if self._update_busy or self.project_updater.project_path is None:
            return
        self._update_check = None
        self.update_status.set_text("Verificando atualizações…")
        self._start_project_operation(
            self.project_updater.check_for_updates,
            self._on_updates_checked,
            failure_stage="verificação",
        )

    def _on_updates_checked(self, update_check):
        self._update_busy = False
        self.operation_status.set_text("")
        self._update_check = update_check
        self._refresh_project_path_label()
        self.update_status.set_text(self._format_update_check(update_check))
        self._refresh_project_update_controls()

    @staticmethod
    def _format_update_check(update_check):
        if update_check.behind == 0 and update_check.ahead == 0:
            return "Nenhuma atualização disponível."
        if update_check.dirty:
            return (
                f"{update_check.behind} atualização(ões) disponível(is), mas o clone "
                "contém alterações locais. Resolva-as antes de aplicar."
            )
        if update_check.ahead and update_check.behind:
            return "A branch local divergiu do upstream; fast-forward não é possível."
        if update_check.can_apply:
            summaries = "\n".join(update_check.commits)
            return (
                f"{update_check.behind} atualização(ões) disponível(is):\n{summaries}"
            )
        if update_check.ahead:
            return "A branch local contém commits que não estão no upstream."
        return "O clone não está em um estado seguro para fast-forward."

    def _on_apply_update(self, _button):
        if (
            self._update_busy
            or self._update_check is None
            or not self._update_check.can_apply
        ):
            return
        update_check = self._update_check
        if not self.confirm_update(update_check):
            return
        self._update_check = None
        self.update_status.set_text("Aplicando atualização confirmada…")
        self._start_project_operation(
            lambda: self.project_updater.apply_updates(update_check),
            self._on_update_applied,
            failure_stage="aplicação",
        )

    def _on_sync_frontend(self, _button):
        if (
            self._update_busy
            or self.project_updater.project_path is None
            or not getattr(self.project_updater, "can_sync_frontend", False)
        ):
            return
        if not self.confirm_frontend_sync():
            return
        self.operation_status.set_text("Sincronizando interface instalada…")
        self._start_project_operation(
            self.project_updater.sync_current_frontend,
            self._on_frontend_synced,
            failure_stage="sincronização da interface",
        )

    def _on_frontend_synced(self, _result):
        self._update_busy = False
        self.operation_status.set_text(
            "Interface instalada sincronizada a partir do clone; nenhum build foi "
            "executado e o serviço não foi reiniciado. "
            + self._frontend_activation_hint()
        )
        self._refresh_project_update_controls()

    def _is_gnome_frontend(self):
        return getattr(self.project_updater, "frontend", None) == "gnome"

    def _frontend_activation_hint(self):
        if getattr(self.project_updater, "can_reload_frontend", False):
            button = "Recarregar extensão" if self._is_gnome_frontend() else "Recarregar applet"
            return f"Clique em {button} para ativar a interface, sem sair da sessão."
        if self._is_gnome_frontend():
            return ("A extensão foi instalada com o novo carregador. Encerre a sessão uma "
                    "vez para ativá-lo; depois, as atualizações serão aplicadas sem logout.")
        return "Para ativar JavaScript já carregado, pode ser necessário recarregar a sessão."

    def _on_reload_frontend(self, _button):
        if self._update_busy or not getattr(self.project_updater, "can_reload_frontend", False):
            return
        self.operation_status.set_text(
            ("Recarregando apenas a extensão" if self._is_gnome_frontend() else "Recarregando apenas o applet")
            + "; seus programas continuarão abertos…"
        )
        self._start_project_operation(
            self.project_updater.reload_frontend,
            self._on_frontend_reloaded,
            failure_stage="reload",
        )

    def _on_frontend_reloaded(self, _result):
        self._update_busy = False
        self.operation_status.set_text(
            ("Recarga solicitada ao GNOME Shell. " if self._is_gnome_frontend() else "Recarga solicitada ao Cinnamon. ")
            + "Abra o AI Limits no painel para conferir. "
            "Sua sessão e o serviço de coleta não foram reiniciados."
        )
        self._refresh_project_update_controls()

    def _on_update_applied(self, result):
        self._update_busy = False
        self.operation_status.set_text("")
        self._refresh_project_path_label()
        if result.frontend_synced:
            self.update_status.set_text(
                "Atualização aplicada e serviço reiniciado. "
                + self._frontend_activation_hint()
            )
        else:
            self.update_status.set_text(
                "Clone atualizado e serviço reiniciado, mas a instalação do frontend "
                "não foi reconhecida e não foi sincronizada."
            )
        self._refresh_project_update_controls()

    def _on_project_update_error(self, error, failure_stage):
        self._update_busy = False
        stage = getattr(error, "stage", failure_stage)
        message = getattr(error, "message", str(error))
        status = f"Falha na etapa {stage}: {message}"
        if getattr(error, "checkout_updated", False):
            status += ". O clone avançou; nenhum rollback automático foi executado"
        if stage == "restart":
            if getattr(error, "frontend_synced", False):
                status += ". Os arquivos do frontend foram sincronizados"
            status += ". O serviço não teve o reinício confirmado"
        if failure_stage in ("sincronização da interface", "reload"):
            self.operation_status.set_text(status)
        else:
            self.operation_status.set_text("")
            self.update_status.set_text(status)
        self._refresh_project_update_controls()

    @staticmethod
    def _provider_label(provider):
        return "Claude" if provider == "claude" else "Codex"

    def _configured_profile_paths(self, provider):
        path_key = "configDir" if provider == "claude" else "homeDir"
        return {
            str(Path(account[path_key]).expanduser().resolve(strict=False))
            for account in self._draft["accounts"]
            if account["provider"] == provider and account.get(path_key)
        }

    def _render_accounts(self):
        for key in self.interval_edits.keys() - profile_paths(self._draft).keys():
            del self.interval_edits[key]
        for child in self.account_box.get_children():
            child.destroy()
        self.rows = {}
        legacy = self._draft.get("pollIntervalSeconds")
        if legacy:
            notice = Gtk.InfoBar(message_type=Gtk.MessageType.INFO)
            notice.get_content_area().add(label(
                f"Configuração antiga: {legacy} s nas contas sem intervalo próprio."
            ))
            notice.add_button("Usar recomendados", Gtk.ResponseType.APPLY)
            notice.connect("response", self._use_recommended)
            self.account_box.add(notice)

        menu = Gtk.Menu()
        profiles = discover_default_profiles(self.home, self.executable_lookup)
        detected = {item["provider"]: item["profile_path"] for item in profiles}
        for provider in ("claude", "codex"):
            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            section.add(heading(provider.upper()))
            group = boxed_list()
            for account in self._draft["accounts"]:
                if account["provider"] == provider:
                    row = AccountRow(self, account)
                    self.rows[account["id"]] = row
                    group.add(row)
            if group.get_children():
                section.add(group)
            self._profile_actions(menu, section, provider, detected.get(provider))
            self.account_box.add(section)
        self.add_button.set_popup(menu)
        self.add_button.set_sensitive(bool(menu.get_children()))
        menu.show_all()
        self.account_box.show_all()
        self._refresh_account_states()
        self._refresh_pending()

    def _profile_actions(self, menu, section, provider, profile):
        name = self._provider_label(provider)
        command = "claude auth login" if provider == "claude" else "codex login"
        if not provider_cli_available(provider, self.executable_lookup):
            section.add(label(f"Instale o CLI e autentique pelo terminal com {command}.", dim=True))
            return
        if profile is None:
            section.add(label(
                f"Perfil padrão não encontrado. Escolha outra pasta ou execute {command}.", dim=True
            ))
        elif str(Path(profile).resolve()) not in self._configured_profile_paths(provider):
            item = Gtk.MenuItem(label=f"Adicionar {name} padrão")
            item.connect("activate", lambda _: self._add_profile(
                provider, profile, f"{name} pessoal", "remaining"
            ))
            menu.append(item)
        custom = Gtk.MenuItem(label=f"Outra conta {name}…")
        custom.connect("activate", self._choose_custom_profile, provider)
        menu.append(custom)

    def _use_recommended(self, _bar, response):
        if response != Gtk.ResponseType.APPLY:
            return
        self._draft.pop("pollIntervalSeconds", None)
        self._render_accounts()

    def _refresh_account_states(self):
        accounts = self._draft["accounts"]
        enabled_count = sum(item.get("enabled", True) for item in accounts)
        # A replacement profile keeps the account ID, but the old reading belongs to its former folder.
        saved_profiles = profile_paths(self.config)
        draft_profiles = profile_paths(self._draft)
        matching = [
            item for item in accounts
            if saved_profiles.get(item["id"]) == draft_profiles[item["id"]]
        ]
        duplicates, created, usage = account_snapshot(
            matching, self.cache_path, changed_profiles=self._changed_profiles
        )
        timestamp = self._format_snapshot_timestamp(created)
        when = f"na consulta de {timestamp}" if timestamp else "na última consulta"
        for account in accounts:
            key = account["id"]
            row = self.rows[key]
            enabled = account.get("enabled", True)
            can_remove = enabled_count > int(enabled)
            row.remove_button.set_sensitive(can_remove)
            row.monitor.set_sensitive(not enabled or can_remove)
            for control in (row.monitor, row.remove_button):
                control.set_tooltip_text(
                    None if control.get_sensitive() else "Mantenha pelo menos uma conta monitorada."
                )
            if not enabled:
                text, tip = "desativada", "O perfil está salvo e não será consultado."
            elif key in duplicates:
                text = "mesmo e-mail"
                tip = f"Mesmo e-mail observado {when}. Também aparece em {', '.join(duplicates[key])}."
            elif key in usage:
                used = usage[key]
                if account.get("displayMode", "remaining") == "used":
                    text = f"{used:.0f}% usado"
                else:
                    text = f"{100 - used:.0f}% restante"
                tip = "Maior percentual usado entre os períodos disponíveis."
                if timestamp:
                    tip += f" Cache gerado em {timestamp}."
            else:
                text, tip = "sem dados", "Nenhum uso disponível no cache."
            row.badge.set_text(text)
            row.badge.set_tooltip_text(tip)

    def _draft_account(self, account_id):
        return next(item for item in self._draft["accounts"] if item["id"] == account_id)

    def _has_changes(self):
        return bool(self.interval_edits) or self._draft != self.config

    def _invalid_intervals(self):
        return any(not valid_interval(text) for text in self.interval_edits.values())

    def _refresh_pending(self):
        original = {a["id"]: a for a in self.config["accounts"]}
        current = {a["id"]: a for a in self._draft["accounts"]}
        # Undoing an edit must also restore implicit defaults in older files.
        defaults = {"enabled": True, "displayMode": "remaining", "collectionMode": "hybrid"}
        changes = len(original.keys() ^ current.keys())
        for key in original.keys() & current.keys():
            before, after = original[key], current[key]
            for field, default in defaults.items():
                if field not in before and after.get(field) == default:
                    after.pop(field)
            fields = {field for field in before.keys() | after.keys() if before.get(field) != after.get(field)}
            if key in self.interval_edits:
                fields.add("remotePollIntervalSeconds")
            changes += len(fields)
        changes += self._draft.get("pollIntervalSeconds") != self.config.get("pollIntervalSeconds")
        self.pending_label.set_text(
            "1 alteração não salva" if changes == 1 else f"{changes} alterações não salvas"
        )
        self.pending.set_reveal_child(self._has_changes())
        self.save_button.set_sensitive(not self._update_busy and not self._invalid_intervals())
        if not self.retry_restart.get_visible():
            self.status.set_text("")

    def _discard(self, _button):
        self.interval_edits.clear()
        self._draft = copy.deepcopy(self.config)
        self._render_accounts()

    def _update_collection(self, account_id, mode, seconds, path):
        account = self._draft_account(account_id)
        # Drop the previous (possibly incomplete) path before validating its replacement.
        account.pop("externalUsagePath", None)
        try:
            self._draft = update_collection_settings(
                self._draft, account_id, collection_mode=mode,
                remote_poll_interval_seconds=seconds, external_usage_path=path,
            )
        except ValueError as error:
            # Keep all edits while another field is invalid. save_config revalidates the draft.
            account["collectionMode"] = mode
            account.pop("remotePollIntervalSeconds", None)
            if seconds is not None:
                account["remotePollIntervalSeconds"] = seconds
            if path:
                account["externalUsagePath"] = path
            self._refresh_pending()
            self.status.set_text(str(error))
            return
        self._refresh_pending()

    def _choose_integration(self, _button, account_id):
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, text="Integração com a statusline do Claude",
            message_type=Gtk.MessageType.QUESTION,
        )
        dialog.format_secondary_text(
            "A coleta local depende dos campos do CLI. Planos Team podem exigir consulta remota. "
            "Revise a proposta antes de habilitar a integração."
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        actions = ("preview", "install", "remove")
        for index, name in enumerate(("Visualizar", "Habilitar…", "Remover…")):
            dialog.add_button(name, index)
        response = dialog.run()
        dialog.destroy()
        if response in range(len(actions)):
            self._integration(actions[response], account_id)

    def _integration(self, action, account_id):
        if self._has_changes():
            self.status.set_text(
                "Salve primeiro as alterações de contas antes de gerenciar a integração."
            )
            return
        node = self.executable_lookup("node")
        entrypoint = self.path.parent.parent / "dist" / "index.js"
        if not node or not entrypoint.is_file():
            self.status.set_text(
                "CLI do monitor indisponível: compile o projeto e disponibilize Node no PATH."
            )
            return

        def run(kind, callback, preview_id=None):
            def worker():
                try:
                    command = [
                        node,
                        str(entrypoint),
                        "integration",
                        kind,
                        "--account",
                        account_id,
                    ]
                    if kind in ("install", "remove"):
                        command.append("--confirm")
                    if kind == "install":
                        command.extend(["--preview", preview_id])
                    result = subprocess.run(
                        command,
                        env={**os.environ, "AI_LIMITS_CONFIG": str(self.path)},
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    output = result.stdout if result.returncode == 0 else result.stderr
                except (OSError, subprocess.SubprocessError) as error:
                    output = str(error)
                GLib.idle_add(callback, output)

            Thread(target=worker, name="claude-integration", daemon=True).start()

        def confirm(output):
            preview = None
            if action == "remove":
                detail = (
                    "Remover somente a integração instalada pelo monitor? "
                    "Alterações posteriores serão preservadas."
                )
            else:
                try:
                    preview = json.loads(output)
                    detail = "\n".join(preview.get("warnings", []))
                    detail += "\n\nStatusline proposta:\n" + preview["proposed"]
                except (ValueError, KeyError, TypeError):
                    self.status.set_text(output[:2000])
                    return False

            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.OK_CANCEL,
                text={"preview": "Visualizar integração", "install": "Habilitar integração?",
                      "remove": "Remover integração?"}[action],
            )
            dialog.format_secondary_text(detail)
            response = dialog.run()
            dialog.destroy()
            if response == Gtk.ResponseType.OK and action != "preview":
                run(
                    action,
                    lambda message: self.status.set_text(message[:2000]) or False,
                    preview["previewId"] if action == "install" else None,
                )
            return False

        if action == "remove":
            confirm("")
        else:
            run("preview", confirm)

    @staticmethod
    def _format_snapshot_timestamp(value):
        if not isinstance(value, str):
            return None
        try:
            return (
                datetime.fromisoformat(value.replace("Z", "+00:00"))
                .astimezone()
                .strftime("%d/%m/%Y %H:%M")
            )
        except ValueError:
            return None

    def _on_label_changed(self, entry, account_id):
        self._draft_account(account_id)["label"] = entry.get_text()
        self._refresh_pending()

    def on_mode_changed(self, combo, account_id):
        self._draft_account(account_id)["displayMode"] = combo.get_active_id()
        self._refresh_account_states()
        self._refresh_pending()

    def _on_enabled_toggled(self, switch, _property, account_id):
        try:
            self._draft = update_account_enabled(
                self._draft, account_id, enabled=switch.get_active()
            )
        except ValueError as error:
            self._render_accounts()
            self.status.set_text(str(error))
            return
        self._refresh_account_states()
        self._refresh_pending()

    def _choose_replacement_profile(self, _button, account_id):
        account = next(
            item for item in self._draft["accounts"] if item["id"] == account_id
        )
        path_key = "configDir" if account["provider"] == "claude" else "homeDir"
        current_profile = Path(account[path_key]).expanduser()
        chooser = Gtk.FileChooserDialog(
            title=f"Escolher perfil {self._provider_label(account['provider'])}",
            parent=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        chooser.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        chooser.add_button("Escolher", Gtk.ResponseType.ACCEPT)
        chooser.set_current_folder(
            str(current_profile if current_profile.is_dir() else self.home)
        )
        response = chooser.run()
        profile_path = (
            chooser.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        )
        chooser.destroy()
        if not profile_path:
            return

        try:
            self._draft = update_account_profile(
                self._draft, account_id, profile_path
            )
        except (OSError, ValueError) as error:
            self.status.set_text(f"Não foi possível trocar o perfil: {error}")
            return
        self._render_accounts()

    def _add_profile(self, provider, profile_path, label, display_mode):
        try:
            self._draft = add_account(self._draft, provider, profile_path, label, display_mode)
        except (OSError, ValueError) as error:
            self.status.set_text(f"Não foi possível adicionar a conta: {error}")
            return
        self._render_accounts()

    def _choose_custom_profile(self, _button, provider):
        command = "claude auth login" if provider == "claude" else "codex login"
        if not provider_cli_available(provider, self.executable_lookup):
            self.status.set_text(f"Instale o CLI e autentique pelo terminal: {command}")
            return

        chooser = Gtk.FileChooserDialog(
            title=f"Escolher perfil {self._provider_label(provider)}",
            parent=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        chooser.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        chooser.add_button("Escolher", Gtk.ResponseType.ACCEPT)
        chooser.set_current_folder(str(self.home))
        response = chooser.run()
        profile_path = chooser.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        chooser.destroy()
        if not profile_path:
            return

        dialog = Gtk.Dialog(
            title=f"Adicionar conta {self._provider_label(provider)}",
            parent=self,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Adicionar", Gtk.ResponseType.ACCEPT)
        fields = dialog.get_content_area()
        fields.set_spacing(8)
        fields.pack_start(Gtk.Label(label="Nome exibido"), False, False, 0)
        label_entry = Gtk.Entry()
        label_entry.set_text(self._next_account_label(provider))
        label_entry.set_placeholder_text("Rótulo da conta")
        fields.pack_start(label_entry, False, False, 0)
        fields.pack_start(Gtk.Label(label="Percentual exibido"), False, False, 0)
        mode_combo = Gtk.ComboBoxText()
        mode_combo.append("remaining", "% restante")
        mode_combo.append("used", "% usado")
        mode_combo.set_active_id("remaining")
        fields.pack_start(mode_combo, False, False, 0)
        dialog.show_all()
        response = dialog.run()
        label = label_entry.get_text()
        display_mode = mode_combo.get_active_id()
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            self._add_profile(provider, profile_path, label, display_mode)

    def _next_account_label(self, provider):
        count = sum(account["provider"] == provider for account in self._draft["accounts"])
        name = self._provider_label(provider)
        return f"{name} pessoal" if count == 0 else f"{name} conta {count + 1}"

    def _remove_account(self, _button, account_id):
        account = self._draft_account(account_id)
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            text=f"Remover “{account['label']}” do monitor?",
        )
        dialog.format_secondary_text("A pasta do perfil e a sessão do CLI serão preservadas.")
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        confirm = dialog.add_button("Remover conta", Gtk.ResponseType.ACCEPT)
        confirm.get_style_context().add_class("destructive-action")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT:
            return
        try:
            self._draft = remove_account(self._draft, account_id)
        except ValueError as error:
            self.status.set_text(str(error))
            return
        self._render_accounts()

    def _conflict_dialog(self):
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
            text="O arquivo de contas mudou fora do editor.",
        )
        dialog.format_secondary_text(
            "Recarregar descarta o rascunho e lê o arquivo atual. "
            "Sobrescrever substitui as alterações externas pelo seu rascunho."
        )
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        dialog.add_button("Recarregar", Gtk.ResponseType.REJECT)
        overwrite = dialog.add_button("Sobrescrever", Gtk.ResponseType.ACCEPT)
        overwrite.get_style_context().add_class("destructive-action")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        return dialog

    def _accept_config(self, config, content):
        before = profile_paths(self.config)
        now = datetime.now(timezone.utc)
        for key, path in profile_paths(config).items():
            if before.get(key) != path:
                self._changed_profiles[key] = now
        self.config = copy.deepcopy(config)
        self._saved_content = content

    def _write_draft(self):
        expected = self._saved_content
        while True:
            try:
                content = save_config(self.path, self._draft, expected_content=expected)
            except ConfigChangedError as conflict:
                dialog = self._conflict_dialog()
                response = dialog.run()
                dialog.destroy()
                if response == Gtk.ResponseType.REJECT:
                    content = self.path.read_bytes()
                    self._accept_config(parse_config(self.path, content), content)
                    self._discard(None)
                    self.status.set_text("Contas recarregadas do disco.")
                if response != Gtk.ResponseType.ACCEPT:
                    return False
                # The confirmation applies only to the revision just detected.
                expected = conflict.current
            else:
                self._accept_config(self._draft, content)
                return True

    def on_save(self, _button):
        if self._update_busy:
            self.status.set_text("Uma atualização está em andamento. Por favor, aguarde antes de salvar.")
            return False
        if not self._has_changes():
            return True
        self.stack.set_visible_child_name("accounts")
        if self._invalid_intervals():
            self.status.set_text("Corrija o intervalo personalizado antes de salvar.")
            return False
        for key in list(self.interval_edits):
            self.rows[key].commit_seconds()
        if not self._has_changes():
            return True
        try:
            if not self._write_draft():
                return False
        except (OSError, ValueError) as error:
            self.status.set_text(f"Não foi possível salvar ou recarregar: {error}")
            return False

        self._refresh_pending()
        self._refresh_account_states()
        return self._restart_monitor()

    def _restart_monitor(self, _button=None):
        if self._update_busy:
            return False
        try:
            self.restart_service()
        except subprocess.TimeoutExpired as error:
            detail = error.stderr or str(error)
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", errors="replace")
            self.status.set_text(f"Configuração salva, mas o reinício excedeu o tempo limite: {detail}")
        except (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
            self.status.set_text(f"Configuração salva, mas o reinício falhou: {error}")
        else:
            self.retry_restart.hide()
            self.status.set_text("Configuração salva. Reinício do monitor solicitado.")
            return True
        self.retry_restart.show()
        return False


def show_error(message):
    dialog = Gtk.MessageDialog(
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text=APP_NAME,
    )
    dialog.format_secondary_text(message)
    dialog.run()
    dialog.destroy()


def activate_editor(application):
    active = application.get_active_window()
    if active is not None:
        active.present()
        return
    path = config_path()
    if path is None:
        show_error(
            "Não foi possível localizar um accounts.json existente. Instale e configure "
            "primeiro o AI Limits Monitor e consulte as instruções de instalação; "
            "esta tela não cria a configuração inicial."
        )
        return

    try:
        content = path.read_bytes()
        config = parse_config(path, content)
    except (OSError, ValueError) as error:
        show_error(f"Não foi possível ler a configuração:\n{error}")
        return

    window = ConfigurationWindow(path, config, saved_content=content)
    application.add_window(window)
    window.show_all()


def create_application():
    application = Gtk.Application(
        application_id="io.github.vlduggen.AiLimitsMonitor.Configure",
        flags=Gio.ApplicationFlags.FLAGS_NONE,
    )
    application.connect("activate", activate_editor)
    return application


def main():
    return create_application().run(None)


if __name__ == "__main__":
    raise SystemExit(main())
