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
        for scheme, name, prefer_dark, expected in (
            ("prefer-dark", "Adwaita", False, "ZorinBlue-Dark"),
            ("default", "Nordic", False, "ZorinBlue-Light"),
            ("prefer-light", "Adwaita-dark", True, "ZorinBlue-Light"),
            (None, "Adwaita-dark", False, "ZorinBlue-Dark"),
            (None, "Mint-Y-Dark", False, "ZorinBlue-Dark"),
            (None, "Adwaita", True, "ZorinBlue-Dark"),
            (None, "", False, "ZorinBlue-Light"),
            ("prefer-dark", "HighContrast", False, None),
            (None, "HighContrastInverse", True, None),
        ):
            with self.subTest(scheme=scheme, name=name):
                self.assertEqual(configure.select_editor_theme(scheme, name, prefer_dark), expected)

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
                Gtk.CssProvider().load_from_path(str(path))
                css = path.read_text()
                self.assertNotIn("@import", css)
                self.assertNotIn("resource://", css)
                for url in re.findall(r'url\(([^)]+)\)', css):
                    asset = directory / url.strip('"\'')
                    self.assertTrue(asset.is_file(), asset)

    def test_missing_stylesheet_keeps_system_theme_without_reset(self):
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        with patch.dict(os.environ, GTK_THEME="Adwaita"), \
                patch.object(configure, "THEMES_DIR", Path(__file__).parent / "absent"), \
                patch.object(Gtk.StyleContext, "add_provider_for_screen") as add, \
                self.assertLogs(level="WARNING"):
            configure.apply_editor_theme(window)
        add.assert_not_called()

    def test_switches_live_and_removes_both_providers_in_high_contrast(self):
        window = Gtk.OffscreenWindow()
        self.addCleanup(window.destroy)
        settings = configure.color_scheme_settings()
        if settings is None:
            self.skipTest("color-scheme indisponível")
        # A private backend keeps the user's desktop preferences untouched.
        scheme = Gio.Settings.new_full(
            settings.props.settings_schema, Gio.memory_settings_backend_new(), None
        )
        scheme.set_string("color-scheme", "default")
        with patch.dict(os.environ, GTK_THEME="Adwaita"), \
                patch.object(configure, "color_scheme_settings", return_value=scheme):
            configure.apply_editor_theme(window)
            context = window.get_style_context()
            self.assertEqual(context.lookup_color("theme_bg_color")[1].to_string(), "rgb(234,240,246)")
            scheme.set_string("color-scheme", "prefer-dark")
            self.assertEqual(context.lookup_color("theme_bg_color")[1].to_string(), "rgb(34,43,48)")
            with patch.dict(os.environ, GTK_THEME="HighContrast"), patch.object(
                Gtk.StyleContext, "remove_provider_for_screen",
                wraps=Gtk.StyleContext.remove_provider_for_screen,
            ) as remove:
                scheme.set_string("color-scheme", "default")
                self.assertEqual(remove.call_count, 2)
