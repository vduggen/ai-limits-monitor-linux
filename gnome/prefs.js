import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class AiLimitsPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const page = new Adw.PreferencesPage({title: 'Contas'});
        const group = new Adw.PreferencesGroup({
            title: 'AI Limits Monitor for Linux',
            description: 'Gerencie contas, painel e atualizações no editor compartilhado com o Cinnamon.',
        });
        const open = new Gtk.Button({label: 'Abrir editor de contas'});
        group.add(open);
        page.add(group);
        window.add(page);

        const configurePath = this.dir.get_child('configure.py').get_path();
        const launch = () => {
            let process;
            try {
                process = Gio.Subprocess.new(['python3', configurePath], Gio.SubprocessFlags.NONE);
            } catch (error) {
                group.description = 'Não foi possível abrir o editor. ' + error.message;
                return;
            }
            open.sensitive = false;
            group.description = 'O editor de contas está aberto em uma janela separada.';
            process.wait_check_async(null, (subprocess, result) => {
                open.sensitive = true;
                try {
                    subprocess.wait_check_finish(result);
                    group.description = 'Gerencie contas, painel e atualizações no editor compartilhado.';
                } catch (error) {
                    group.description = 'O editor terminou com erro. ' + error.message;
                }
            });
        };
        open.connect('clicked', launch);
        launch();
    }
}
