# AutoArchive

![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.10%2B-green)
![Version](https://img.shields.io/badge/version-v2.0.0-indigo)
![CI](https://github.com/oukai0529/AutoArchive/actions/workflows/build.yml/badge.svg)

> **AutoArchive v2.0** 是一款现代化的桌面加密冷备份工具，基于 **Python + CustomTkinter + 7-Zip + GitHub Gist**。  
> 专为解决网盘上传碎文件慢、内容审查与随机密码遗忘痛点而设计。

---

## 🖼️ 预览

![AutoArchive 运行截图](screenshots/demo.png)

> *v2.0 全新重构为三栏导航现代化桌面界面（工作台 / 密钥保险库 / 系统设置）。欢迎提交 PR 更新最新版截图。*

---

## ✨ v2.0 核心特性

* **🎨 全新现代化界面**：基于 `CustomTkinter` + `TkinterDnD2` 重构，支持 Dark / Light / System 主题、侧边栏导航与线程安全日志流。
* **🖱️ 拖拽即归档 / 解压**：支持拖入**文件夹、单文件**（自动 AES-256 + 头部加密 `-mhe=on`）或 **`.7z` / `.7z.001`**（自动查密还原），原生支持批量拖入与中文/空格路径。
* **✂️ 可选压缩等级 & 分卷归档**：支持 `-mx=0`（极速存储，适合视频冷备）到 `-mx=9`，以及 `1G / 2G / 4G` 分卷打包。
* **🔐 密钥保险库（Key Vault）**：内置搜索、时间戳与 MD5 展示、**一键复制密码**、JSON 备份导出，以及本地与云端**双向合并同步**。
* **🛡️ 防清空安全同步**：彻底修复了网络异常时可能覆盖清空 GitHub Gist 的隐患——云端拉取失败会立即中止写入，且所有密钥会**先原子写入本地保险库**。
* **📴 离线可用 & 自动回退**：无需强制配置 GitHub 即可启动；解密时云端不可用会自动回退查询本地 `local_keys_db.json`。
* **⚡ 一键创建私有 Gist**：设置页只需填入 GitHub Token（勾选 `gist` 权限），即可一键自动创建并绑定私有 Gist。
* **🤝 与 AnimeGuardian 无缝互通**：共用相同的 `keys_db.json` 密钥格式，可直接拖入 `AnimeGuardian` 生成的加密归档包自动解密。

---

## 🚀 快速开始

### 方式一：下载可执行文件（Windows）
1. 前往 [**Releases**](https://github.com/oukai0529/AutoArchive/releases/latest) 下载最新的 `AutoArchive.exe`。
2. 确保电脑已安装 [**7-Zip**](https://www.7-zip.org/)（程序会自动检测常见安装路径，也可在设置页手动指定）。
3. 双击启动即可在本地保险库模式下使用；如需多设备云端同步，在左侧 **系统设置** 中填写 GitHub Token 并点击 **一键创建私有 Gist**。

### 方式二：从源码运行
```bash
git clone https://github.com/oukai0529/AutoArchive.git
cd AutoArchive
pip install -r requirements.txt
python gui.py
```

---

## ⚙️ 配置文件说明 (`config.json`)

首次保存设置后自动生成（也可参考 `config.json.example`），该文件已被 `.gitignore` 忽略，请勿上传至公开仓库：

| 字段 | 说明 |
| --- | --- |
| `seven_zip_path` | `7z.exe` 路径，留空自动检测 |
| `github_token` | GitHub Personal Access Token（勾选 `gist` 权限） |
| `gist_id` | 私有 Gist ID（可在设置页一键创建） |
| `gist_filename` | 云端密钥文件名，默认 `keys_db.json` |
| `output_dir` / `restore_dir` | 默认归档输出 / 解压还原目录 |
| `compression_level` | 7-Zip 压缩等级（`0` / `1` / `5` / `9`） |
| `split_size` | 分卷大小（如 `""` / `"1g"` / `"2g"` / `"4g"`） |
| `theme` | 外观主题（`Dark` / `Light` / `System`） |

---

## 🧪 运行测试

```bash
pip install pytest
pytest -v
```

测试涵盖配置管理、原子保险库与合并去重、Gist 异常防清空保护，以及基于本地真实 7-Zip 的文件夹/单文件/分卷加密解密端到端往返验证。

---

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。
