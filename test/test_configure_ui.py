import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cinnamon"))
import configure
from configure import ConfigurationWindow
from project_updates import ProjectUpdateError


def descendants(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from descendants(child)


class FakeProjectUpdater:
    def __init__(self, project_path):
        self.project_path = Path(project_path)
        self.set_project_path_calls = []
        self.check_result = None
        self.apply_result = SimpleNamespace(
            frontend_synced=False,
            service_restarted=True,
        )
        self.apply_error = None
        self.apply_calls = 0
        self.apply_confirmed_update = None
        self.can_sync_frontend = True
        self.sync_error = None
        self.sync_calls = 0

    def set_project_path(self, path):
        selected_path = Path(path)
        self.set_project_path_calls.append(selected_path)
        self.project_path = selected_path
        return selected_path

    def check_for_updates(self):
        return self.check_result

    def apply_updates(self, confirmed_update):
        self.apply_calls += 1
        self.apply_confirmed_update = confirmed_update
        if self.apply_error is not None:
            raise self.apply_error
        return self.apply_result

    def sync_current_frontend(self):
        self.sync_calls += 1
        if self.sync_error is not None:
            raise self.sync_error


class ConfigurationWindowTests(unittest.TestCase):
    def test_collectionControlsUpdateOnlyCollectionSettingsInDraft(self):
        profile = self.home / ".claude"
        profile.mkdir()
        config = {"accounts": [{
            **self.account_config("claude", "claude-default", "Claude pessoal", profile),
            "customField": "preserved",
        }]}
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")
        widgets = list(descendants(window))
        collection_mode = next(
            widget for widget in widgets
            if isinstance(widget, Gtk.ComboBoxText) and widget.get_active_id() == "hybrid"
        )
        interval = window.rows["claude-default"].seconds
        external_path = next(
            widget for widget in widgets
            if isinstance(widget, Gtk.Entry)
            and widget.get_placeholder_text() == "Exportação claude-hud (opcional, caminho absoluto)"
        )

        collection_mode.set_active_id("local-only")
        window.rows["claude-default"].interval.set_active_id("custom")
        interval.set_text("600")
        interval.emit("activate")
        external_path.set_text(str(self.root / "usage.json"))

        account = window._draft["accounts"][0]
        self.assertEqual(account["collectionMode"], "local-only")
        self.assertEqual(account["remotePollIntervalSeconds"], 600)
        self.assertEqual(account["externalUsagePath"], str(self.root / "usage.json"))
        self.assertEqual(account["customField"], "preserved")

    def test_installCarriesTheExactPreviewApprovedInTheDialog(self):
        config = {"accounts": [self.account_config("claude", "a", "Claude", self.home / ".claude")]}
        self.write_config(config)
        dist = self.root / "dist"
        dist.mkdir()
        (dist / "index.js").write_text("", encoding="utf-8")
        window = self.make_window(config, executable_lookup=lambda name: "/usr/bin/node")
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            if "preview" in command:
                return SimpleNamespace(returncode=0, stdout=json.dumps({"previewId": "approved-token", "proposed": "approved-settings", "warnings": []}), stderr="")
            return SimpleNamespace(returncode=0, stdout="installed", stderr="")
        with patch.object(configure.subprocess, "run", side_effect=run), patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.OK):
            window._integration("install", "a")
            deadline = time.monotonic() + 2
            while len(calls) < 2 and time.monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.01)
        self.assertEqual(len(calls), 2)
        install = calls[1]
        self.assertIn("--preview", install)
        self.assertEqual(install[install.index("--preview") + 1], "approved-token")

    def setUp(self):
        Gtk.init_check([])
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config-home")})
        environment.start()
        self.addCleanup(environment.stop)
        self.home = self.root / "home"
        self.home.mkdir()
        self.path = self.root / "config" / "accounts.json"
        self.path.parent.mkdir()
        self.cache_path = self.root / "usage.json"
        self.restart_calls = []
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.destroy()
        self.temporary_directory.cleanup()

    def make_window(
        self,
        config,
        executable_lookup,
        restart_service=None,
        *,
        project_updater=None,
        background_runner=None,
        choose_project_directory=None,
        confirm_update=None,
        confirm_frontend_sync=None,
    ):
        dependencies = {
            "project_updater": project_updater,
            "background_runner": background_runner,
            "choose_project_directory": choose_project_directory,
            "confirm_update": confirm_update,
            "confirm_frontend_sync": confirm_frontend_sync,
        }
        dependencies = {
            name: dependency
            for name, dependency in dependencies.items()
            if dependency is not None
        }
        try:
            window = ConfigurationWindow(
                self.path,
                config,
                home=self.home,
                executable_lookup=executable_lookup,
                restart_service=restart_service or (
                    lambda: self.restart_calls.append("restart")
                ),
                cache_path=self.cache_path,
                **dependencies,
            )
        except TypeError as error:
            self.fail(f"ConfigurationWindow lacks injectable account-manager behavior: {error}")
        window.stack.show_all()  # Make pages selectable without mapping a desktop window.
        self.windows.append(window)
        return window

    def updater(self, *, can_apply=False, behind=0, dirty=False):
        project_updater = FakeProjectUpdater(self.root / "checkout with spaces")
        project_updater.check_result = SimpleNamespace(
            project_path=project_updater.project_path,
            ahead=0,
            behind=behind,
            dirty=dirty,
            commits=("abc1234 atualizacao disponível",) if behind else (),
            can_apply=can_apply,
        )
        return project_updater

    @staticmethod
    def immediate_background_runner(operation, on_success, on_error):
        try:
            on_success(operation())
        except Exception as error:
            on_error(error)

    def basic_config(self):
        profile = self.home / ".codex"
        profile.mkdir(exist_ok=True)
        return {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", profile),
        ]}

    def test_updateSectionShowsResolvedProjectPath(self):
        project_updater = self.updater()
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
        )

        labels = [
            widget.get_text()
            for widget in descendants(window)
            if isinstance(widget, Gtk.Label)
        ]
        self.assertEqual(
            [window.stack.child_get_property(page, "title") for page in window.stack.get_children()],
            ["Contas", "Painel", "Atualizações"],
        )
        self.assertIn(str(project_updater.project_path), labels)

    def test_chooseProjectPersistsCustomPath(self):
        project_updater = self.updater()
        selected_path = self.root / "another checkout"
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            choose_project_directory=lambda: selected_path,
        )

        self.button_by_label(window, "Trocar…").clicked()

        self.assertEqual(project_updater.set_project_path_calls, [selected_path])
        self.assertEqual(project_updater.project_path, selected_path)
        self.assertIn(
            str(selected_path),
            [
                widget.get_text()
                for widget in descendants(window)
                if isinstance(widget, Gtk.Label)
            ],
        )

    def test_checkButtonShowsAvailableUpdatesAndEnablesApply(self):
        project_updater = self.updater(can_apply=True, behind=1)
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
        )
        apply_button = self.button_by_label(window, "Aplicar atualização")
        self.assertFalse(apply_button.get_sensitive())
        self.assertFalse(apply_button.get_visible())

        self.button_by_label(window, "Verificar").clicked()

        self.assertTrue(apply_button.get_sensitive())
        self.assertTrue(apply_button.get_visible())
        status = window.update_status.get_text()
        self.assertIn("1", status)
        self.assertIn("abc1234 atualizacao disponível", status)

    def test_checkWithNoUpdatesKeepsApplyDisabled(self):
        project_updater = self.updater()
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
        )

        self.button_by_label(window, "Verificar").clicked()

        self.assertFalse(self.button_by_label(window, "Aplicar atualização").get_sensitive())
        self.assertIn("Nenhuma atualização", window.update_status.get_text())

    def test_applyRequiresConfirmation(self):
        project_updater = self.updater(can_apply=True, behind=1)
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_update=lambda _check: False,
        )
        self.button_by_label(window, "Verificar").clicked()

        self.button_by_label(window, "Aplicar atualização").clicked()

        self.assertEqual(project_updater.apply_calls, 0)

    def test_syncFrontendButtonRequiresRecognizedInstalledFrontend(self):
        project_updater = self.updater()
        project_updater.can_sync_frontend = False
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
        )

        sync_button = self.button_by_label(window, "Sincronizar")

        self.assertFalse(sync_button.get_sensitive())

    def test_syncFrontendCancellationDoesNotStartCopy(self):
        project_updater = self.updater()
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_frontend_sync=lambda: False,
        )

        self.button_by_label(window, "Sincronizar").clicked()

        self.assertEqual(project_updater.sync_calls, 0)
        self.assertEqual(project_updater.apply_calls, 0)
        self.assertEqual(self.restart_calls, [])

    def test_syncFrontendUsesIndependentActionAndKeepsUpdateCheck(self):
        project_updater = self.updater(can_apply=True, behind=1)
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_frontend_sync=lambda: True,
        )
        self.button_by_label(window, "Verificar").clicked()
        confirmed_update = window._update_check

        self.button_by_label(window, "Sincronizar").clicked()

        self.assertEqual(project_updater.sync_calls, 1)
        self.assertEqual(project_updater.apply_calls, 0)
        self.assertIs(window._update_check, confirmed_update)
        self.assertTrue(self.button_by_label(window, "Aplicar atualização").get_sensitive())
        self.assertEqual(self.restart_calls, [])
        status = window.operation_status.get_text().lower()
        self.assertIn("recarregar a sessão", status)
        self.assertIn("nenhum build foi executado", status)
        self.assertIn("serviço não foi reiniciado", status)

    def test_reloadAppletIsExplicitAndDoesNotRestartTheCollector(self):
        project_updater = self.updater()
        project_updater.can_reload_frontend = True
        reload_calls = []
        project_updater.reload_frontend = lambda: reload_calls.append(True)
        window = self.make_window(
            self.basic_config(), lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
        )
        self.assertEqual(reload_calls, [])
        self.button_by_label(window, "Recarregar applet").clicked()
        self.assertEqual(reload_calls, [True])
        self.assertEqual(self.restart_calls, [])
        self.assertIn("Recarga solicitada", window.operation_status.get_text())

    def test_syncFrontendFailurePreservesApplyUpdateAndReportsStage(self):
        project_updater = self.updater(can_apply=True, behind=1)
        project_updater.sync_error = ProjectUpdateError(
            "frontend", "copy failed", False
        )
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_frontend_sync=lambda: True,
        )
        self.button_by_label(window, "Verificar").clicked()
        confirmed_update = window._update_check

        self.button_by_label(window, "Sincronizar").clicked()

        self.assertEqual(project_updater.apply_calls, 0)
        self.assertIs(window._update_check, confirmed_update)
        self.assertTrue(self.button_by_label(window, "Aplicar atualização").get_sensitive())
        self.assertIn("frontend", window.operation_status.get_text())
        self.assertIn("copy failed", window.operation_status.get_text())
        self.assertEqual(self.restart_calls, [])

    def test_backgroundOperationDisablesDuplicateActions(self):
        project_updater = self.updater(can_apply=True, behind=1)
        pending_operations = []

        def queued_background_runner(operation, on_success, on_error):
            pending_operations.append((operation, on_success, on_error))

        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=queued_background_runner,
        )
        check_button = self.button_by_label(window, "Verificar")
        check_button.clicked()
        check_button.clicked()

        self.assertEqual(len(pending_operations), 1)
        self.assertFalse(check_button.get_sensitive())
        self.assertFalse(self.button_by_label(window, "Trocar…").get_sensitive())
        self.assertFalse(self.button_by_label(window, "Aplicar atualização").get_sensitive())
        self.assertTrue(window.emit("delete-event", None))
        self.assertFalse(self.button_by_label(window, "Salvar").get_sensitive())

    def test_saveCannotRestartServiceDuringProjectUpdate(self):
        project_updater = self.updater(can_apply=True, behind=1)
        config = self.basic_config()
        self.write_config(config)
        pending_operations = []

        def queued_background_runner(operation, on_success, on_error):
            pending_operations.append((operation, on_success, on_error))

        window = self.make_window(
            config,
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=queued_background_runner,
            confirm_update=lambda _check: True,
        )
        self.button_by_label(window, "Verificar").clicked()
        operation, on_success, _on_error = pending_operations.pop()
        on_success(operation())
        self.button_by_label(window, "Aplicar atualização").clicked()

        save_button = self.button_by_label(window, "Salvar")
        self.assertFalse(save_button.get_sensitive())
        window.on_save(None)

        self.assertEqual(self.restart_calls, [])
        self.assertIn("aguarde", window.status.get_text().lower())

    def test_windowCannotCloseWhileProjectUpdateIsRunning(self):
        project_updater = self.updater()
        pending_operations = []

        def queued_background_runner(operation, on_success, on_error):
            pending_operations.append((operation, on_success, on_error))

        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=queued_background_runner,
        )
        destroyed = []
        window.connect("destroy", lambda *_args: destroyed.append(True))
        self.button_by_label(window, "Verificar").clicked()

        delete_event_was_blocked = window.emit("delete-event", None)

        self.assertTrue(delete_event_was_blocked)
        self.assertEqual(destroyed, [])
        self.assertEqual(window.stack.get_visible_child_name(), "updates")
        self.assertIn("aguarde", window.operation_status.get_text().lower())

    def test_updateFailureShowsStageWithoutClaimingSuccess(self):
        project_updater = self.updater(can_apply=True, behind=1)
        project_updater.apply_error = ProjectUpdateError("build", "build failed", True)
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_update=lambda _check: True,
        )
        self.button_by_label(window, "Verificar").clicked()

        self.button_by_label(window, "Aplicar atualização").clicked()

        status = window.update_status.get_text()
        self.assertIn("build", status)
        self.assertIn("build failed", status)
        self.assertIn("avançou", status)
        self.assertNotIn("Atualização concluída", status)

    def test_restartFailureShowsServiceWasNotConfirmed(self):
        project_updater = self.updater(can_apply=True, behind=1)
        project_updater.apply_error = ProjectUpdateError(
            "restart", "service unavailable", True, frontend_synced=True
        )
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_update=lambda _check: True,
        )
        self.button_by_label(window, "Verificar").clicked()

        self.button_by_label(window, "Aplicar atualização").clicked()

        status = window.update_status.get_text()
        self.assertIn("restart", status)
        self.assertIn("Os arquivos do frontend foram sincronizados", status)
        self.assertIn("não teve o reinício confirmado", status)
        self.assertNotIn("Atualização aplicada", status)

    def test_updateSuccessWarnsShellReloadMayBeNeeded(self):
        project_updater = self.updater(can_apply=True, behind=1)
        project_updater.apply_result = SimpleNamespace(
            frontend_synced=True,
            service_restarted=True,
        )
        window = self.make_window(
            self.basic_config(),
            lambda _name: "/usr/bin/provider-cli",
            project_updater=project_updater,
            background_runner=self.immediate_background_runner,
            confirm_update=lambda _check: True,
        )
        self.button_by_label(window, "Verificar").clicked()

        self.button_by_label(window, "Aplicar atualização").clicked()

        status = window.update_status.get_text().lower()
        self.assertIn("recarregar a sessão", status)
        self.assertIs(
            project_updater.apply_confirmed_update,
            project_updater.check_result,
        )

    def write_config(self, config):
        self.path.write_text(json.dumps(config), encoding="utf-8")

    def account_config(self, provider, account_id, label, profile_path):
        path_key = "configDir" if provider == "claude" else "homeDir"
        return {
            "id": account_id,
            "label": label,
            "provider": provider,
            path_key: str(profile_path),
            "displayMode": "remaining",
        }

    def button_by_label(self, window, label):
        button = next((
            widget for widget in descendants(window)
            if isinstance(widget, Gtk.Button) and widget.get_label() == label
        ), None)
        self.assertIsNotNone(button, f"missing button: {label}")
        return button

    def menu_items(self, window):
        return {item.get_label(): item for item in window.add_button.get_popup().get_children()}

    def test_pendingChangesAreReversibleAndDiscardRestoresSavedAccounts(self):
        window = self.make_window(self.basic_config(), lambda _: None)
        row = window.rows["codex-default"]
        self.assertFalse(window.pending.get_reveal_child())
        row.name_entry.set_text("Novo")
        self.assertTrue(window.pending.get_reveal_child())
        self.assertEqual(window.pending_label.get_text(), "1 alteração não salva")
        row.name_entry.set_text("Codex pessoal")
        self.assertFalse(window.pending.get_reveal_child())
        row.display.set_active_id("used")
        row.collection.set_active_id("remote-only")
        self.assertEqual(window.pending_label.get_text(), "2 alterações não salvas")
        row.collection.set_active_id("hybrid")
        row.display.set_active_id("remaining")
        self.assertFalse(window.pending.get_reveal_child())
        row.name_entry.set_text("Rascunho")
        window.stack.set_visible_child_name("panel")
        window.panel_modes["max"].set_active(True)
        self.button_by_label(window, "Descartar").clicked()
        self.assertTrue(window.panel_modes["max"].get_active())
        self.assertEqual(window.rows["codex-default"].name_entry.get_text(), "Codex pessoal")
        self.assertEqual(window._draft, window.config)
        self.assertFalse(window.pending.get_reveal_child())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.restart_calls, [])

    def test_closePromptsOnlyForChangesAndBlocksFailedSave(self):
        window = self.make_window(self.basic_config(), lambda _: None)
        with patch.object(Gtk.MessageDialog, "run") as ask:
            self.assertFalse(window.emit("delete-event", None))
            ask.assert_not_called()
            row = window.rows["codex-default"]
            row.name_entry.set_text("")
            ask.return_value = Gtk.ResponseType.ACCEPT
            self.assertTrue(window.emit("delete-event", None))
            row.name_entry.set_text("Novo")
            ask.return_value = Gtk.ResponseType.CANCEL
            self.assertTrue(window.emit("delete-event", None))
            ask.return_value = Gtk.ResponseType.REJECT
            self.assertFalse(window.emit("delete-event", None))
            self.assertEqual(self.restart_calls, [])
            row.name_entry.set_text("Salvo")
            ask.return_value = Gtk.ResponseType.ACCEPT
            self.assertFalse(window.emit("delete-event", None))
            self.assertEqual(self.restart_calls, ["restart"])
            self.assertFalse(window.pending.get_reveal_child())
            self.assertEqual(json.loads(self.path.read_text())["accounts"][0]["label"], "Salvo")

    def test_secondActivationPresentsExistingEditorWithoutReloading(self):
        app = configure.create_application()
        self.assertEqual(app.get_application_id(), "io.github.vlduggen.AiLimitsMonitor.Configure")
        self.assertFalse(app.get_flags() & configure.Gio.ApplicationFlags.NON_UNIQUE)
        window = self.make_window(self.basic_config(), lambda _: None)
        window.rows["codex-default"].name_entry.set_text("Rascunho")
        with patch.object(app, "get_active_window", return_value=window), \
                patch.object(window, "present") as present, patch("configure.config_path") as lookup:
            configure.activate_editor(app)
        present.assert_called_once()
        lookup.assert_not_called()
        self.assertEqual(window._draft["accounts"][0]["label"], "Rascunho")

    def test_externalEditCanCancelOrReloadWithoutWritingOrRestarting(self):
        config = self.basic_config()
        self.write_config(config)
        window = self.make_window(config, lambda _: None)
        window.rows["codex-default"].name_entry.set_text("Rascunho")
        external = self.basic_config()
        external["accounts"][0]["label"] = "Externo"
        self.write_config(external)
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.CANCEL):
            self.assertFalse(window.on_save(None))
        self.assertEqual(json.loads(self.path.read_text()), external)
        self.assertEqual(window._draft["accounts"][0]["label"], "Rascunho")
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.REJECT):
            self.assertFalse(window.on_save(None))
        self.assertEqual(window.rows["codex-default"].name_entry.get_text(), "Externo")
        self.assertFalse(window.pending.get_reveal_child())
        self.assertEqual(self.restart_calls, [])
        self.assertEqual(json.loads(self.path.read_text()), external)

    def test_externalChangeRequiresExplicitOverwriteAndRechecksDuringDialog(self):
        config = self.basic_config()
        self.write_config(config)
        window = self.make_window(config, lambda _: None)
        row = window.rows["codex-default"]
        row.name_entry.set_text("Meu rascunho")
        self.path.write_text("{")
        def answer():
            self.path.write_text("{}")
            return Gtk.ResponseType.ACCEPT
        with patch.object(Gtk.MessageDialog, "run", side_effect=answer) as ask:
            self.assertTrue(window.on_save(None))
            self.assertEqual(ask.call_count, 2)
            row.name_entry.set_text("Outra edição")
            self.assertTrue(window.on_save(None))
            self.assertEqual(ask.call_count, 2)
        self.assertEqual(json.loads(self.path.read_text()), window._draft)
        self.assertEqual(self.restart_calls, ["restart", "restart"])

    def test_customIntervalWaitsForConfirmationAndRejectsIncompleteOrInvalidInput(self):
        config = self.basic_config()
        config["accounts"][0]["remotePollIntervalSeconds"] = 333
        self.write_config(config)
        window = self.make_window(config, lambda _: None)
        row = window.rows["codex-default"]
        for value in ("", "0", "29", "86401", "3.5", "9", "90", "900", "9000", "90000"):
            row.seconds.set_text(value)
            self.assertEqual(window._draft, config)
            self.assertTrue(window.pending.get_reveal_child())
            invalid = value not in ("90", "900", "9000")
            self.assertEqual(row.interval_error.get_visible(), invalid)
            self.assertEqual(window.save_button.get_sensitive(), not invalid)
            if invalid:
                self.assertFalse(window.on_save(None))
                self.assertEqual(row.seconds.get_text(), value)
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.CANCEL):
            self.assertTrue(window.emit("delete-event", None))
        self.assertEqual(self.restart_calls, [])
        self.assertEqual(json.loads(self.path.read_text()), config)
        row.seconds.set_text("86400")
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.ACCEPT):
            self.assertFalse(window.emit("delete-event", None))
        self.assertEqual(json.loads(self.path.read_text())["accounts"][0]["remotePollIntervalSeconds"], 86400)

    def test_intervalCommitsOnceOnEnterOrFocusOut(self):
        config = self.basic_config()
        config["accounts"][0]["remotePollIntervalSeconds"] = 37
        window = self.make_window(config, lambda _: None)
        row = window.rows["codex-default"]
        with patch.object(window, "_update_collection", wraps=window._update_collection) as update:
            row.seconds.set_text("30")
            row.seconds.emit("activate")
            row.seconds.emit("focus-out-event", None)
            self.assertEqual(update.call_count, 1)
            self.assertEqual(window._draft["accounts"][0]["remotePollIntervalSeconds"], 30)
            row.seconds.set_text("39")
            row.seconds.emit("focus-out-event", None)
            self.assertEqual(update.call_count, 2)
            self.assertEqual(window._draft["accounts"][0]["remotePollIntervalSeconds"], 39)

    def test_retryRestartDoesNotSaveAgain(self):
        config = self.basic_config()
        self.write_config(config)
        def restart():
            self.restart_calls.append("restart")
            if len(self.restart_calls) == 1:
                raise RuntimeError("falha simulada")
        window = self.make_window(config, lambda _: None, restart_service=restart)
        window.rows["codex-default"].name_entry.set_text("Salvo")
        with patch("configure.save_config", wraps=configure.save_config) as save:
            self.assertFalse(window.on_save(None))
            self.assertFalse(window.pending.get_reveal_child())
            self.assertTrue(window.retry_restart.get_visible())
            window.retry_restart.clicked()
            self.assertFalse(window.retry_restart.get_visible())
            save.assert_called_once()
        self.assertEqual(self.restart_calls, ["restart", "restart"])

    def test_legacyAllDisabledOpensForRepairButCannotBeSaved(self):
        config = self.basic_config()
        config["accounts"][0]["enabled"] = False
        self.write_config(config)
        window = self.make_window(configure.load_config(self.path), lambda _: None)
        row = window.rows["codex-default"]
        row.name_entry.set_text("Alterado")
        self.assertFalse(window.on_save(None))
        self.assertIn("pelo menos uma conta monitorada", window.status.get_text())
        self.assertEqual(json.loads(self.path.read_text()), config)
        self.assertTrue(row.monitor.get_sensitive())
        row.monitor.set_active(True)
        self.assertTrue(window.on_save(None))

    def test_profileChangeAndNewAccountRequireNewerSnapshotForUsageAndIdentity(self):
        config = self.basic_config()
        self.write_config(config)
        window = self.make_window(config, lambda _: "/bin/cli")
        old = config["accounts"][0]["homeDir"]
        new = self.home / "replacement"
        extra = self.home / "extra"
        new.mkdir()
        extra.mkdir()
        window._draft = configure.update_account_profile(window._draft, "codex-default", str(new))
        window._add_profile("codex", str(extra), "Extra", "used")
        first, second = window._draft["accounts"]
        def snapshot(when, duplicate=False):
            self.cache_path.write_text(json.dumps({
                "createdAt": when,
                "accounts": [
                    dict(id=item["id"], provider="codex", status="ok",
                         email="same@example.test" if duplicate else None,
                         windows=[{"usedPercent": 87}])
                    for item in (first, second)
                ],
            }))
            window._refresh_account_states()
            return [row.badge.get_text() for row in window.rows.values()]

        missing = ["sem dados", "sem dados"]
        self.assertEqual(snapshot("2001-01-01T00:00:00Z"), missing)
        self.assertTrue(window.on_save(None))
        self.assertEqual(snapshot("2001-01-01T00:00:00Z", True), missing)
        self.assertEqual(snapshot(None), missing)
        self.assertEqual(snapshot("2099-01-01T00:00:00Z"), ["13% restante", "87% usado"])
        self.assertEqual(snapshot("2099-01-01T00:00:00Z", True), ["mesmo e-mail"] * 2)
        window._draft = configure.update_account_profile(window._draft, "codex-default", old)
        window._render_accounts()
        self.assertEqual(snapshot("2099-01-01T00:00:00Z", True), ["sem dados", "87% usado"])

    def test_reopenAfterProfileSaveRejectsOlderSnapshotUntilCacheRefresh(self):
        config = self.basic_config()
        self.write_config(config)
        snapshot = {"createdAt": "2000-01-01T00:00:00Z", "accounts": [{
            "provider": "codex", "id": "codex-default", "status": "ok",
            "windows": [{"usedPercent": 14}],
        }]}
        self.cache_path.write_text(json.dumps(snapshot))
        window = self.make_window(config, lambda _: None)
        row = window.rows["codex-default"]
        self.assertEqual(row.badge.get_text(), "sem dados")
        snapshot["createdAt"] = "2099-01-01T00:00:00Z"
        self.cache_path.write_text(json.dumps(snapshot))
        window._on_cache_changed(None, None, None, configure.Gio.FileMonitorEvent.CHANGES_DONE_HINT)
        self.assertEqual(row.badge.get_text(), "86% restante")

    def test_customIntervalFromDefaultDoesNotCommitPartialInput(self):
        config = self.basic_config()
        window = self.make_window(config, lambda _: None)
        row = window.rows["codex-default"]
        row.interval.set_active_id("custom")
        row.seconds.set_text("9000")
        self.assertEqual(window._draft, config)
        row.seconds.set_text("90000")
        row.seconds.emit("focus-out-event", None)
        self.assertEqual(window._draft, config)
        self.assertFalse(window.save_button.get_sensitive())
        window._render_accounts()
        row = window.rows["codex-default"]
        self.assertTrue(row.details.get_reveal_child())
        self.assertEqual(row.seconds.get_text(), "90000")
        row.interval.set_active_id("default")
        self.assertFalse(row.interval_error.get_visible())
        self.assertFalse(window.pending.get_reveal_child())

    def test_legacyIntervalIsInheritedUntilExplicitMigrationForAllProfiles(self):
        config = self.basic_config()
        config["pollIntervalSeconds"] = 333
        config["accounts"].append(dict(
            self.account_config("claude", "c", "Claude", self.home / ".claude"),
            remotePollIntervalSeconds=743, enabled=False,
        ))
        window = self.make_window(config, lambda _: None)
        self.assertEqual(sum(isinstance(w, Gtk.InfoBar) for w in descendants(window)), 1)
        row = window.rows["codex-default"]
        self.assertIn("333", row.interval.get_active_text())
        self.assertEqual(window.rows["c"].interval.get_active_id(), "custom")
        self.assertEqual(window.rows["c"].seconds.get_text(), "743")
        row.collection.set_active_id("remote-only")
        self.assertNotIn("remotePollIntervalSeconds", window._draft["accounts"][0])
        self.assertEqual(window._draft["pollIntervalSeconds"], 333)
        self.button_by_label(window, "Usar recomendados").clicked()
        self.assertNotIn("pollIntervalSeconds", window._draft)
        self.assertNotIn("remotePollIntervalSeconds", window._draft["accounts"][0])
        self.assertEqual(window._draft["accounts"][1]["remotePollIntervalSeconds"], 743)
        self.assertEqual(window.rows["codex-default"].interval.get_active_text(), "Padrão (2 min)")
        self.assertFalse(any(isinstance(w, Gtk.InfoBar) for w in descendants(window)))
        self.button_by_label(window, "Descartar").clicked()
        self.assertEqual(window._draft, config)

    def test_intervalPresetsCustomAndImplicitDefault(self):
        window = self.make_window(self.basic_config(), lambda _: None)
        row = window.rows["codex-default"]
        self.assertEqual(row.interval.get_active_text(), "Padrão (2 min)")
        for seconds in (60, 120, 300, 600, 1800):
            row.interval.set_active_id(str(seconds))
            self.assertEqual(window._draft["accounts"][0]["remotePollIntervalSeconds"], seconds)
        row.interval.set_active_id("custom")
        self.assertTrue(row.seconds.get_visible())
        row.seconds.set_text("49")
        row.seconds.emit("activate")
        self.assertEqual(window._draft["accounts"][0]["remotePollIntervalSeconds"], 49)
        row.seconds.set_text("337")
        row.seconds.emit("activate")
        self.assertEqual(window._draft["accounts"][0]["remotePollIntervalSeconds"], 337)
        row.interval.set_active_id("default")
        self.assertFalse(row.seconds.get_visible())
        self.assertEqual(window._draft, window.config)

    def test_invalidExportCannotSilentlySaveOtherEdits(self):
        config = {"accounts": [self.account_config("claude", "a", "Claude", self.home / ".claude")]}
        window = self.make_window(config, lambda _: None)
        row = window.rows["a"]
        row.external_path.set_text("relativo")
        self.assertTrue(window.pending.get_reveal_child())
        self.assertIn("absoluto", window.status.get_text())
        row.name_entry.set_text("Outro")
        window.save_button.clicked()
        self.assertFalse(self.path.exists())
        row.external_path.set_text("/tmp/example.json")
        window.save_button.clicked()
        self.assertEqual(self.restart_calls, ["restart"])

    def test_nameEntryIndicatesInlineEditing(self):
        window = self.make_window(self.basic_config(), lambda _: None)
        name = window.rows["codex-default"].name_entry
        self.assertTrue(name.get_editable())
        self.assertTrue(name.get_has_frame())
        self.assertEqual(name.get_icon_name(Gtk.EntryIconPosition.SECONDARY), "document-edit-symbolic")

    def test_badgeUsesLargestCachedUsageAndRejectsInvalidValues(self):
        self.cache_path.write_text(json.dumps({"accounts": [{
            "id": "codex-default", "provider": "codex", "status": "ok",
            "windows": [{"usedPercent": n} for n in [5, 28, 101, "bad"]],
        }]}))
        window = self.make_window(self.basic_config(), lambda _: None)
        row = window.rows["codex-default"]
        self.assertEqual(row.badge.get_text(), "72% restante")
        row.display.set_active_id("used")
        self.assertEqual(row.badge.get_text(), "28% usado")
        window._draft["accounts"][0]["homeDir"] = str(self.home / "replacement")
        window._render_accounts()
        self.assertEqual(window.rows["codex-default"].badge.get_text(), "sem dados")

    def test_existingConfigurationShowsAccountFieldsAndAddActions(self):
        codex_profile = self.home / ".codex"
        claude_profile = self.home / ".claude"
        codex_profile.mkdir()
        claude_profile.mkdir()
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", codex_profile),
        ]}
        self.write_config(config)
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        widgets = list(descendants(window))
        entry_values = [widget.get_text() for widget in widgets if isinstance(widget, Gtk.Entry)]
        display_modes = [
            widget.get_active_id()
            for widget in widgets
            if isinstance(widget, Gtk.ComboBoxText)
        ]
        buttons = [widget.get_label() for widget in widgets if isinstance(widget, Gtk.Button)]

        self.assertIn("Codex pessoal", entry_values)
        self.assertIn("remaining", display_modes)
        self.assertIn("Adicionar Claude padrão", self.menu_items(window))
        self.assertNotIn("Adicionar Codex padrão", self.menu_items(window))
        self.assertIn("Outra conta Claude…", self.menu_items(window))
        self.assertIn("Outra conta Codex…", self.menu_items(window))
        self.assertIn("Salvar", buttons)
        self.assertIn("hybrid", display_modes)

    def test_addAndRemoveAccountChangesDraftUntilSave(self):
        codex_profile = self.home / ".codex"
        claude_profile = self.home / ".claude"
        codex_profile.mkdir()
        claude_profile.mkdir()
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", codex_profile),
        ]}
        self.write_config(config)
        original_contents = self.path.read_text(encoding="utf-8")
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        self.menu_items(window)["Adicionar Claude padrão"].activate()
        entry_values = [
            widget.get_text()
            for widget in descendants(window)
            if isinstance(widget, Gtk.Entry)
        ]
        self.assertIn("Claude pessoal", entry_values)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original_contents)
        self.assertEqual(self.restart_calls, [])

        remove = self.button_by_label(window, "Remover conta")
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.CANCEL):
            remove.clicked()
        self.assertEqual(len(window._draft["accounts"]), 2)
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.ACCEPT):
            remove.clicked()
        self.assertFalse(window.pending.get_reveal_child())
        remaining_entries = [
            widget.get_text()
            for widget in descendants(window)
            if isinstance(widget, Gtk.Entry)
        ]
        self.assertEqual(sum(value in ("Codex pessoal", "Claude pessoal") for value in remaining_entries), 1)
        self.assertEqual(self.restart_calls, [])
        self.assertFalse(self.button_by_label(window, "Remover conta").get_sensitive())

    def test_screenCanDisableAndEnableAccountsAndWarnAboutSameObservedIdentity(self):
        first_profile = self.home / ".claude-first"
        second_profile = self.home / ".claude-second"
        first_profile.mkdir()
        second_profile.mkdir()
        first = self.account_config(
            "claude", "claude-first", "Claude padrão", first_profile
        )
        second = self.account_config(
            "claude", "claude-second", "Claude pessoal", second_profile
        )
        second["enabled"] = False
        config = {"accounts": [first, second]}
        self.write_config(config)
        os.utime(self.path, (1, 1))
        self.cache_path.write_text(json.dumps({
            "createdAt": "2026-10-26T12:00:00Z",
            "accounts": [
                {"id": "claude-first", "provider": "claude", "email": "same@example.test"},
                {"id": "claude-second", "provider": "claude", "email": "SAME@example.test"},
            ],
        }), encoding="utf-8")

        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        badge = window.rows["claude-first"].badge
        self.assertEqual(badge.get_text(), "mesmo e-mail")
        self.assertIn("Mesmo e-mail observado na consulta de", badge.get_tooltip_text())
        self.assertIn("Claude pessoal", badge.get_tooltip_text())
        self.assertEqual(window.rows["claude-second"].badge.get_text(), "desativada")
        self.assertTrue(window.rows["claude-first"].monitor.get_active())
        self.assertFalse(window.rows["claude-second"].monitor.get_active())

        window.rows["claude-second"].monitor.set_active(True)
        self.assertTrue(window._draft["accounts"][1]["enabled"])
        window.rows["claude-first"].monitor.set_active(False)
        self.assertFalse(window._draft["accounts"][0]["enabled"])
        self.assertEqual(self.restart_calls, [])

        self.button_by_label(window, "Salvar").clicked()
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(saved["accounts"][0]["enabled"])
        self.assertTrue(saved["accounts"][1]["enabled"])
        self.assertEqual(self.restart_calls, ["restart"])

    def testOnlyEnabledAccountCannotBeTurnedOff(self):
        profile = self.home / ".claude"
        profile.mkdir()
        config = {"accounts": [
            self.account_config("claude", "claude-only", "Claude pessoal", profile),
        ]}
        self.write_config(config)
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        monitor = window.rows["claude-only"].monitor
        self.assertFalse(monitor.get_sensitive())
        self.assertTrue(monitor.get_active())
        self.assertIn("Trocar pasta…", [
            widget.get_label()
            for widget in descendants(window)
            if isinstance(widget, Gtk.Button)
        ])

    def test_removeButtonCannotLeaveOnlyDisabledAccounts(self):
        active_profile = self.home / ".claude-active"
        disabled_profile = self.home / ".claude-disabled"
        active_profile.mkdir()
        disabled_profile.mkdir()
        active = self.account_config("claude", "claude-active", "Claude ativa", active_profile)
        active["enabled"] = True
        disabled = self.account_config(
            "claude", "claude-disabled", "Claude desativada", disabled_profile
        )
        disabled["enabled"] = False
        config = {"accounts": [active, disabled]}
        self.write_config(config)
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        active_remove = window.rows["claude-active"].remove_button
        self.assertFalse(active_remove.get_sensitive())
        with patch.object(Gtk.MessageDialog, "run", return_value=Gtk.ResponseType.ACCEPT):
            window.rows["claude-disabled"].remove_button.clicked()

        self.assertEqual(
            [account["id"] for account in window._draft["accounts"]],
            ["claude-active"],
        )
        self.assertFalse(window.rows["claude-active"].remove_button.get_sensitive())

    def test_panelModePersistsIndependentlyOfAccountsAndProjectPath(self):
        from project_updates import project_settings_path, save_project_path

        settings_path = project_settings_path()
        settings_path.parent.mkdir(parents=True)
        settings_path.write_text('{"panelMode": [], "other": 42}', encoding="utf-8")
        config = {"accounts": []}
        window = self.make_window(config, lambda _name: None)
        self.assertTrue(window.panel_modes["full"].get_active())
        window.panel_modes["summary"].set_active(True)
        save_project_path(settings_path, self.root)
        reopened = self.make_window(config, lambda _name: None)
        self.assertTrue(reopened.panel_modes["summary"].get_active())
        for mode in ("max", "full"):
            reopened.panel_modes[mode].set_active(True)
            self.assertEqual(json.loads(settings_path.read_text(encoding="utf-8")), {
                "panelMode": mode, "projectPath": str(self.root), "other": 42,
            })
        self.assertEqual(self.restart_calls, [])
        self.assertFalse(self.path.exists())

    def test_invalidPanelSettingsUseFullAndReportWriteFailureWithoutOverwriting(self):
        from project_updates import project_settings_path

        settings_path = project_settings_path()
        settings_path.parent.mkdir(parents=True)
        settings_path.write_text("{", encoding="utf-8")
        window = self.make_window({"accounts": []}, lambda _name: None)
        self.assertTrue(window.panel_modes["full"].get_active())
        window.panel_modes["max"].set_active(True)
        self.assertTrue(window.panel_modes["full"].get_active())
        self.assertIn("Não foi possível salvar", window.panel_status.get_text())
        self.assertEqual(settings_path.read_text(encoding="utf-8"), "{")

    def test_saveWritesAccountsAndRestartsOnce(self):
        codex_profile = self.home / ".codex"
        codex_profile.mkdir()
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", codex_profile),
        ]}
        self.write_config(config)
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")
        display_mode = next(
            widget for widget in descendants(window)
            if isinstance(widget, Gtk.ComboBoxText)
        )
        label_entry = next(
            widget for widget in descendants(window)
            if isinstance(widget, Gtk.Entry)
        )
        display_mode.set_active_id("used")
        label_entry.set_text("Codex trabalho")

        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["accounts"][0]["displayMode"], "remaining")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["accounts"][0]["label"], "Codex pessoal")
        self.button_by_label(window, "Salvar").clicked()

        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["accounts"][0]["displayMode"], "used")
        self.assertEqual(saved["accounts"][0]["label"], "Codex trabalho")
        self.assertEqual(self.restart_calls, ["restart"])

    def test_restartFailureKeepsSavedConfigurationAndShowsError(self):
        codex_profile = self.home / ".codex"
        codex_profile.mkdir()
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", codex_profile),
        ]}
        self.write_config(config)

        def failed_restart():
            raise RuntimeError("service unavailable")

        window = self.make_window(
            config,
            lambda _name: "/usr/bin/provider-cli",
            restart_service=failed_restart,
        )
        display_mode = next(
            widget for widget in descendants(window)
            if isinstance(widget, Gtk.ComboBoxText)
        )
        display_mode.set_active_id("used")
        self.button_by_label(window, "Salvar").clicked()

        saved = json.loads(self.path.read_text(encoding="utf-8"))
        labels = [
            widget.get_text() for widget in descendants(window)
            if isinstance(widget, Gtk.Label)
        ]
        self.assertEqual(saved["accounts"][0]["displayMode"], "used")
        self.assertTrue(any("service unavailable" in label for label in labels))

    def test_restartTimeoutKeepsSavedConfigurationAndShowsError(self):
        codex_profile = self.home / ".codex"
        codex_profile.mkdir()
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", codex_profile),
        ]}
        self.write_config(config)

        def timed_out_restart():
            raise subprocess.TimeoutExpired("systemctl", 10, stderr="restart timed out")

        window = self.make_window(
            config,
            lambda _name: "/usr/bin/provider-cli",
            restart_service=timed_out_restart,
        )
        window.rows["codex-default"].display.set_active_id("used")
        window.on_save(None)

        saved = json.loads(self.path.read_text(encoding="utf-8"))
        labels = [
            widget.get_text() for widget in descendants(window)
            if isinstance(widget, Gtk.Label)
        ]
        self.assertEqual(saved["accounts"][0]["id"], "codex-default")
        self.assertTrue(any("restart timed out" in label for label in labels))

    def test_missingCliShowsOfficialLoginGuidance(self):
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", self.home / ".codex"),
        ]}
        self.write_config(config)
        window = self.make_window(config, lambda name: "/usr/bin/codex" if name == "codex" else None)

        labels = [
            widget.get_text() for widget in descendants(window)
            if isinstance(widget, Gtk.Label)
        ]

        self.assertTrue(any("claude auth login" in label for label in labels))
        self.assertNotIn("Adicionar Claude padrão", self.menu_items(window))

    def test_missingDefaultProfileShowsLoginGuidanceAndAllowsCustomFolder(self):
        config = {"accounts": [
            self.account_config("codex", "codex-default", "Codex pessoal", self.home / ".codex"),
        ]}
        self.write_config(config)
        window = self.make_window(config, lambda _name: "/usr/bin/provider-cli")

        labels = [
            widget.get_text() for widget in descendants(window)
            if isinstance(widget, Gtk.Label)
        ]

        self.assertTrue(any("claude auth login" in label for label in labels))
        self.assertIn("Outra conta Claude…", self.menu_items(window))

    def test_missingConfigExplainsPrerequisiteWithoutCreatingInitialConfig(self):
        with patch("configure.config_path", return_value=None):
            with patch("configure.show_error") as show_error:
                configure.activate_editor(configure.create_application())

        show_error.assert_called_once()
        message = show_error.call_args.args[0]
        self.assertIn("accounts.json existente", message)
        self.assertIn("configuração inicial", message)

    def test_configPathPrefersCanonicalInstallAndRetainsLegacyInstallFallbacks(self):
        with patch("pathlib.Path.home", return_value=self.home):
            importlib.reload(configure)
        self.addCleanup(importlib.reload, configure)

        candidates = [
            self.home / "ai-limits-monitor-linux" / "config" / "accounts.json",
            self.home / "ai-limits-monitor" / "config" / "accounts.json",
            self.home / "linux-mint-ai-limits-applet" / "config" / "accounts.json",
            self.home / "ai-limits-widget" / "config" / "accounts.json",
        ]
        for index, candidate in enumerate(candidates):
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_text(json.dumps({"index": index}), encoding="utf-8")

        with patch.object(
            configure, "SOURCE_TREE_CONFIG_PATH", self.root / "missing-source" / "accounts.json"
        ):
            with patch.object(configure, "CACHE_PATH", self.root / "missing-cache" / "usage.json"):
                with patch.dict(os.environ, {"AI_LIMITS_CONFIG": ""}):
                    for candidate in candidates:
                        self.assertEqual(configure.config_path(), candidate)
                        candidate.unlink()


if __name__ == "__main__":
    unittest.main()
