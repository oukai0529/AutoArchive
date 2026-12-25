"""Unit & integration tests for AutoArchive v2.0."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cloud_sync
import config_manager
import packer
import unpacker
import vault


def test_config_load_and_save(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = config_manager.load_config(cfg_path)
    assert cfg["gist_filename"] == "keys_db.json"
    assert not config_manager.is_cloud_configured(cfg)

    cfg["github_token"] = "dummy_token"
    cfg["gist_id"] = "dummy_gist"
    cfg["theme"] = "Light"
    config_manager.save_config(cfg, cfg_path)

    reloaded = config_manager.load_config(cfg_path)
    assert reloaded["theme"] == "Light"
    assert config_manager.is_cloud_configured(reloaded)


def test_vault_merge_and_malformed_skip(tmp_path: Path) -> None:
    db_path = tmp_path / "local_keys_db.json"
    rec1 = {
        "original_name": "folder_a",
        "archive_name": "a.7z",
        "md5": "abc123",
        "password": "pw1",
        "created_at": "2026-01-01 10:00:00",
    }
    rec2 = {
        "original_name": "folder_b",
        "archive_name": "b.7z",
        "md5": "def456",
        "sha256": "sha_b",
        "password": "pw2",
        "created_at": "2026-01-02 10:00:00",
    }
    bad_rec = {"test": "connection_success", "time": "now"}

    vault.append_local_record(rec1, db_path=db_path)
    vault.append_local_record(rec1, db_path=db_path)  # duplicate
    loaded = vault.load_local_keys(db_path=db_path)
    assert len(loaded) == 1

    merged = vault.merge_records(loaded, [bad_rec, rec2])
    assert len(merged) == 2
    assert vault.find_record_by_hash("def456", records=merged)["password"] == "pw2"
    assert vault.find_record_by_hash("missing", "sha_b", records=merged)["original_name"] == "folder_b"


def test_cloud_sync_refuses_overwrite_on_load_error() -> None:
    """Critical regression test: failed GET must NEVER trigger PATCH wipe."""
    mock_session = MagicMock()
    mock_session.get.side_effect = requests.ConnectionError("network down")

    with patch.object(cloud_sync, "_build_session", return_value=mock_session):
        with pytest.raises(cloud_sync.CloudSyncError):
            cloud_sync.update_cloud_keys(
                {"original_name": "x", "archive_name": "x.7z", "md5": "m1", "password": "p1"},
                token="tok",
                gist_id="gid",
                log=lambda _: None,
            )
    mock_session.patch.assert_not_called()


def test_cloud_sync_refuses_overwrite_on_http_500() -> None:
    mock_resp = MagicMock(status_code=500, text="Internal Server Error")
    mock_session = MagicMock()
    mock_session.get.return_value = mock_resp

    with patch.object(cloud_sync, "_build_session", return_value=mock_session):
        with pytest.raises(cloud_sync.CloudSyncError):
            cloud_sync.update_cloud_keys(
                {"original_name": "x", "archive_name": "x.7z", "md5": "m1", "password": "p1"},
                token="tok",
                gist_id="gid",
                log=lambda _: None,
            )
    mock_session.patch.assert_not_called()


def test_cloud_sync_merges_and_patches() -> None:
    existing = [
        {"test": "legacy"},
        {
            "original_name": "old",
            "archive_name": "old.7z",
            "md5": "111",
            "password": "pw_old",
            "created_at": "2026-01-01 00:00:00",
        },
    ]
    new_rec = {
        "original_name": "new",
        "archive_name": "new.7z",
        "md5": "222",
        "password": "pw_new",
        "created_at": "2026-01-02 00:00:00",
    }

    get_resp = MagicMock(status_code=200)
    get_resp.json.return_value = {"files": {"keys_db.json": {"content": json.dumps(existing)}}}
    patch_resp = MagicMock(status_code=200)

    mock_session = MagicMock()
    mock_session.get.return_value = get_resp
    mock_session.patch.return_value = patch_resp

    with patch.object(cloud_sync, "_build_session", return_value=mock_session):
        ok = cloud_sync.update_cloud_keys(
            new_rec, token="tok", gist_id="gid", filename="keys_db.json", log=lambda _: None
        )

    assert ok is True
    assert mock_session.patch.called
    sent_content = json.loads(
        mock_session.patch.call_args.kwargs["json"]["files"]["keys_db.json"]["content"]
    )
    assert len(sent_content) == 2
    assert {r["md5"] for r in sent_content} == {"111", "222"}


def test_create_secret_gist() -> None:
    resp = MagicMock(status_code=201)
    resp.json.return_value = {"id": "new_gist_id_123"}
    mock_session = MagicMock()
    mock_session.post.return_value = resp

    with patch.object(cloud_sync, "_build_session", return_value=mock_session):
        gid = cloud_sync.create_secret_gist("ghp_dummy", filename="keys_db.json")
    assert gid == "new_gist_id_123"
    assert mock_session.post.call_args.kwargs["json"]["public"] is False


@pytest.mark.skipif(not config_manager.detect_7z_path(""), reason="7-Zip not installed")
def test_end_to_end_folder_and_file_roundtrip(tmp_path: Path) -> None:
    src_dir = tmp_path / "测试文件夹 with spaces"
    src_dir.mkdir()
    (src_dir / "note.txt").write_text("hello AutoArchive v2", encoding="utf-8")

    out_dir = tmp_path / "out"
    restore_dir = tmp_path / "restore"
    db_path = tmp_path / "vault.json"
    cfg = {"seven_zip_path": "", "github_token": "", "gist_id": "", "compression_level": 0}

    # Folder round-trip
    pack_res = packer.archive_folder(
        src_dir, config=cfg, output_dir=out_dir, db_path=db_path, log=lambda _: None
    )
    assert pack_res.success is True
    assert Path(pack_res.archive_path).exists()
    assert not pack_res.cloud_synced

    unpack_res = unpacker.unpack_archive(
        pack_res.archive_path, config=cfg, restore_dir=restore_dir, db_path=db_path, log=lambda _: None
    )
    assert unpack_res.success is True
    assert unpack_res.source_vault == "local"
    restored_file = restore_dir / src_dir.name / "note.txt"
    assert restored_file.read_text(encoding="utf-8") == "hello AutoArchive v2"

    # Single file round-trip
    single = tmp_path / "single.bin"
    single.write_bytes(b"Z" * 1024)
    p2 = packer.archive_folder(single, config=cfg, output_dir=out_dir, db_path=db_path, log=lambda _: None)
    assert p2.success is True
    u2 = unpacker.unpack_archive(p2.archive_path, config=cfg, restore_dir=restore_dir, db_path=db_path, log=lambda _: None)
    assert u2.success is True
    assert (restore_dir / "single.bin").read_bytes() == b"Z" * 1024


@pytest.mark.skipif(not config_manager.detect_7z_path(""), reason="7-Zip not installed")
def test_end_to_end_split_volume_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "big.dat"
    src.write_bytes(bytes(range(256)) * 6000)  # ~1.5 MB

    out_dir = tmp_path / "split_out"
    restore_dir = tmp_path / "split_restore"
    db_path = tmp_path / "split_vault.json"
    cfg = {"seven_zip_path": "", "github_token": "", "gist_id": "", "compression_level": 0}

    pack_res = packer.archive_folder(
        src,
        config=cfg,
        split_size="1m",
        output_dir=out_dir,
        db_path=db_path,
        log=lambda _: None,
    )
    assert pack_res.success is True
    assert pack_res.is_split is True
    assert len(pack_res.volumes) >= 2
    assert pack_res.archive_name.endswith(".7z.001")

    unpack_res = unpacker.unpack_archive(
        pack_res.archive_path, config=cfg, restore_dir=restore_dir, db_path=db_path, log=lambda _: None
    )
    assert unpack_res.success is True
    assert (restore_dir / "big.dat").read_bytes() == src.read_bytes()


@pytest.mark.skipif(not config_manager.detect_7z_path(""), reason="7-Zip not installed")
def test_unpack_falls_back_to_local_when_cloud_fails(tmp_path: Path) -> None:
    src = tmp_path / "secret.txt"
    src.write_text("offline safe", encoding="utf-8")
    out_dir = tmp_path / "out"
    restore_dir = tmp_path / "restore"
    db_path = tmp_path / "vault.json"
    cfg_local = {"seven_zip_path": "", "github_token": "", "gist_id": ""}
    pack_res = packer.archive_folder(src, config=cfg_local, output_dir=out_dir, db_path=db_path, log=lambda _: None)
    assert pack_res.success

    cfg_cloud = {"seven_zip_path": "", "github_token": "tok", "gist_id": "gid", "gist_filename": "keys_db.json"}
    with patch.object(cloud_sync, "load_cloud_keys", side_effect=cloud_sync.CloudSyncError("offline")):
        unpack_res = unpacker.unpack_archive(
            pack_res.archive_path, config=cfg_cloud, restore_dir=restore_dir, db_path=db_path, log=lambda _: None
        )
    assert unpack_res.success is True
    assert unpack_res.source_vault == "local"
    assert (restore_dir / "secret.txt").read_text(encoding="utf-8") == "offline safe"
