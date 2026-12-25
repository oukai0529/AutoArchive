"""Safe GitHub Gist cloud key synchronization for AutoArchive v2.0.

Key safety guarantee:
- load_cloud_keys() raises CloudSyncError on ANY failure (network error, HTTP != 200,
  missing file, invalid JSON). It NEVER silently returns [] on error, preventing
  accidental overwrite/wipe of the remote Gist vault.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import config_manager
import vault

GITHUB_API_BASE = "https://api.github.com"
DEFAULT_TIMEOUT = 15
DEFAULT_FILENAME = "keys_db.json"


class CloudSyncError(Exception):
    """Raised when syncing with GitHub Gist fails."""


def _build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.6,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "PATCH", "POST"]),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }


def _resolve_credentials(
    token: Optional[str] = None,
    gist_id: Optional[str] = None,
    filename: Optional[str] = None,
) -> tuple[str, str, str]:
    cfg = config_manager.load_config()
    eff_token = (token if token is not None else str(cfg.get("github_token") or "")).strip()
    eff_gist_id = (gist_id if gist_id is not None else str(cfg.get("gist_id") or "")).strip()
    eff_filename = (
        filename if filename is not None else str(cfg.get("gist_filename") or DEFAULT_FILENAME)
    ).strip() or DEFAULT_FILENAME
    return eff_token, eff_gist_id, eff_filename


def load_cloud_keys(
    token: Optional[str] = None,
    gist_id: Optional[str] = None,
    filename: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Download and parse the key vault list from GitHub Gist.

    Raises CloudSyncError on any error so callers never accidentally overwrite the vault.
    """
    eff_token, eff_gist_id, eff_filename = _resolve_credentials(token, gist_id, filename)
    if not eff_token or not eff_gist_id:
        raise CloudSyncError("未配置 GitHub Token 或 Gist ID。")

    url = f"{GITHUB_API_BASE}/gists/{eff_gist_id}"
    session = _build_session()
    try:
        response = session.get(url, headers=_headers(eff_token), timeout=timeout)
    except requests.RequestException as exc:
        raise CloudSyncError(f"连接 GitHub Gist 失败: {exc}") from exc

    if response.status_code != 200:
        detail = response.text[:200] if response.text else ""
        raise CloudSyncError(f"读取 Gist 失败 (HTTP {response.status_code}): {detail}")

    try:
        payload = response.json()
        files = payload.get("files") or {}
        if eff_filename not in files:
            raise CloudSyncError(f"Gist 中找不到文件 '{eff_filename}'。")
        file_obj = files[eff_filename]
        raw_content = file_obj.get("content")
        if file_obj.get("truncated") and file_obj.get("raw_url"):
            raw_resp = session.get(
                file_obj["raw_url"], headers=_headers(eff_token), timeout=timeout
            )
            if raw_resp.status_code != 200:
                raise CloudSyncError(f"读取完整 Gist 内容失败 (HTTP {raw_resp.status_code})")
            raw_content = raw_resp.text
        if raw_content is None:
            raise CloudSyncError(f"Gist 文件 '{eff_filename}' 内容为空。")
        data = json.loads(raw_content)
        if not isinstance(data, list):
            raise CloudSyncError("Gist 密码本格式错误：根节点必须是 JSON 数组。")
        return data
    except CloudSyncError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise CloudSyncError(f"解析 Gist 数据失败: {exc}") from exc


def _patch_cloud_keys(
    records: list[dict[str, Any]],
    token: str,
    gist_id: str,
    filename: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    url = f"{GITHUB_API_BASE}/gists/{gist_id}"
    payload = {
        "files": {
            filename: {
                "content": json.dumps(records, indent=4, ensure_ascii=False),
            }
        }
    }
    session = _build_session()
    try:
        response = session.patch(url, headers=_headers(token), json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise CloudSyncError(f"上传至 GitHub Gist 失败: {exc}") from exc

    if response.status_code != 200:
        detail = response.text[:200] if response.text else ""
        raise CloudSyncError(f"更新 Gist 失败 (HTTP {response.status_code}): {detail}")


def update_cloud_keys(
    new_record: dict[str, Any],
    token: Optional[str] = None,
    gist_id: Optional[str] = None,
    filename: Optional[str] = None,
    log: Callable[[str], None] = print,
    timeout: int = DEFAULT_TIMEOUT,
) -> bool:
    """Safely pull remote Gist, merge new_record without dropping history, and PATCH back."""
    eff_token, eff_gist_id, eff_filename = _resolve_credentials(token, gist_id, filename)
    log("☁️ 正在从 GitHub Gist 拉取最新密钥本...")
    current_data = load_cloud_keys(
        token=eff_token, gist_id=eff_gist_id, filename=eff_filename, timeout=timeout
    )
    merged = vault.merge_records([new_record], current_data)

    log("☁️ 正在合并并上传新记录到 GitHub Gist...")
    _patch_cloud_keys(merged, eff_token, eff_gist_id, eff_filename, timeout=timeout)
    log(f"✅ 云端同步成功！(共 {len(merged)} 条有效记录)")
    return True


def sync_all_keys(
    local_records: list[dict[str, Any]],
    token: Optional[str] = None,
    gist_id: Optional[str] = None,
    filename: Optional[str] = None,
    log: Callable[[str], None] = print,
    timeout: int = DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Bidirectionally merge local and remote Gist key vaults and persist to both."""
    eff_token, eff_gist_id, eff_filename = _resolve_credentials(token, gist_id, filename)
    log("☁️ 正在拉取云端密钥本...")
    cloud_records = load_cloud_keys(
        token=eff_token, gist_id=eff_gist_id, filename=eff_filename, timeout=timeout
    )
    merged = vault.merge_records(local_records, cloud_records)
    log(f"🔄 正在回写合并结果 (本地 {len(local_records)} / 云端 {len(cloud_records)} → 合并 {len(merged)})...")
    _patch_cloud_keys(merged, eff_token, eff_gist_id, eff_filename, timeout=timeout)
    log("✅ 双向同步完成！")
    return merged


def create_secret_gist(
    token: str,
    filename: str = DEFAULT_FILENAME,
    description: str = "AutoArchive Encrypted Key Vault",
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Create a new private (secret) Gist initialized with an empty JSON array and return its ID."""
    clean_token = (token or "").strip()
    if not clean_token:
        raise CloudSyncError("请先填写 GitHub Token (需勾选 gist 权限)。")

    payload = {
        "description": description,
        "public": False,
        "files": {
            filename: {
                "content": "[]\n",
            }
        },
    }
    session = _build_session()
    try:
        response = session.post(
            f"{GITHUB_API_BASE}/gists",
            headers=_headers(clean_token),
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise CloudSyncError(f"创建 Gist 请求失败: {exc}") from exc

    if response.status_code != 201:
        detail = response.text[:200] if response.text else ""
        raise CloudSyncError(f"创建 Gist 失败 (HTTP {response.status_code}): {detail}")

    gist_id = response.json().get("id")
    if not gist_id:
        raise CloudSyncError("创建成功但未返回 Gist ID。")
    return str(gist_id)


def test_connection(
    token: Optional[str] = None,
    gist_id: Optional[str] = None,
    filename: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[bool, str, int]:
    """Verify Gist credentials and return (ok, human_message, valid_record_count)."""
    try:
        records = load_cloud_keys(
            token=token, gist_id=gist_id, filename=filename, timeout=timeout
        )
        valid_count = sum(1 for r in records if vault.is_valid_record(r))
        return True, f"连接成功，云端共有 {valid_count} 条有效记录。", valid_count
    except CloudSyncError as exc:
        return False, str(exc), 0
