"""Project clone discovery, updates and private user preferences."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from account_config import restart_user_service


PROJECT_PACKAGE_NAME = "ai-limits-monitor-linux"
CONFIGURATION_FILES = (
    "configure.py",
    "config_paths.py",
    "account_config.py",
    "project_updates.py",
)
GNOME_UUID = "ai-limits-monitor@vlduggen"
# Root of the GNOME package: the stable loader and the GTK editor.
GNOME_ROOT_FILES = ("metadata.json", "extension.js")
# Runtime loaded by the loader from versions/<id>/ (see ADR-003).
GNOME_VERSION_FILES = (
    "main.js",
    "cache-events.js",
    "dashboard.js",
    "refresh-request.js",
    "stylesheet.css",
    "claude.svg",
    "codex.svg",
)
# Runtime files that pre-loader installs kept at the root. The root
# stylesheet.css is removed by the loader itself, not here (see extension.js).
GNOME_LEGACY_ROOT_FILES = (
    "cache-events.js",
    "dashboard.js",
    "refresh-request.js",
    "snapshot.js",
    "claude.svg",
    "codex.svg",
)
GNOME_KEPT_VERSIONS = 2


def project_settings_path(
    home: Path | None = None,
    environment: Mapping[str, str] | None = None,
) -> Path:
    """Return the per-user settings file path, honoring XDG_CONFIG_HOME."""
    settings_environment = os.environ if environment is None else environment
    home_directory = Path.home() if home is None else Path(home)
    configured_home = settings_environment.get("XDG_CONFIG_HOME")
    configuration_directory = (
        Path(configured_home).expanduser()
        if configured_home and configured_home.strip()
        else home_directory / ".config"
    )
    return configuration_directory / PROJECT_PACKAGE_NAME / "settings.json"


def validate_project_path(
    path: str | Path,
    *,
    command_runner=subprocess.run,
) -> Path:
    """Return the canonical root for this project or reject the selected path."""
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise ValueError("Selecione a pasta raiz do projeto.")

    candidate = Path(path).expanduser().resolve()
    if not candidate.is_dir():
        raise ValueError(f"A pasta do projeto não existe: {candidate}")

    try:
        result = command_runner(
            ["git", "-C", str(candidate), "rev-parse", "--show-toplevel"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Não foi possível verificar o repositório Git: {error}") from error

    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        message = detail or "a pasta não pertence a um repositório Git"
        raise ValueError(f"Pasta de projeto inválida: {message}")

    repository_root = Path(result.stdout.strip()).resolve()
    if repository_root != candidate:
        raise ValueError("Selecione a raiz do repositório, não uma subpasta.")

    package_path = repository_root / "package.json"
    try:
        package = json.loads(package_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Não foi possível ler {package_path}.") from error

    if not isinstance(package, dict) or package.get("name") != PROJECT_PACKAGE_NAME:
        raise ValueError("O repositório selecionado não é o AI Limits Monitor for Linux.")

    return repository_root


def default_project_path(accounts_path: Path) -> Path | None:
    """Infer the project root only from an active config/accounts.json path."""
    accounts_file = Path(accounts_path).expanduser()
    if accounts_file.name != "accounts.json" or accounts_file.parent.name != "config":
        return None

    project_root = accounts_file.parent.parent
    try:
        return validate_project_path(project_root)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def load_settings(settings_path: Path) -> dict:
    """Read shared GTK and panel preferences without replacing invalid files."""
    path = Path(settings_path).expanduser()
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise ValueError(f"Preferências inválidas: {path}") from error

    if not isinstance(settings, dict):
        raise ValueError(f"Preferências inválidas: {path}")
    return settings


def load_project_path(settings_path: Path) -> Path | None:
    """Load a custom project path, returning None if no preference exists."""
    configured_path = load_settings(settings_path).get("projectPath")
    if not isinstance(configured_path, str) or not configured_path.strip():
        return None
    return Path(configured_path).expanduser()


def save_project_path(settings_path: Path, project_path: Path) -> None:
    selected_project = Path(project_path).expanduser().resolve()
    save_settings(settings_path, projectPath=str(selected_project))


def save_settings(settings_path: Path, **changes) -> None:
    """Merge preferences atomically with owner-only file permissions."""
    path = Path(settings_path).expanduser()
    settings = load_settings(path)
    settings.update(changes)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=".settings.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(settings, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), 0o600)
        os.replace(temporary_path, path)
    except Exception:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise


@dataclass(frozen=True)
class UpdateCheck:
    """Summary of the local branch relative to its configured upstream."""

    project_path: Path
    head_commit: str
    upstream_commit: str
    ahead: int
    behind: int
    dirty: bool
    commits: tuple[str, ...]

    @property
    def can_apply(self) -> bool:
        return self.behind > 0 and self.ahead == 0 and not self.dirty


class ProjectUpdateError(RuntimeError):
    """A project update failed, with its stage and partial-state information."""

    def __init__(
        self,
        stage: str,
        message: str,
        checkout_updated: bool,
        frontend_synced: bool | None = None,
    ):
        super().__init__(message)
        self.stage = stage
        self.message = message
        self.checkout_updated = checkout_updated
        self.frontend_synced = frontend_synced


@dataclass(frozen=True)
class UpdateApplyResult:
    """Successful update stages for the project and current frontend."""

    project_path: Path
    frontend_synced: bool
    service_restarted: bool


def detect_frontend_target(editor_path: Path) -> tuple[str, Path] | None:
    """Recognize only the installed Cinnamon applet or GNOME extension."""
    editor_directory = Path(editor_path).expanduser().resolve().parent
    if (
        editor_directory.name == "ai-limits-widget@vlduggen"
        and editor_directory.parent.name == "applets"
        and editor_directory.parent.parent.name == "cinnamon"
    ):
        return "cinnamon", editor_directory
    if (
        editor_directory.name == "ai-limits-monitor@vlduggen"
        and editor_directory.parent.name == "extensions"
        and editor_directory.parent.parent.name == "gnome-shell"
    ):
        return "gnome", editor_directory
    return None


def _predates_editor_theme(source_root: Path, frontend: str) -> bool:
    metadata_path = source_root / frontend / "metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise OSError(f"Metadados inválidos: {metadata_path}") from error
    version = metadata.get("version") if isinstance(metadata, dict) else None
    if frontend == "gnome":
        return type(version) is int and 0 < version < 19
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        return False
    return tuple(map(int, version.split("."))) < (0, 9, 0)


def _validate_theme_assets(stylesheet: Path, sources: set[Path]) -> None:
    css = stylesheet.read_text(encoding="utf-8")
    for url in re.findall(r"url\(([^)]+)\)", css):
        asset = stylesheet.parent / url.strip().strip("\"'")
        if asset not in sources or not asset.is_file():
            raise FileNotFoundError(f"Recurso do tema não encontrado: {asset}")


def _editor_theme_files(source_root: Path, target: Path, frontend: str) -> list[tuple[Path, Path]]:
    """Keep the editor's GTK resources beside configure.py in both packages."""
    themes = source_root.resolve() / "cinnamon" / "themes"
    if not themes.exists() and not themes.is_symlink() and _predates_editor_theme(source_root, frontend):
        return []
    target = target.resolve()
    sources = [themes / "GPL-2", themes / "copyright"]
    for name in ("ZorinBlue-Light", "ZorinBlue-Dark"):
        variant = themes / name
        gtk = variant / "gtk-3.0"
        sources.extend((variant / "index.theme", gtk / "gtk.css", gtk / "gtk-dark.css"))
        assets = gtk / "assets"
        if assets.resolve() != assets:
            raise OSError(f"Link simbólico inválido no tema do editor: {assets}")
        sources.extend(
            asset for asset in sorted(assets.iterdir()) if asset.suffix in (".svg", ".png")
        )

    files = []
    for source in sources:
        relative = source.relative_to(themes.parent)
        destination = target / relative
        # Nested paths must not redirect reads or writes outside the package.
        if source.is_symlink() or destination.resolve() != destination:
            raise OSError(f"Link simbólico inválido no tema do editor: {relative}")
        files.append((source, destination))
    packaged = set(sources)
    for source in sources:
        if source.suffix == ".css":
            _validate_theme_assets(source, packaged)
    for directory in {destination.parent for _, destination in files}:
        directory.mkdir(parents=True, exist_ok=True)
    return files


def sync_installed_frontend(project_root: Path, editor_path: Path) -> bool:
    """Copy source files for the frontend that launched the GTK editor."""
    detected_frontend = detect_frontend_target(editor_path)
    if detected_frontend is None:
        return False

    frontend, target = detected_frontend
    source_root = Path(project_root)
    if frontend == "gnome":
        install_gnome_extension(source_root, target)
        return True

    filenames = (
        "metadata.json",
        "applet.js",
        "settings-schema.json",
        *CONFIGURATION_FILES,
        "claude.svg",
        "codex.svg",
    )
    source_directory = source_root / "cinnamon"
    files_to_copy = [
        (source_directory / filename, target / filename)
        for filename in filenames
    ]
    files_to_copy.append(
        (source_root / "shared" / "snapshot.js", target / "ai_limits_snapshot.js")
    )
    files_to_copy.extend(_editor_theme_files(source_root, target, frontend))
    _copy_files_atomically(files_to_copy)
    return True


def _gnome_root_files(directory: Path) -> tuple[str, ...]:
    """Discover the optional GNOME preferences entry point in the updated checkout."""
    prefs = directory / "prefs.js"
    if prefs.is_symlink():
        raise OSError("O arquivo prefs.js da extensão não pode ser um link simbólico.")
    if prefs.is_file():
        return (*GNOME_ROOT_FILES, prefs.name)

    # Older clones did not ship preferences. An incomplete modern install is an error.
    try:
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        version = metadata.get("version") if isinstance(metadata, dict) else None
    except ValueError as error:
        raise OSError("Metadados da extensão GNOME inválidos.") from error
    if not isinstance(version, int) or version >= 17:
        raise FileNotFoundError(f"Arquivo da atualização não encontrado: {prefs}")
    return GNOME_ROOT_FILES


def install_gnome_extension(source_root: Path, target: Path) -> str:
    """Install the GNOME package as a new version beside the stable loader.

    The runtime goes to versions/<content hash>/ and becomes active through the
    `current-version` file, so the Shell can load it without a logout. Returns
    the installed version id.
    """
    source_root = Path(source_root)
    target = Path(target)
    root_names = _gnome_root_files(source_root / "gnome")
    version_sources = [
        (source_root / "gnome" / filename, filename) for filename in GNOME_VERSION_FILES
    ]
    version_sources.append((source_root / "shared" / "snapshot.js", "snapshot.js"))
    for source, _name in version_sources:
        if not source.is_file():
            raise FileNotFoundError(f"Arquivo da atualização não encontrado: {source}")
    if not target.is_dir():
        raise FileNotFoundError(f"Diretório de instalação do frontend não encontrado: {target}")

    theme_files = _editor_theme_files(source_root, target, "gnome")
    digest = hashlib.sha256()
    for source, name in version_sources:
        digest.update(name.encode() + b"\0" + source.read_bytes() + b"\0")
    version_id = digest.hexdigest()[:12]

    versions = target / "versions"
    versions.mkdir(exist_ok=True)
    version_directory = versions / version_id
    if not version_directory.is_dir():
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=versions))
        try:
            for source, name in version_sources:
                shutil.copy2(source, staging / name)
            os.rename(staging, version_directory)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    else:
        # Same content, already installed: refresh its age for pruning.
        os.utime(version_directory)

    root_files = [(source_root / "gnome" / name, target / name) for name in root_names]
    root_files.extend(
        (source_root / "cinnamon" / name, target / name) for name in CONFIGURATION_FILES
    )
    root_files.extend(theme_files)
    _copy_files_atomically(root_files)

    descriptor, temporary_path = tempfile.mkstemp(
        prefix=".current-version.", suffix=".tmp", dir=target
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as current:
        current.write(version_id + "\n")
    os.replace(temporary_path, target / "current-version")

    for name in GNOME_LEGACY_ROOT_FILES:
        legacy = target / name
        if legacy.is_file() and not legacy.is_symlink():
            legacy.unlink()
    _prune_gnome_versions(versions, version_id)
    return version_id


def _prune_gnome_versions(versions: Path, current_id: str) -> None:
    """Keep the current version and the one a running Shell may still use."""
    candidates = sorted(
        (entry for entry in versions.iterdir()
         if entry.is_dir() and not entry.is_symlink() and entry.name != current_id
         and not entry.name.startswith(".")),
        key=lambda entry: entry.stat().st_mtime,
        reverse=True,
    )
    for stale in candidates[GNOME_KEPT_VERSIONS - 1:]:
        shutil.rmtree(stale)


def gnome_loader_active(target: Path) -> bool:
    """Whether a running GNOME Shell has enabled the versioned loader."""
    try:
        pid = int((Path(target) / ".loader-pid").read_text(encoding="utf-8").strip())
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip() == "gnome-shell"
    except (OSError, ValueError):
        return False


def _copy_files_atomically(files: list[tuple[Path, Path]]) -> None:
    """Stage and replace a frontend package, restoring old files on failure."""
    for source, _destination in files:
        if not source.is_file():
            raise FileNotFoundError(f"Arquivo da atualização não encontrado: {source}")

    for _source, destination in files:
        if destination.exists() and not destination.is_file():
            raise IsADirectoryError(f"Destino de frontend inválido: {destination}")
        if not destination.parent.is_dir():
            raise FileNotFoundError(
                "Diretório de instalação do frontend não encontrado: "
                f"{destination.parent}"
            )

    staged_paths: dict[Path, Path] = {}
    backup_paths: dict[Path, Path] = {}
    replaced_destinations: list[Path] = []
    preserved_backups: set[Path] = set()
    try:
        for source, destination in files:
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
            )
            os.close(descriptor)
            staged_paths[destination] = Path(temporary_path)
            shutil.copy2(source, temporary_path)

        for _source, destination in files:
            if not destination.exists() and not destination.is_symlink():
                continue
            descriptor, backup_path = tempfile.mkstemp(
                prefix=f".{destination.name}.", suffix=".bak", dir=destination.parent
            )
            os.close(descriptor)
            backup = Path(backup_path)
            backup_paths[destination] = backup
            if destination.is_symlink():
                os.unlink(backup)
                os.symlink(os.readlink(destination), backup)
            else:
                shutil.copy2(destination, backup)

        for _source, destination in files:
            os.replace(staged_paths[destination], destination)
            replaced_destinations.append(destination)
    except Exception as error:
        rollback_errors = []
        for destination in reversed(replaced_destinations):
            try:
                backup = backup_paths.get(destination)
                if backup is None:
                    destination.unlink()
                else:
                    os.replace(backup, destination)
            except OSError as rollback_error:
                recovery_note = ""
                if backup is not None and (backup.exists() or backup.is_symlink()):
                    preserved_backups.add(backup)
                    recovery_note = f" (backup preservado em {backup})"
                rollback_errors.append(
                    f"{destination}: {rollback_error}{recovery_note}"
                )
        if rollback_errors:
            raise OSError(
                "A sincronização falhou e não foi possível restaurar todos os "
                f"arquivos anteriores: {'; '.join(rollback_errors)}"
            ) from error
        raise
    finally:
        for temporary_path in (*staged_paths.values(), *backup_paths.values()):
            if temporary_path in preserved_backups:
                continue
            try:
                temporary_path.unlink()
            except FileNotFoundError:
                pass


def resolve_pnpm_executable(
    executable_lookup: Callable[[str], str | None] = shutil.which,
    *,
    home: Path | None = None,
    environment: Mapping[str, str] | None = None,
) -> str | None:
    """Find pnpm on PATH or in its conventional per-user installation directory."""
    executable = executable_lookup("pnpm")
    if executable is not None:
        return executable

    user_home = Path.home() if home is None else Path(home)
    process_environment = os.environ if environment is None else environment
    installation_roots = []
    configured_home = process_environment.get("PNPM_HOME", "").strip()
    if configured_home:
        installation_roots.append(Path(configured_home).expanduser())
    installation_roots.append(user_home / ".local" / "share" / "pnpm")

    candidates = (
        candidate
        for installation_root in installation_roots
        for candidate in (
            installation_root / "pnpm",
            installation_root / "bin" / "pnpm",
        )
    )
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def resolve_node_directory(
    executable_lookup: Callable[[str], str | None] = shutil.which,
    *,
    command_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> str | None:
    """Find the directory of the Node.js that runs the service, or the one on PATH.

    Version managers such as nvm only extend PATH in interactive shells, so an
    editor opened from the desktop cannot rely on PATH. The service unit names
    the Node.js that will execute the build.
    """
    try:
        result = command_runner(
            ["systemctl", "--user", "show", "ai-limits-widget.service",
             "--property=ExecStart", "--value"],
            check=False, capture_output=True, text=True, timeout=10,
        )
        match = re.search(r"\bpath=(.+?) ;", result.stdout or "")
    except (OSError, subprocess.SubprocessError):
        match = None
    if match is not None:
        service_node = Path(match.group(1))
        if (
            service_node.name == "node"
            and service_node.is_file()
            and os.access(service_node, os.X_OK)
        ):
            return str(service_node.parent)

    executable = executable_lookup("node")
    return None if executable is None else str(Path(executable).parent)


class ProjectUpdater:
    """Resolve the configured checkout and inspect its Git upstream."""

    def __init__(
        self,
        accounts_path: Path,
        editor_path: Path,
        *,
        settings_path: Path | None = None,
        command_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        executable_lookup: Callable[[str], str | None] = shutil.which,
        service_restart: Callable[[], None] = restart_user_service,
        home: Path | None = None,
        environment: Mapping[str, str] | None = None,
    ):
        self.accounts_path = Path(accounts_path).expanduser()
        self.editor_path = Path(editor_path).expanduser()
        self.settings_path = (
            project_settings_path() if settings_path is None else Path(settings_path)
        )
        self.command_runner = command_runner
        self.executable_lookup = executable_lookup
        self.service_restart = service_restart
        self.home = Path.home() if home is None else Path(home)
        self.environment = os.environ if environment is None else environment
        self.project_path_error: str | None = None
        self._project_path: Path | None = None

        try:
            preferred_path = load_project_path(self.settings_path)
            if preferred_path is not None:
                self._project_path = validate_project_path(
                    preferred_path, command_runner=self.command_runner
                )
            else:
                self._project_path = default_project_path(self.accounts_path)
        except (OSError, ValueError) as error:
            self.project_path_error = str(error)

    @property
    def project_path(self) -> Path | None:
        return self._project_path

    @property
    def can_sync_frontend(self) -> bool:
        return (
            self._project_path is not None
            and detect_frontend_target(self.editor_path) is not None
        )

    @property
    def frontend(self) -> str | None:
        detected = detect_frontend_target(self.editor_path)
        return None if detected is None else detected[0]

    @property
    def can_reload_frontend(self) -> bool:
        detected = detect_frontend_target(self.editor_path)
        if detected is None:
            return False
        frontend, target = detected
        return frontend == "cinnamon" or gnome_loader_active(target)

    def reload_frontend(self) -> None:
        """Reload only this applet or extension, never the desktop session."""
        if not self.can_reload_frontend:
            raise ProjectUpdateError(
                "reload",
                "A recarga sem sair da sessão fica disponível depois de um login com "
                "o carregador versionado da extensão GNOME ou no applet Cinnamon.",
                False,
            )
        if self.frontend == "gnome":
            self._reload_gnome_extension()
            return
        executable = self._require_executable("gdbus")
        try:
            result = self.command_runner(
                [executable, "call", "--session", "--dest", "org.Cinnamon.LookingGlass",
                 "--object-path", "/org/Cinnamon/LookingGlass", "--method",
                 "org.Cinnamon.LookingGlass.ReloadExtension", "ai-limits-widget@vlduggen", "APPLET"],
                check=False, capture_output=True, text=True, timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ProjectUpdateError("reload", "Não foi possível solicitar a recarga do applet. Tente novamente.", False) from error
        if result.returncode != 0:
            raise ProjectUpdateError("reload", "O Cinnamon não aceitou a recarga do applet. Nenhuma sessão foi reiniciada.", False)

    def _reload_gnome_extension(self) -> None:
        """Disable and enable the extension; the loader imports the new version."""
        executable = self._require_executable("gnome-extensions")
        for action in ("disable", "enable"):
            try:
                result = self.command_runner(
                    [executable, action, GNOME_UUID],
                    check=False, capture_output=True, text=True, timeout=15,
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise ProjectUpdateError("reload", "Não foi possível solicitar a recarga da extensão. Tente novamente.", False) from error
            if result.returncode != 0:
                raise ProjectUpdateError("reload", "O GNOME Shell não aceitou a recarga da extensão. Nenhuma sessão foi reiniciada.", False)

    def set_project_path(self, path: str | Path) -> Path:
        project_path = validate_project_path(path, command_runner=self.command_runner)
        save_project_path(self.settings_path, project_path)
        self._project_path = project_path
        self.project_path_error = None
        return project_path

    def check_for_updates(self) -> UpdateCheck:
        if self._project_path is None:
            detail = self.project_path_error or "nenhum clone válido foi selecionado"
            raise RuntimeError(f"Não foi possível verificar atualizações: {detail}")

        self._project_path = validate_project_path(
            self._project_path, command_runner=self.command_runner
        )
        self._run_git(["fetch", "--prune"], timeout=60)
        upstream = self._run_git(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
            timeout=10,
            error_context="Não há upstream configurado para a branch atual",
        )
        head_commit = self._run_git(["rev-parse", "HEAD"], timeout=10)
        upstream_commit = self._run_git(["rev-parse", upstream], timeout=10)
        counts = self._run_git(
            ["rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
            timeout=10,
        ).split()
        if len(counts) != 2:
            raise RuntimeError("O Git retornou uma contagem inválida de commits.")

        ahead, behind = (int(count) for count in counts)
        dirty = bool(self._run_git(
            ["status", "--porcelain", "--untracked-files=all"], timeout=10
        ))
        commits = ()
        if behind > 0:
            commit_lines = self._run_git(
                ["log", "--max-count=5", "--format=%h %s", f"HEAD..{upstream}"],
                timeout=10,
            )
            commits = tuple(line for line in commit_lines.splitlines() if line)

        return UpdateCheck(
            project_path=self._project_path,
            head_commit=head_commit,
            upstream_commit=upstream_commit,
            ahead=ahead,
            behind=behind,
            dirty=dirty,
            commits=commits,
        )

    def sync_current_frontend(self) -> None:
        """Copy a clean checkout, including committed local frontend fixes."""
        if not self.can_sync_frontend:
            raise ProjectUpdateError(
                "preflight",
                "Selecione um clone e abra o configurador por uma instalação "
                "Cinnamon ou GNOME reconhecida.",
                False,
            )

        try:
            update_check = self.check_for_updates()
        except (OSError, RuntimeError, ValueError) as error:
            raise ProjectUpdateError("check", str(error), False) from error

        if update_check.dirty:
            raise ProjectUpdateError(
                "preflight",
                "O clone contém alterações locais; resolva-as antes de sincronizar.",
                False,
            )
        if update_check.ahead and update_check.behind:
            raise ProjectUpdateError(
                "preflight",
                "A branch local divergiu do upstream; resolva a divergência antes "
                "de sincronizar.",
                False,
            )
        if update_check.behind:
            raise ProjectUpdateError(
                "preflight",
                "Há commits upstream pendentes; aplique a atualização antes de "
                "sincronizar a interface.",
                False,
            )
        try:
            if not sync_installed_frontend(update_check.project_path, self.editor_path):
                raise RuntimeError("A instalação do frontend não é reconhecida.")
        except (OSError, RuntimeError) as error:
            raise ProjectUpdateError("frontend", str(error), False) from error

    def apply_updates(self, confirmed_update: UpdateCheck) -> UpdateApplyResult:
        """Fast-forward, build, sync the active frontend, and restart the service."""
        self._require_executable("git")
        pnpm_executable = self._require_executable("pnpm")
        node_directory = resolve_node_directory(
            self.executable_lookup, command_runner=self.command_runner
        )
        if node_directory is None:
            raise ProjectUpdateError(
                "preflight",
                "O Node.js não foi encontrado no serviço do monitor nem no PATH. "
                "Nada foi alterado.",
                False,
            )
        if not confirmed_update.can_apply:
            raise ProjectUpdateError(
                "preflight",
                "A verificação confirmada não permite aplicar a atualização.",
                False,
            )
        try:
            update_check = self.check_for_updates()
        except (OSError, RuntimeError, ValueError) as error:
            raise ProjectUpdateError("check", str(error), False) from error
        if (
            confirmed_update.project_path != update_check.project_path
            or confirmed_update.head_commit != update_check.head_commit
            or confirmed_update.upstream_commit != update_check.upstream_commit
        ):
            raise ProjectUpdateError(
                "preflight",
                "O clone ou o upstream mudou desde a verificação. Verifique novamente "
                "e confirme os commits atuais.",
                False,
            )
        if not update_check.can_apply:
            reason = self._blocked_update_reason(update_check)
            raise ProjectUpdateError("preflight", reason, False)

        previous_head = update_check.head_commit
        try:
            self._run_git(
                ["merge", "--ff-only", update_check.upstream_commit], timeout=60
            )
        except RuntimeError as error:
            checkout_updated = self._current_head() != previous_head
            raise ProjectUpdateError("merge", str(error), checkout_updated) from error

        self._run_pnpm(
            pnpm_executable,
            ["install", "--frozen-lockfile"],
            node_directory=node_directory,
            stage="install",
            timeout=600,
            checkout_updated=True,
        )
        self._run_pnpm(
            pnpm_executable,
            ["rebuild", "--pending"],
            node_directory=node_directory,
            stage="install",
            timeout=600,
            checkout_updated=True,
        )
        self._run_pnpm(
            pnpm_executable,
            ["build"],
            node_directory=node_directory,
            stage="build",
            timeout=180,
            checkout_updated=True,
        )

        try:
            frontend_synced = sync_installed_frontend(
                self._project_path, self.editor_path
            )
        except (OSError, ProjectUpdateError) as error:
            raise ProjectUpdateError("frontend", str(error), True) from error

        try:
            self.service_restart()
        except (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
            raise ProjectUpdateError(
                "restart", str(error), True, frontend_synced=frontend_synced
            ) from error

        return UpdateApplyResult(
            project_path=self._project_path,
            frontend_synced=frontend_synced,
            service_restarted=True,
        )

    def _require_executable(self, name: str) -> str:
        executable = (
            resolve_pnpm_executable(
                self.executable_lookup,
                home=self.home,
                environment=self.environment,
            )
            if name == "pnpm"
            else self.executable_lookup(name)
        )
        if executable is None:
            raise ProjectUpdateError(
                "preflight", f"O executável necessário não foi encontrado: {name}", False
            )
        return executable

    @staticmethod
    def _blocked_update_reason(update_check: UpdateCheck) -> str:
        if update_check.dirty:
            return "O clone contém alterações locais; resolva-as antes de aplicar a atualização."
        if update_check.ahead > 0 and update_check.behind > 0:
            return "A branch local divergiu do upstream; fast-forward não é possível."
        if update_check.behind == 0:
            return "Não há atualizações upstream para aplicar."
        return "O clone não está em um estado seguro para fast-forward."

    def _current_head(self) -> str:
        try:
            return self._run_git(["rev-parse", "HEAD"], timeout=10)
        except RuntimeError:
            return ""

    def _run_pnpm(
        self,
        executable: str,
        arguments: list[str],
        *,
        node_directory: str,
        stage: str,
        timeout: int,
        checkout_updated: bool,
    ) -> None:
        if self._project_path is None:
            raise ProjectUpdateError(stage, "Nenhum clone válido foi selecionado.", checkout_updated)
        # pnpm and the package scripts look up `node` on PATH.
        search_path = os.pathsep.join(
            filter(None, (node_directory, self.environment.get("PATH", os.defpath)))
        )
        try:
            result = self.command_runner(
                [executable, *arguments],
                cwd=self._project_path,
                env={**self.environment, "PATH": search_path},
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ProjectUpdateError(stage, str(error), checkout_updated) from error
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            if not detail:
                detail = f"pnpm retornou código {result.returncode}"
            raise ProjectUpdateError(stage, detail, checkout_updated)

    def _run_git(
        self,
        arguments: list[str],
        *,
        timeout: int,
        error_context: str | None = None,
    ) -> str:
        if self._project_path is None:
            raise RuntimeError("Nenhum clone válido foi selecionado.")
        try:
            result = self.command_runner(
                ["git", *arguments],
                cwd=self._project_path,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"Falha ao executar Git: {error}") from error

        if result.returncode != 0:
            detail = (result.stderr or "").strip()
            message = detail or f"Git retornou código {result.returncode}"
            if error_context:
                message = f"{error_context}: {message}"
            raise RuntimeError(message)
        return (result.stdout or "").strip()


if __name__ == "__main__":
    # Manual installation (scripts/gnome-extension.sh): install the GNOME
    # extension from a clone into a target extension directory.
    import sys

    if len(sys.argv) != 3:
        sys.exit("Uso: project_updates.py <clone> <diretório da extensão>")
    target_directory = Path(sys.argv[2])
    target_directory.mkdir(parents=True, exist_ok=True)
    print(install_gnome_extension(Path(sys.argv[1]), target_directory))
