import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cinnamon"))
import configure


class EditorThemeTests(unittest.TestCase):
    def test_color_scheme_takes_precedence_over_gtk_fallbacks(self):
        for scheme, name, prefer_dark, dark_background, expected in (
            ("prefer-dark", "Adwaita", False, False, "ZorinBlue-Dark"),
            ("default", "Nordic", False, True, "ZorinBlue-Dark"),
            ("default", "Nordic", True, True, "ZorinBlue-Dark"),
            ("default", "Adwaita", True, False, "ZorinBlue-Dark"),
            ("default", "Mint-Y-Dark", False, None, "ZorinBlue-Dark"),
            ("prefer-light", "Adwaita-dark", True, True, "ZorinBlue-Light"),
            (None, "Adwaita:dark", False, None, "ZorinBlue-Dark"),
            (None, "Adwaita-dark", False, False, "ZorinBlue-Light"),
            (None, "Adwaita", True, None, "ZorinBlue-Dark"),
            (None, "", False, None, "ZorinBlue-Light"),
            ("prefer-dark", "HighContrast", False, False, None),
            (None, "HighContrastInverse", True, True, None),
        ):
            with self.subTest(scheme=scheme, name=name, prefer_dark=prefer_dark):
                result = configure.select_editor_theme(scheme, name, prefer_dark, dark_background)
                self.assertEqual(result, expected)

    def test_missing_schema_or_key_is_supported(self):
        with patch.object(Gio.SettingsSchemaSource, "get_default") as source:
            source.return_value.lookup.return_value = None
            self.assertIsNone(configure.color_scheme_settings())
            source.return_value.lookup.return_value = schema = Mock()
            schema.has_key.return_value = False
            self.assertIsNone(configure.color_scheme_settings())

    def test_bundled_stylesheets_load_with_local_assets(self):
        for variant in ("ZorinBlue-Light", "ZorinBlue-Dark"):
            directory = configure.THEMES_DIR / variant / "gtk-3.0"
            for filename in ("gtk.css", "gtk-dark.css"):
                path = directory / filename
                errors = []
                provider = Gtk.CssProvider()
                provider.connect("parsing-error", lambda _provider, _section, error: errors.append(error))
                provider.load_from_path(str(path))
                self.assertEqual(errors, [], str(path))
                css = path.read_text()
                self.assertNotIn("@import", css)
                self.assertNotIn("resource://", css)
                for url in re.findall(r'url\(([^)]+)\)', css):
                    asset = directory / url.strip('"\'')
                    self.assertTrue(asset.is_file(), asset)


class LiveThemeTests(unittest.TestCase):
    def setUp(self):
        # All settings changes use an isolated, in-memory backend.
        backend = Gio.memory_settings_backend_new()
        new_full = Gio.Settings.new_full
        settings = patch.object(Gio.Settings, "new_full", side_effect=lambda schema, _, path:
                                new_full(schema, backend, path))
        settings.start()
        self.addCleanup(settings.stop)
        environment = patch.dict(os.environ, GTK_THEME="Adwaita", XDG_CURRENT_DESKTOP="GNOME")
        environment.start()
        self.addCleanup(environment.stop)
        self.window = Gtk.OffscreenWindow()
        self.addCleanup(self.window.destroy)
        self.context = self.window.get_style_context()

    def background(self):
        return self.context.lookup_color("theme_bg_color")[1].to_string()

    def test_missing_stylesheet_keeps_system_theme_without_reset(self):
        with patch.object(configure, "THEMES_DIR", Path(__file__).parent / "absent"), \
                patch.object(Gtk.StyleContext, "add_provider_for_screen") as add, \
                self.assertLogs(level="WARNING"):
            configure.apply_editor_theme(self.window)
        add.assert_not_called()

    def test_cinnamon_uses_portal_instead_of_gnome(self):
        gnome = configure.color_scheme_settings()
        if gnome:
            gnome.set_string("color-scheme", "default")
        os.environ["XDG_CURRENT_DESKTOP"] = "X-Cinnamon:GNOME"
        portal = configure.color_scheme_settings()
        if portal is None:
            self.skipTest("org.x.apps.portal indisponível")
        self.assertEqual(portal.props.schema_id, "org.x.apps.portal")
        portal.set_string("color-scheme", "prefer-dark")
        configure.apply_editor_theme(self.window)
        self.assertEqual(self.background(), "rgb(34,43,48)")
        portal.set_string("color-scheme", "prefer-light")
        self.assertEqual(self.background(), "rgb(234,240,246)")
        os.environ["XDG_CURRENT_DESKTOP"] = "Cinnamon"
        self.assertEqual(configure.color_scheme_settings().props.schema_id, "org.x.apps.portal")

    def test_default_reads_original_colors_after_removing_editor_providers(self):
        scheme = configure.color_scheme_settings()
        if scheme is None:
            self.skipTest("color-scheme indisponível")
        original = Gtk.CssProvider()
        original.load_from_data(b"@define-color theme_bg_color #434c5e; @define-color theme_fg_color #d8dee9;")
        screen = self.window.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, original, Gtk.STYLE_PROVIDER_PRIORITY_SETTINGS)
        self.addCleanup(Gtk.StyleContext.remove_provider_for_screen, screen, original)
        os.environ["GTK_THEME"] = "Nordic"
        scheme.set_string("color-scheme", "prefer-light")
        configure.apply_editor_theme(self.window)
        self.assertEqual(self.background(), "rgb(234,240,246)")
        scheme.set_string("color-scheme", "default")
        self.assertEqual(self.background(), "rgb(34,43,48)")

    def test_accessibility_setting_toggles_without_changing_theme_name(self):
        a11y = configure.desktop_settings("org.gnome.desktop.a11y.interface", "high-contrast")
        if a11y is None:
            self.skipTest("high-contrast indisponível")
        original = self.background()
        a11y.set_boolean("high-contrast", True)
        with patch.object(configure, "_editor_theme_providers", wraps=configure._editor_theme_providers) as load:
            configure.apply_editor_theme(self.window)
            load.assert_called_once_with(None)
            self.assertEqual(self.background(), original)
            a11y.set_boolean("high-contrast", False)
            self.assertIsNotNone(load.call_args.args[0])
            a11y.set_boolean("high-contrast", True)
            load.assert_called_with(None)
            self.assertEqual(self.background(), original)
            self.window.destroy()
            a11y.set_boolean("high-contrast", False)
            self.assertEqual(load.call_count, 3)

    def test_both_gtk_signals_refresh_once_and_disconnect_on_destroy(self):
        gtk = self.window.get_settings()
        with patch.object(configure, "_editor_theme_providers", return_value=()) as load:
            configure.apply_editor_theme(self.window)
            gtk.notify("gtk-application-prefer-dark-theme")
            self.assertEqual(load.call_count, 2)
            os.environ["GTK_THEME"] = "HighContrast"
            gtk.notify("gtk-theme-name")
            load.assert_called_with(None)
            self.window.destroy()
            gtk.notify("gtk-application-prefer-dark-theme")
            gtk.notify("gtk-theme-name")
            self.assertEqual(load.call_count, 3)
