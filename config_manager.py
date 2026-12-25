"""Configuration manager for AutoArchive v2.0 (pure Python, no GUI dependency)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

CONFIG_FILENAME = "config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "seven_zip_path": "",
    "github_token": "",
    "gist_id": "",
    "gist_filename": "keys_db.json",
    "output_dir": "output_archives",
    "restore_dir": "restored_files",
    "compression_level": 0,
    "split_size": "",
    "theme": "Dark",
}


def get_app_dir() -> Path:
    """Return the application directory (handles both script and PyInstaller exe)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_config_path(config_path: Optional[str | os.PathLike[str]] = None) -> Path:
    if config_path is not None:
        return Path(config_path)
    return get_app_dir() / CONFIG_FILENAME


def resolve_app_path(path_value: str, fallback_relative: str = "") -> Path:
    """Resolve a relative path against get_app_dir(), or return absolute path as-is."""
    raw = (path_value or fallback_relative).strip()
    p = Path(raw)
    if p.is_absolute():
        return p
    return get_app_dir() / p


def detect_7z_path(configured_path: str = "") -> str:
    """Locate a working 7-Zip executable across common Windows/Linux paths."""
    candidates: list[str] = []
    if configured_path and configured_path.strip():
        candidates.append(configured_path.strip())

    which_7z = shutil.which("7z")
    if which_7z:
        candidates.append(which_7z)

    if os.name == "nt":
        candidates.extend(
            [
                r"C:\Program Files\7-Zip\7z.exe",
                r"C:\Program Files (x86)\7-Zip\7z.exe",
                r"D:\Program Files\7-Zip\7z.exe",
                r"D:\7-Zip\7z.exe",
            ]
        )
    else:
        candidates.extend(["/usr/bin/7z", "/usr/local/bin/7z"])

    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
        # Allow bare command name if shutil.which resolves it
        if shutil.which(candidate):
            return shutil.which(candidate) or candidate

    return ""


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass
        raise


def load_config(config_path: Optional[str | os.PathLike[str]] = None) -> dict[str, Any]:
    """Load config.json merged with defaults without blocking on missing credentials."""
    path = get_config_path(config_path)
    config = dict(DEFAULT_CONFIG)

    if path.exists():
        try:
            with path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                config.update(loaded)
        except (OSError, json.JSONDecodeError):
            pass

    return config


def save_config(
    config: dict[str, Any],
    config_path: Optional[str | os.PathLike[str]] = None,
) -> Path:
    """Atomically save config dictionary merged onto DEFAULT_CONFIG."""
    path = get_config_path(config_path)
    merged = dict(DEFAULT_CONFIG)
    merged.update(config)
    _atomic_write_json(path, merged)
    return path


def is_cloud_configured(config: dict[str, Any]) -> bool:
    """Return True if both GitHub token and Gist ID are present and non-empty."""
    return bool((config.get("github_token") or "").strip()) and bool(
        (config.get("gist_id") or "").strip()
    )


def get_7z_path(config_path: Optional[str | os.PathLike[str]] = None) -> str:
    cfg = load_config(config_path)
    detected = detect_7z_path(str(cfg.get("seven_zip_path") or ""))
    return detected or str(cfg.get("seven_zip_path") or "")


def get_token(config_path: Optional[str | os.PathLike[str]] = None) -> str:
    return str(load_config(config_path).get("github_token") or "").strip()


def get_gist_id(config_path: Optional[str | os.PathLike[str]] = None) -> str:
    return str(load_config(config_path).get("gist_id") or "").strip()
