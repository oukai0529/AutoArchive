"""Thread-safe local key vault and fast file hashing for AutoArchive v2.0."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

from config_manager import get_app_dir

DB_FILENAME = "local_keys_db.json"
HASH_CHUNK_SIZE = 1024 * 1024  # 1 MB chunks for fast large-file hashing

_vault_lock = threading.Lock()


def get_db_path(db_path: Optional[str | os.PathLike[str]] = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    return get_app_dir() / DB_FILENAME


def calculate_hashes(filepath: str | os.PathLike[str]) -> dict[str, str]:
    """Compute MD5 and SHA-256 checksums in a single pass using 1 MB chunks."""
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            md5.update(chunk)
            sha256.update(chunk)
    return {"md5": md5.hexdigest(), "sha256": sha256.hexdigest()}


def calculate_file_hash(filepath: str | os.PathLike[str]) -> str:
    """Backward-compatible helper returning only the MD5 hex digest."""
    return calculate_hashes(filepath)["md5"]


def is_valid_record(record: Any) -> bool:
    """Return True if record is a dict containing the required 'md5' and 'password' keys."""
    return (
        isinstance(record, dict)
        and bool(record.get("md5"))
        and "password" in record
        and bool(record.get("password"))
    )


def _record_identity(record: dict[str, Any]) -> tuple[str, str]:
    return (
        str(record.get("md5") or "").lower(),
        str(record.get("archive_name") or ""),
    )


def merge_records(
    local_records: Iterable[Any],
    cloud_records: Iterable[Any],
) -> list[dict[str, Any]]:
    """Return deduplicated union of valid records, sorted by created_at ascending."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (cloud_records, local_records):
        for rec in source:
            if not is_valid_record(rec):
                continue
            key = _record_identity(rec)
            existing = merged.get(key)
            if existing is None:
                merged[key] = dict(rec)
            else:
                # Preserve richer fields (e.g. sha256, size_bytes, volumes)
                combined = dict(existing)
                for k, v in rec.items():
                    if k not in combined or combined[k] in (None, "", []):
                        combined[k] = v
                merged[key] = combined

    result = list(merged.values())
    result.sort(key=lambda r: str(r.get("created_at") or ""))
    return result


def _atomic_write_list(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_vault_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=4, ensure_ascii=False)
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


def load_local_keys(db_path: Optional[str | os.PathLike[str]] = None) -> list[dict[str, Any]]:
    """Load valid records from the local JSON vault."""
    path = get_db_path(db_path)
    with _vault_lock:
        if not path.exists():
            return []
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return []
            return [r for r in data if isinstance(r, dict)]
        except (OSError, json.JSONDecodeError):
            return []


def save_local_keys(
    records: list[dict[str, Any]],
    db_path: Optional[str | os.PathLike[str]] = None,
) -> Path:
    """Atomically write key records to the local JSON vault."""
    path = get_db_path(db_path)
    with _vault_lock:
        _atomic_write_list(path, records)
    return path


def append_local_record(
    record: dict[str, Any],
    db_path: Optional[str | os.PathLike[str]] = None,
) -> list[dict[str, Any]]:
    """Thread-safely append/deduplicate a record into the local JSON vault."""
    path = get_db_path(db_path)
    with _vault_lock:
        current: list[dict[str, Any]] = []
        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    current = [r for r in loaded if isinstance(r, dict)]
            except (OSError, json.JSONDecodeError):
                current = []
        merged = merge_records([record], current)
        _atomic_write_list(path, merged)
        return merged


def find_record_by_hash(
    file_md5: str,
    file_sha256: Optional[str] = None,
    records: Optional[Iterable[Any]] = None,
    db_path: Optional[str | os.PathLike[str]] = None,
) -> Optional[dict[str, Any]]:
    """Find a matching record by MD5 or SHA-256, safely skipping malformed entries."""
    source = records if records is not None else load_local_keys(db_path)
    md5_lower = (file_md5 or "").strip().lower()
    sha_lower = (file_sha256 or "").strip().lower()

    for rec in source:
        if not is_valid_record(rec):
            continue
        rec_sha = str(rec.get("sha256") or "").strip().lower()
        rec_md5 = str(rec.get("md5") or "").strip().lower()
        if sha_lower and rec_sha and rec_sha == sha_lower:
            return rec
        if md5_lower and rec_md5 and rec_md5 == md5_lower:
            return rec
    return None
