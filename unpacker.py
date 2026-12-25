"""Core decryption unpacker for AutoArchive v2.0 with cloud + local vault fallback."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import cloud_sync
import config_manager
import vault

LogFn = Callable[[str], None]


@dataclass
class UnpackResult:
    success: bool
    output_dir: str = ""
    original_name: str = ""
    archive_path: str = ""
    source_vault: str = ""  # "cloud" | "local" | ""
    error: str = ""


def _subprocess_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {"capture_output": True, "text": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def is_supported_archive(path: str | os.PathLike[str]) -> bool:
    name = str(path).lower()
    return name.endswith(".7z") or name.endswith(".7z.001")


def find_password(
    file_md5: str,
    file_sha256: Optional[str] = None,
    config: Optional[dict[str, Any]] = None,
    db_path: Optional[str | os.PathLike[str]] = None,
    log: LogFn = print,
) -> tuple[Optional[dict[str, Any]], str]:
    """Lookup decryption key from local vault and/or GitHub Gist with automatic fallback.

    Returns (record_or_None, source_label).
    """
    cfg = config if config is not None else config_manager.load_config()

    if config_manager.is_cloud_configured(cfg):
        try:
            log("☁️ 正在从 GitHub Gist 查询密钥...")
            cloud_data = cloud_sync.load_cloud_keys(
                token=str(cfg.get("github_token") or ""),
                gist_id=str(cfg.get("gist_id") or ""),
                filename=str(cfg.get("gist_filename") or "keys_db.json"),
            )
            record = vault.find_record_by_hash(file_md5, file_sha256, records=cloud_data)
            if record:
                return record, "cloud"
            log("ℹ️ 云端未找到匹配记录，正在回退查询本地保险库...")
        except cloud_sync.CloudSyncError as exc:
            log(f"⚠️ 云端查询失败，自动回退查询本地保险库: {exc}")

    local_records = vault.load_local_keys(db_path=db_path)
    record = vault.find_record_by_hash(file_md5, file_sha256, records=local_records)
    if record:
        return record, "local"

    return None, ""


def unpack_archive(
    archive_path: str | os.PathLike[str],
    config: Optional[dict[str, Any]] = None,
    restore_dir: Optional[str | os.PathLike[str]] = None,
    db_path: Optional[str | os.PathLike[str]] = None,
    log: LogFn = print,
) -> UnpackResult:
    """Verify hash, locate password (cloud with local fallback), and extract .7z / .7z.001."""
    cfg = config if config is not None else config_manager.load_config()
    arc = Path(archive_path)

    if not arc.exists():
        msg = f"找不到压缩包文件: {arc}"
        log(f"❌ {msg}")
        return UnpackResult(success=False, archive_path=str(arc), error=msg)

    if not is_supported_archive(arc):
        msg = "不支持的压缩包格式，请提供 .7z 或分卷首包 .7z.001。"
        log(f"⚠️ {msg}")
        return UnpackResult(success=False, archive_path=str(arc), error=msg)

    seven_zip = config_manager.detect_7z_path(str(cfg.get("seven_zip_path") or ""))
    if not seven_zip:
        msg = "未找到 7-Zip 可执行文件，请在设置中指定 7z.exe 路径。"
        log(f"❌ {msg}")
        return UnpackResult(success=False, archive_path=str(arc), error=msg)

    log(f"⏳ 正在计算文件指纹: {arc.name} ...")
    hashes = vault.calculate_hashes(arc)
    log(f"🏷️ MD5: {hashes['md5']}")

    record, source = find_password(
        hashes["md5"], hashes["sha256"], config=cfg, db_path=db_path, log=log
    )
    if not record:
        msg = "云端与本地保险库均未找到该文件的密钥记录（可能是未归档文件或文件已损坏）。"
        log(f"⚠️ {msg}")
        return UnpackResult(success=False, archive_path=str(arc), error=msg)

    password = str(record["password"])
    original_name = str(record.get("original_name") or arc.stem)
    source_label = "GitHub Gist 云端" if source == "cloud" else "本地保险库"
    log(f"✅ 已在 [{source_label}] 找到密钥！原始名称: {original_name}")

    eff_restore_dir = (
        Path(restore_dir)
        if restore_dir is not None
        else config_manager.resolve_app_path(str(cfg.get("restore_dir") or "restored_files"))
    )
    eff_restore_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        seven_zip,
        "x",
        str(arc),
        f"-p{password}",
        f"-o{eff_restore_dir}",
        "-y",
    ]

    log(f"📦 正在解压至: {eff_restore_dir} ...")
    try:
        result = subprocess.run(cmd, **_subprocess_kwargs())
    except FileNotFoundError as exc:
        msg = f"无法执行 7-Zip ({seven_zip}): {exc}"
        log(f"❌ {msg}")
        return UnpackResult(
            success=False,
            archive_path=str(arc),
            original_name=original_name,
            source_vault=source,
            error=msg,
        )

    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        log(f"❌ 解压失败: {err}")
        return UnpackResult(
            success=False,
            archive_path=str(arc),
            original_name=original_name,
            source_vault=source,
            error=err,
        )

    log(f"✨ 成功还原！输出目录: {eff_restore_dir}")
    return UnpackResult(
        success=True,
        output_dir=str(eff_restore_dir),
        original_name=original_name,
        archive_path=str(arc),
        source_vault=source,
    )


if __name__ == "__main__":
    target = input("👉 请将要解压的 .7z / .7z.001 文件拖入这里: ").strip().strip('"')
    unpack_archive(target)
