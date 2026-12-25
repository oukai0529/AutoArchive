"""Core encryption packer for AutoArchive v2.0 (7-Zip AES-256 + optional split volumes)."""

from __future__ import annotations

import os
import secrets
import string
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import cloud_sync
import config_manager
import vault

LogFn = Callable[[str], None]


@dataclass
class ArchiveResult:
    success: bool
    archive_path: str = ""
    archive_name: str = ""
    original_name: str = ""
    md5: str = ""
    sha256: str = ""
    password: str = ""
    size_bytes: int = 0
    is_split: bool = False
    volumes: list[str] = field(default_factory=list)
    cloud_synced: bool = False
    error: str = ""


def generate_password(length: int = 20) -> str:
    """Generate a strong random password without shell-hostile quotes."""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _subprocess_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {"capture_output": True, "text": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kwargs


def _find_split_volumes(base_archive_path: Path) -> list[Path]:
    prefix = base_archive_path.name + "."
    parent = base_archive_path.parent
    matches = sorted(
        p for p in parent.iterdir() if p.is_file() and p.name.startswith(prefix) and p.name[len(prefix):].isdigit()
    )
    return matches


def archive_folder(
    source_path: str | os.PathLike[str],
    config: Optional[dict[str, Any]] = None,
    compression_level: Optional[int] = None,
    split_size: Optional[str] = None,
    output_dir: Optional[str | os.PathLike[str]] = None,
    db_path: Optional[str | os.PathLike[str]] = None,
    log: LogFn = print,
) -> ArchiveResult:
    """Encrypt and pack a folder or single file into a header-encrypted .7z archive."""
    cfg = config if config is not None else config_manager.load_config()
    src = Path(source_path)

    if not src.exists():
        msg = f"找不到目标路径: {src}"
        log(f"❌ 错误：{msg}")
        return ArchiveResult(success=False, error=msg)

    seven_zip = config_manager.detect_7z_path(str(cfg.get("seven_zip_path") or ""))
    if not seven_zip:
        msg = "未找到 7-Zip 可执行文件，请在设置中指定 7z.exe 路径。"
        log(f"❌ 错误：{msg}")
        return ArchiveResult(success=False, error=msg)

    eff_output_dir = (
        Path(output_dir)
        if output_dir is not None
        else config_manager.resolve_app_path(str(cfg.get("output_dir") or "output_archives"))
    )
    eff_output_dir.mkdir(parents=True, exist_ok=True)

    eff_level = int(
        compression_level if compression_level is not None else cfg.get("compression_level", 0)
    )
    eff_split = (
        str(split_size if split_size is not None else cfg.get("split_size") or "").strip().lower()
    )

    original_name = src.name
    timestamp = int(time.time())
    random_suffix = secrets.token_hex(3)
    base_archive_name = f"archive_{timestamp}_{random_suffix}.7z"
    base_archive_path = eff_output_dir / base_archive_name

    password = generate_password()
    log(f"📦 开始打包: {original_name}")
    log(f"⚙️ 压缩等级: -mx={eff_level} | 分卷: {eff_split or '不分卷'} | 头部加密: ON")

    cmd = [
        seven_zip,
        "a",
        str(base_archive_path),
        str(src),
        f"-p{password}",
        "-mhe=on",
        f"-mx={eff_level}",
    ]
    if eff_split:
        cmd.append(f"-v{eff_split}")

    try:
        result = subprocess.run(cmd, **_subprocess_kwargs())
    except FileNotFoundError as exc:
        msg = f"无法执行 7-Zip ({seven_zip}): {exc}"
        log(f"❌ 错误：{msg}")
        return ArchiveResult(success=False, original_name=original_name, error=msg)
    except Exception as exc:
        msg = f"调用 7-Zip 时发生异常: {exc}"
        log(f"❌ 错误：{msg}")
        return ArchiveResult(success=False, original_name=original_name, error=msg)

    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        log(f"❌ 7-Zip 打包失败: {err}")
        return ArchiveResult(success=False, original_name=original_name, error=err)

    is_split = False
    volumes: list[Path] = []
    if base_archive_path.exists():
        primary_path = base_archive_path
        volumes = [base_archive_path]
    else:
        volumes = _find_split_volumes(base_archive_path)
        if not volumes:
            msg = "7-Zip 执行完成，但未找到输出的压缩包文件。"
            log(f"❌ {msg}")
            return ArchiveResult(success=False, original_name=original_name, error=msg)
        primary_path = volumes[0]
        is_split = True

    total_size = sum(v.stat().st_size for v in volumes)
    archive_name = primary_path.name
    log(f"✅ 打包成功: {archive_name} ({total_size / (1024 * 1024):.2f} MB, {len(volumes)} 个文件)")

    log("🔍 正在计算文件指纹 (MD5 / SHA-256)...")
    hashes = vault.calculate_hashes(primary_path)
    log(f"🏷️ MD5: {hashes['md5']}")

    record: dict[str, Any] = {
        "original_name": original_name,
        "archive_name": archive_name,
        "md5": hashes["md5"],
        "sha256": hashes["sha256"],
        "password": password,
        "size_bytes": total_size,
        "is_split": is_split,
        "volumes": [v.name for v in volumes],
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    # Always persist locally FIRST so a cloud error can never lose the key
    vault.append_local_record(record, db_path=db_path)
    log(f"💾 [本地保险库] 密钥已安全保存至 {vault.get_db_path(db_path).name}")

    cloud_synced = False
    if config_manager.is_cloud_configured(cfg):
        try:
            cloud_sync.update_cloud_keys(
                record,
                token=str(cfg.get("github_token") or ""),
                gist_id=str(cfg.get("gist_id") or ""),
                filename=str(cfg.get("gist_filename") or "keys_db.json"),
                log=log,
            )
            cloud_synced = True
        except cloud_sync.CloudSyncError as exc:
            log(f"⚠️ 云端同步失败（密钥已安全保存在本地，可稍后在保险库手动同步）: {exc}")
    else:
        log("ℹ️ 未配置 GitHub Gist，已仅保存到本地保险库。")

    return ArchiveResult(
        success=True,
        archive_path=str(primary_path),
        archive_name=archive_name,
        original_name=original_name,
        md5=hashes["md5"],
        sha256=hashes["sha256"],
        password=password,
        size_bytes=total_size,
        is_split=is_split,
        volumes=[str(v) for v in volumes],
        cloud_synced=cloud_synced,
    )


if __name__ == "__main__":
    target = input("👉 请输入要打包的文件夹或文件路径: ").strip().strip('"')
    archive_folder(target)
