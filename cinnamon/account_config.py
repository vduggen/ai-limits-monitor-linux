"""GTK-independent account configuration operations for desktop frontends."""

from collections.abc import Callable
from collections import defaultdict
from datetime import datetime
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from typing import Any


_PROVIDER_PROFILE_KEYS = {
    "claude": (".claude", "configDir"),
    "codex": (".codex", "homeDir"),
}
_DISPLAY_MODES = {"remaining", "used"}
_COLLECTION_MODES = {"hybrid", "local-only", "remote-only"}


def provider_cli_available(
    provider: str,
    executable_lookup: Callable[[str], str | None] = shutil.which,
) -> bool:
    """Return whether the provider's standard CLI is available on PATH."""
    if not isinstance(provider, str) or provider not in _PROVIDER_PROFILE_KEYS:
        raise ValueError(f"Provedor inválido: {provider}")
    return executable_lookup(provider) is not None


def discover_default_profiles(
    home: Path,
    executable_lookup: Callable[[str], str | None] = shutil.which,
) -> list[dict[str, str]]:
    """Find standard local profile directories without reading credentials."""
    candidates = []
    for provider, (directory_name, _config_key) in _PROVIDER_PROFILE_KEYS.items():
        profile = home / directory_name
        if provider_cli_available(provider, executable_lookup) and profile.is_dir():
            candidates.append({"provider": provider, "profile_path": str(profile)})
    return candidates


def _normalized_path(value: str, *, require_directory: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("O caminho do perfil é obrigatório.")
    try:
        path = Path(value).expanduser().resolve(strict=require_directory)
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError(f"Não foi possível resolver o perfil: {value}") from error
    if require_directory and not path.is_dir():
        raise ValueError(f"A pasta do perfil não existe: {value}")
    return str(path)


def _account_profile_path(account: dict[str, Any]) -> str:
    provider = account.get("provider")
    if not isinstance(provider, str) or provider not in _PROVIDER_PROFILE_KEYS:
        raise ValueError(f"Provedor inválido na conta: {provider}")
    _directory_name, key = _PROVIDER_PROFILE_KEYS[provider]
    value = account.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"A conta '{account.get('id', '')}' precisa de {key}.")
    return value


def _validate_config(config: dict[str, Any]) -> None:
    if not isinstance(config, dict) or not isinstance(config.get("accounts"), list):
        raise ValueError("A configuração precisa conter uma lista de contas.")
    if not config["accounts"]:
        raise ValueError("A configuração precisa conter pelo menos uma conta.")

    identifiers = set()
    profiles = set()
    for account in config["accounts"]:
        if not isinstance(account, dict):
            raise ValueError("Conta inválida na configuração.")

        account_id = account.get("id")
        label = account.get("label")
        provider = account.get("provider")
        if not isinstance(account_id, str) or not account_id.strip():
            raise ValueError("Cada conta precisa de um ID.")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"A conta '{account_id}' precisa de um rótulo.")
        if not isinstance(provider, str) or provider not in _PROVIDER_PROFILE_KEYS:
            raise ValueError(f"Provedor inválido na conta '{account_id}'.")
        display_mode = account.get("displayMode")
        if "displayMode" in account and (
            not isinstance(display_mode, str) or display_mode not in _DISPLAY_MODES
        ):
            raise ValueError(f"Modo de exibição inválido na conta '{account_id}'.")
        if "enabled" in account and not isinstance(account["enabled"], bool):
            raise ValueError(f"Estado inválido na conta '{account_id}'.")
        collection_mode = account.get("collectionMode")
        if "collectionMode" in account and collection_mode not in _COLLECTION_MODES:
            raise ValueError(f"Modo de coleta inválido na conta '{account_id}'.")
        remote_interval = account.get("remotePollIntervalSeconds")
        if "remotePollIntervalSeconds" in account and (
            type(remote_interval) is not int or remote_interval <= 0
        ):
            raise ValueError(f"Intervalo remoto inválido na conta '{account_id}'.")
        external_usage_path = account.get("externalUsagePath")
        if "externalUsagePath" in account and (
            provider != "claude"
            or not isinstance(external_usage_path, str)
            or not external_usage_path.strip()
            or not Path(external_usage_path).is_absolute()
        ):
            raise ValueError(f"Informe um caminho absoluto para a exportação Claude na conta '{account_id}'.")
        if account_id in identifiers:
            raise ValueError(f"ID de conta duplicado: {account_id}")
        identifiers.add(account_id)

        path = _account_profile_path(account)
        profile_key = (provider, _normalized_path(path))
        if profile_key in profiles:
            raise ValueError(f"O perfil já está configurado: {path}")
        profiles.add(profile_key)


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate an existing account configuration."""
    return parse_config(path, path.read_bytes())


def parse_config(path: Path, content: bytes) -> dict[str, Any]:
    """Validate the same bytes the editor retains for external change detection."""
    try:
        config = json.loads(content.decode("utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"JSON inválido na configuração: {path}") from error

    _validate_config(config)
    return config


def add_account(
    config: dict[str, Any],
    provider: str,
    profile_path: str,
    label: str,
    display_mode: str,
) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    if not isinstance(provider, str) or provider not in _PROVIDER_PROFILE_KEYS:
        raise ValueError(f"Provedor inválido: {provider}")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("O rótulo da conta é obrigatório.")
    if not isinstance(display_mode, str) or display_mode not in _DISPLAY_MODES:
        raise ValueError("O modo deve ser 'remaining' ou 'used'.")

    normalized_profile = _normalized_path(profile_path, require_directory=True)
    _directory_name, path_key = _PROVIDER_PROFILE_KEYS[provider]
    for account in updated["accounts"]:
        if account["provider"] == provider and _normalized_path(_account_profile_path(account)) == normalized_profile:
            raise ValueError(f"O perfil já está configurado: {normalized_profile}")

    account_id = f"{provider}-{uuid.uuid4().hex}"
    existing_ids = {account["id"] for account in updated["accounts"]}
    while account_id in existing_ids:
        account_id = f"{provider}-{uuid.uuid4().hex}"

    updated["accounts"].append({
        "id": account_id,
        "label": label.strip(),
        "provider": provider,
        "displayMode": display_mode,
        path_key: normalized_profile,
    })
    _validate_config(updated)
    return updated


def update_account(
    config: dict[str, Any],
    account_id: str,
    *,
    label: str,
    display_mode: str,
) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    if not isinstance(label, str) or not label.strip():
        raise ValueError("O rótulo da conta é obrigatório.")
    if not isinstance(display_mode, str) or display_mode not in _DISPLAY_MODES:
        raise ValueError("O modo deve ser 'remaining' ou 'used'.")

    account = next((item for item in updated["accounts"] if item["id"] == account_id), None)
    if account is None:
        raise ValueError(f"Conta não encontrada: {account_id}")
    account["label"] = label.strip()
    account["displayMode"] = display_mode
    _validate_config(updated)
    return updated


def update_collection_settings(
    config: dict[str, Any],
    account_id: str,
    *,
    collection_mode: str,
    remote_poll_interval_seconds: int | None,
    external_usage_path: str | None = None,
) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    if collection_mode not in _COLLECTION_MODES:
        raise ValueError("Modo de coleta inválido.")
    if remote_poll_interval_seconds is not None and (
        type(remote_poll_interval_seconds) is not int or remote_poll_interval_seconds <= 0
    ):
        raise ValueError("Intervalo remoto precisa ser um inteiro positivo.")

    account = next((item for item in updated["accounts"] if item["id"] == account_id), None)
    if account is None:
        raise ValueError("Conta não encontrada.")
    account["collectionMode"] = collection_mode
    if remote_poll_interval_seconds is None:
        account.pop("remotePollIntervalSeconds", None)
    else:
        account["remotePollIntervalSeconds"] = remote_poll_interval_seconds
    if external_usage_path:
        if account["provider"] != "claude" or not Path(external_usage_path).is_absolute():
            raise ValueError("Selecione um caminho absoluto de exportação Claude.")
        account["externalUsagePath"] = external_usage_path
    else:
        account.pop("externalUsagePath", None)
    _validate_config(updated)
    return updated


def update_account_enabled(
    config: dict[str, Any],
    account_id: str,
    *,
    enabled: bool,
) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    if not isinstance(enabled, bool):
        raise ValueError("O estado da conta precisa ser verdadeiro ou falso.")

    account = next((item for item in updated["accounts"] if item["id"] == account_id), None)
    if account is None:
        raise ValueError(f"Conta não encontrada: {account_id}")
    if not enabled and account.get("enabled") is not False and not any(
        item["id"] != account_id and item.get("enabled") is not False
        for item in updated["accounts"]
    ):
        raise ValueError("Mantenha pelo menos uma conta monitorada.")

    account["enabled"] = enabled
    _validate_config(updated)
    return updated


def update_account_profile(
    config: dict[str, Any],
    account_id: str,
    profile_path: str,
) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    account = next((item for item in updated["accounts"] if item["id"] == account_id), None)
    if account is None:
        raise ValueError(f"Conta não encontrada: {account_id}")

    provider = account["provider"]
    normalized_profile = _normalized_path(profile_path, require_directory=True)
    if any(
        item["id"] != account_id
        and item["provider"] == provider
        and _normalized_path(_account_profile_path(item)) == normalized_profile
        for item in updated["accounts"]
    ):
        raise ValueError(f"O perfil já está configurado: {normalized_profile}")

    _directory_name, path_key = _PROVIDER_PROFILE_KEYS[provider]
    previous_profile = _normalized_path(_account_profile_path(account))
    account[path_key] = normalized_profile
    if provider == "claude" and previous_profile != normalized_profile:
        # Local usage exports belong to the original Claude profile.
        # Do not silently attribute their cached usage to a replacement profile.
        account.pop("statusLinePath", None)
        account.pop("externalUsagePath", None)
    _validate_config(updated)
    return updated


def duplicate_identity_labels(
    accounts: list[dict[str, Any]],
    cache_path: Path,
) -> tuple[dict[str, list[str]], str | None]:
    """Return duplicate account labels from the latest sanitized usage snapshot."""
    duplicates, created_at, _ = account_snapshot(accounts, cache_path)
    return duplicates, created_at


def account_snapshot(
    accounts: list[dict[str, Any]], cache_path: Path,
    *, changed_profiles: dict[str, datetime] | None = None,
) -> tuple[dict[str, list[str]], str | None, dict[str, float]]:
    """Read identity warnings and peak usage from the same snapshot."""
    try:
        snapshot = json.loads(Path(cache_path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}, None, {}

    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("accounts"), list):
        return {}, None, {}

    created_at = snapshot.get("createdAt")
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00")) if isinstance(created_at, str) else None
    except ValueError:
        created = None
    configured = {
        account.get("id"): account
        for account in accounts
        if isinstance(account, dict) and isinstance(account.get("id"), str)
    }
    peaks = {}
    identities: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for usage in snapshot["accounts"]:
        if not isinstance(usage, dict):
            continue
        account_id = usage.get("id")
        email = usage.get("email")
        provider = usage.get("provider")
        if not isinstance(account_id, str):
            continue
        account = configured.get(account_id)
        if account is None or provider != account.get("provider"):
            continue
        # Never use a previous folder's identity or quotas for a reused account ID.
        changed = changed_profiles.get(account_id) if changed_profiles else None
        if changed and (not created or not created.tzinfo or created <= changed):
            continue
        windows = usage.get("windows")
        if isinstance(windows, list) and usage.get("status") == "ok":
            for window in windows:
                percent = window.get("usedPercent") if isinstance(window, dict) else None
                if type(percent) in (int, float) and 0 <= percent <= 100:
                    peaks[account_id] = max(peaks.get(account_id, 0), percent)
        collection = usage.get("collection")
        if isinstance(collection, dict) and collection.get("identityConfidence") != "confirmed":
            continue
        if not isinstance(email, str) or not email.strip():
            continue
        identities[(provider, email.strip().casefold())][account_id] = account["label"]

    duplicates: dict[str, list[str]] = {}
    for identity_accounts in identities.values():
        if len(identity_accounts) < 2:
            continue
        for account_id in identity_accounts:
            duplicates[account_id] = [
                label
                for other_id, label in identity_accounts.items()
                if other_id != account_id
            ]

    return duplicates, created_at if isinstance(created_at, str) else None, peaks


def remove_account(config: dict[str, Any], account_id: str) -> dict[str, Any]:
    updated = copy.deepcopy(config)
    _validate_config(updated)
    if len(updated["accounts"]) == 1:
        raise ValueError("Não é possível remover a última conta configurada.")
    remaining = [account for account in updated["accounts"] if account["id"] != account_id]
    if len(remaining) == len(updated["accounts"]):
        raise ValueError(f"Conta não encontrada: {account_id}")
    if not any(account.get("enabled") is not False for account in remaining):
        raise ValueError("Não é possível remover a última conta habilitada.")
    updated["accounts"] = remaining
    _validate_config(updated)
    return updated


class ConfigChangedError(Exception):
    """The file no longer matches the editor's last load or explicit confirmation."""

    def __init__(self, current: bytes | None):
        super().__init__("O arquivo de contas mudou no disco.")
        self.current = current


def config_content(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


_UNCHECKED = object()


def save_config(path: Path, config: dict[str, Any], *, expected_content=_UNCHECKED) -> bytes:
    """Atomically save a valid configuration with owner-only permissions."""
    _validate_config(config)
    if not any(account.get("enabled", True) for account in config["accounts"]):
        raise ValueError("Mantenha pelo menos uma conta monitorada.")
    content = (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".accounts.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), 0o600)
        if expected_content is not _UNCHECKED:
            current = config_content(path)
            if current != expected_content:
                raise ConfigChangedError(current)
        os.replace(temporary, path)
        return content
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def restart_user_service(runner: Callable[..., Any] = subprocess.run) -> None:
    """Request a refresh by restarting the user's monitor service."""
    result = runner(
        ["systemctl", "--user", "restart", "ai-limits-widget.service"],
        check=False,
        timeout=10,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        if not detail:
            detail = f"systemctl retornou código {result.returncode}"
        raise RuntimeError(f"Não foi possível reiniciar o monitor: {detail}")
