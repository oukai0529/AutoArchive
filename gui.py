"""AutoArchive v2.0 — Modern Desktop GUI powered by CustomTkinter + TkinterDnD2."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

import cloud_sync
import config_manager
import packer
import unpacker
import vault

APP_VERSION = "v2.0.0"

COMPRESSION_OPTIONS = {
    "存储 -mx=0 (极速/视频)": 0,
    "快速 -mx=1": 1,
    "标准 -mx=5": 5,
    "极限 -mx=9": 9,
}
COMPRESSION_REVERSE = {v: k for k, v in COMPRESSION_OPTIONS.items()}

SPLIT_OPTIONS = {
    "不分卷": "",
    "1G 分卷": "1g",
    "2G 分卷": "2g",
    "4G 分卷": "4g",
}
SPLIT_REVERSE = {v: k for k, v in SPLIT_OPTIONS.items()}


def open_folder(path: Path) -> None:
    """Open a directory in the OS file explorer."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path)])


class AutoArchiveApp(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self) -> None:
        self.config_data = config_manager.load_config()
        ctk.set_appearance_mode(str(self.config_data.get("theme") or "Dark"))
        ctk.set_default_color_theme("blue")

        super().__init__()
        self.TkdndVersion = TkinterDnD._require(self)

        self.title(f"AutoArchive {APP_VERSION}")
        self.geometry("960x640")
        self.minsize(840, 560)

        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._busy = False
        self._active_page = "workspace"
        self._vault_records: list[dict[str, Any]] = []

        self._build_layout()
        self._show_page("workspace")
        self._refresh_cloud_badge()
        self._refresh_vault_list()

        self.after(60, self._poll_queue)

    # ------------------------------------------------------------------
    # Thread-safe UI Event Queue
    # ------------------------------------------------------------------
    def _emit_log(self, message: str) -> None:
        self._ui_queue.put(("log", message))

    def _emit_status(self, text: str, tone: str = "idle") -> None:
        self._ui_queue.put(("status", (text, tone)))

    def _emit_busy(self, busy: bool) -> None:
        self._ui_queue.put(("busy", busy))

    def _emit_callback(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(("call", fn))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "log":
                    self._append_log_ui(str(payload))
                elif kind == "status":
                    text, tone = payload
                    self._set_status_ui(text, tone)
                elif kind == "busy":
                    self._set_busy_ui(bool(payload))
                elif kind == "call":
                    payload()
        except queue.Empty:
            pass
        self.after(60, self._poll_queue)

    # ------------------------------------------------------------------
    # Layout Construction
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar
        self.sidebar = ctk.CTkFrame(self, width=210, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(6, weight=1)

        brand_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand_frame.grid(row=0, column=0, padx=18, pady=(24, 16), sticky="ew")

        ctk.CTkLabel(
            brand_frame,
            text="AutoArchive",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand_frame,
            text=f"加密冷备份工具  ·  {APP_VERSION}",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
        ).pack(anchor="w", pady=(2, 0))

        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("workspace", "📦  归档 / 解压"),
            ("vault", "🔐  密钥保险库"),
            ("settings", "⚙️  系统设置"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                anchor="w",
                height=40,
                corner_radius=8,
                font=ctk.CTkFont(size=14),
                fg_color="transparent",
                text_color=("gray15", "gray90"),
                hover_color=("gray82", "gray25"),
                command=lambda k=key: self._show_page(k),
            )
            btn.grid(row=idx, column=0, padx=14, pady=4, sticky="ew")
            self.nav_buttons[key] = btn

        # Bottom cloud status pill
        self.cloud_badge = ctk.CTkLabel(
            self.sidebar,
            text="● 检测中...",
            font=ctk.CTkFont(size=12),
            corner_radius=12,
            height=28,
            fg_color=("gray85", "gray22"),
        )
        self.cloud_badge.grid(row=7, column=0, padx=14, pady=(8, 6), sticky="ew")

        self.seven_zip_badge = ctk.CTkLabel(
            self.sidebar,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray60"),
        )
        self.seven_zip_badge.grid(row=8, column=0, padx=14, pady=(0, 18), sticky="w")

        # Main container
        self.main_area = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.main_area.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)
        self.main_area.grid_rowconfigure(0, weight=1)
        self.main_area.grid_columnconfigure(0, weight=1)

        self.pages: dict[str, ctk.CTkFrame] = {
            "workspace": self._build_workspace_page(self.main_area),
            "vault": self._build_vault_page(self.main_area),
            "settings": self._build_settings_page(self.main_area),
        }

    def _show_page(self, name: str) -> None:
        self._active_page = name
        for key, frame in self.pages.items():
            if key == name:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()
        for key, btn in self.nav_buttons.items():
            if key == name:
                btn.configure(fg_color=("#2563EB", "#1D4ED8"), text_color="white")
            else:
                btn.configure(fg_color="transparent", text_color=("gray15", "gray90"))
        if name == "vault":
            self._refresh_vault_list()

    # ------------------------------------------------------------------
    # Page 1: Workspace (Drag & Drop + Quick Options + Log)
    # ------------------------------------------------------------------
    def _build_workspace_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(4, weight=1)

        # Header
        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text="工作台", font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text="拖入文件夹/文件自动 AES-256 加密归档；拖入 .7z 或 .7z.001 自动匹配密钥解压",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        # Onboarding hint banner (hidden if cloud is configured)
        self.onboarding_banner = ctk.CTkFrame(
            page, corner_radius=10, fg_color=("#FEF3C7", "#3B2F12")
        )
        self.onboarding_banner.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.onboarding_banner.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self.onboarding_banner,
            text="💡 当前为本地保险库模式（密钥仍会自动保存）。前往「系统设置」可一键创建 GitHub 私有 Gist 开启云端同步。",
            font=ctk.CTkFont(size=12),
            text_color=("#92400E", "#FDE68A"),
            wraplength=560,
            justify="left",
        ).grid(row=0, column=0, padx=14, pady=8, sticky="w")
        ctk.CTkButton(
            self.onboarding_banner,
            text="去设置",
            width=72,
            height=26,
            command=lambda: self._show_page("settings"),
        ).grid(row=0, column=1, padx=12, pady=8)

        # Drag & Drop card
        self.drop_card = ctk.CTkFrame(
            page,
            corner_radius=14,
            border_width=2,
            border_color=("gray70", "gray35"),
            fg_color=("gray93", "#1A1D24"),
            height=175,
        )
        self.drop_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self.drop_card.grid_propagate(False)
        self.drop_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.drop_card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center")

        self.drop_icon = ctk.CTkLabel(inner, text="🗂️", font=ctk.CTkFont(size=34))
        self.drop_icon.pack(pady=(0, 4))
        self.drop_title = ctk.CTkLabel(
            inner,
            text="拖拽文件、文件夹或 .7z 压缩包到此处",
            font=ctk.CTkFont(size=16, weight="bold"),
        )
        self.drop_title.pack()
        ctk.CTkLabel(
            inner,
            text="支持批量拖入  ·  自动识别中文与空格路径  ·  头部加密 (-mhe=on)",
            font=ctk.CTkFont(size=12),
            text_color=("gray45", "gray60"),
        ).pack(pady=(2, 12))

        btn_row = ctk.CTkFrame(inner, fg_color="transparent")
        btn_row.pack()
        self.btn_pick_folder = ctk.CTkButton(
            btn_row, text="选择文件夹", width=116, command=self._pick_folder
        )
        self.btn_pick_folder.pack(side="left", padx=5)
        self.btn_pick_file = ctk.CTkButton(
            btn_row,
            text="选择文件",
            width=100,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray36"),
            command=self._pick_file,
        )
        self.btn_pick_file.pack(side="left", padx=5)
        self.btn_pick_archive = ctk.CTkButton(
            btn_row,
            text="选择压缩包 (.7z)",
            width=136,
            fg_color=("#059669", "#047857"),
            hover_color=("#047857", "#065F46"),
            command=self._pick_archive,
        )
        self.btn_pick_archive.pack(side="left", padx=5)

        # Register DnD on the card and inner widgets so drops anywhere in the card work
        for widget in (self.drop_card, inner, self.drop_icon, self.drop_title):
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

        # Quick controls row
        controls = ctk.CTkFrame(page, corner_radius=10)
        controls.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        controls.grid_columnconfigure(4, weight=1)

        ctk.CTkLabel(controls, text="压缩等级:", font=ctk.CTkFont(size=12)).grid(
            row=0, column=0, padx=(12, 6), pady=10
        )
        init_comp = COMPRESSION_REVERSE.get(
            int(self.config_data.get("compression_level", 0)), "存储 -mx=0 (极速/视频)"
        )
        self.comp_var = ctk.StringVar(value=init_comp)
        self.comp_menu = ctk.CTkOptionMenu(
            controls,
            values=list(COMPRESSION_OPTIONS.keys()),
            variable=self.comp_var,
            width=175,
        )
        self.comp_menu.grid(row=0, column=1, padx=(0, 14), pady=10)

        ctk.CTkLabel(controls, text="分卷:", font=ctk.CTkFont(size=12)).grid(
            row=0, column=2, padx=(0, 6), pady=10
        )
        init_split = SPLIT_REVERSE.get(str(self.config_data.get("split_size") or "").lower(), "不分卷")
        self.split_var = ctk.StringVar(value=init_split)
        self.split_menu = ctk.CTkOptionMenu(
            controls,
            values=list(SPLIT_OPTIONS.keys()),
            variable=self.split_var,
            width=100,
        )
        self.split_menu.grid(row=0, column=3, padx=(0, 10), pady=10)

        ctk.CTkButton(
            controls,
            text="打开输出目录",
            width=106,
            fg_color="transparent",
            border_width=1,
            text_color=("gray15", "gray90"),
            command=lambda: open_folder(
                config_manager.resolve_app_path(str(self.config_data.get("output_dir") or "output_archives"))
            ),
        ).grid(row=0, column=5, padx=(4, 6), pady=10)

        ctk.CTkButton(
            controls,
            text="打开还原目录",
            width=106,
            fg_color="transparent",
            border_width=1,
            text_color=("gray15", "gray90"),
            command=lambda: open_folder(
                config_manager.resolve_app_path(str(self.config_data.get("restore_dir") or "restored_files"))
            ),
        ).grid(row=0, column=6, padx=(0, 12), pady=10)

        # Status + Log Card
        log_card = ctk.CTkFrame(page, corner_radius=12)
        log_card.grid(row=4, column=0, sticky="nsew")
        log_card.grid_rowconfigure(2, weight=1)
        log_card.grid_columnconfigure(0, weight=1)

        status_bar = ctk.CTkFrame(log_card, fg_color="transparent")
        status_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        status_bar.grid_columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(
            status_bar,
            text="🟢 就绪，等待拖入文件",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=("#15803D", "#4ADE80"),
        )
        self.status_label.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            status_bar,
            text="清空日志",
            width=72,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color=("gray82", "gray26"),
            text_color=("gray20", "gray85"),
            hover_color=("gray72", "gray35"),
            command=self._clear_log,
        ).grid(row=0, column=1, sticky="e")

        self.progress = ctk.CTkProgressBar(log_card, height=6, mode="indeterminate")
        self.progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(2, 8))
        self.progress.set(0)

        self.log_box = ctk.CTkTextbox(
            log_card,
            font=ctk.CTkFont(family="Consolas", size=12),
            corner_radius=8,
            wrap="word",
            state="disabled",
        )
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self._append_log_ui(f"AutoArchive {APP_VERSION} 已启动。支持安全 Gist 同步与本地离线回退。\n")

        return page

    # ------------------------------------------------------------------
    # Page 2: Key Vault
    # ------------------------------------------------------------------
    def _build_vault_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text="密钥保险库", font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, sticky="w")
        self.vault_count_label = ctk.CTkLabel(
            header,
            text="共 0 条记录",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
        )
        self.vault_count_label.grid(row=0, column=1, sticky="e")

        toolbar = ctk.CTkFrame(page, corner_radius=10)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        toolbar.grid_columnconfigure(0, weight=1)

        self.vault_search_var = ctk.StringVar()
        self.vault_search_var.trace_add("write", lambda *_: self._render_vault_rows())
        ctk.CTkEntry(
            toolbar,
            placeholder_text="搜索原始名称、压缩包名或 MD5...",
            textvariable=self.vault_search_var,
        ).grid(row=0, column=0, padx=12, pady=10, sticky="ew")

        ctk.CTkButton(
            toolbar,
            text="云端双向同步",
            width=116,
            command=self._sync_vault_clicked,
        ).grid(row=0, column=1, padx=(0, 6), pady=10)

        ctk.CTkButton(
            toolbar,
            text="刷新",
            width=64,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            command=self._refresh_vault_list,
        ).grid(row=0, column=2, padx=(0, 6), pady=10)

        ctk.CTkButton(
            toolbar,
            text="导出 JSON",
            width=92,
            fg_color="transparent",
            border_width=1,
            text_color=("gray15", "gray90"),
            command=self._export_vault_json,
        ).grid(row=0, column=3, padx=(0, 12), pady=10)

        self.vault_scroll = ctk.CTkScrollableFrame(page, corner_radius=12)
        self.vault_scroll.grid(row=2, column=0, sticky="nsew")
        self.vault_scroll.grid_columnconfigure(0, weight=1)

        return page

    # ------------------------------------------------------------------
    # Page 3: Settings
    # ------------------------------------------------------------------
    def _build_settings_page(self, parent: ctk.CTkFrame) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            page, text="系统设置", font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, sticky="w", pady=(0, 12))

        form = ctk.CTkScrollableFrame(page, corner_radius=12)
        form.grid(row=1, column=0, sticky="nsew")
        form.grid_columnconfigure(1, weight=1)

        # 7-Zip Path
        ctk.CTkLabel(form, text="7-Zip 路径", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=0, column=0, padx=16, pady=(16, 8), sticky="w"
        )
        self.set_7z_var = ctk.StringVar(value=str(self.config_data.get("seven_zip_path") or ""))
        ctk.CTkEntry(form, textvariable=self.set_7z_var, placeholder_text="留空自动检测").grid(
            row=0, column=1, padx=8, pady=(16, 8), sticky="ew"
        )
        btns_7z = ctk.CTkFrame(form, fg_color="transparent")
        btns_7z.grid(row=0, column=2, padx=(0, 16), pady=(16, 8))
        ctk.CTkButton(btns_7z, text="自动检测", width=76, command=self._auto_detect_7z).pack(
            side="left", padx=2
        )
        ctk.CTkButton(
            btns_7z,
            text="浏览",
            width=58,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            command=self._browse_7z,
        ).pack(side="left", padx=2)

        # GitHub Token
        ctk.CTkLabel(form, text="GitHub Token", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=1, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_token_var = ctk.StringVar(value=str(self.config_data.get("github_token") or ""))
        self.set_token_entry = ctk.CTkEntry(
            form,
            textvariable=self.set_token_var,
            placeholder_text="ghp_... (需要勾选 gist 权限)",
            show="•",
        )
        self.set_token_entry.grid(row=1, column=1, padx=8, pady=8, sticky="ew")
        self._token_visible = False
        self.btn_toggle_token = ctk.CTkButton(
            form,
            text="显示",
            width=64,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            command=self._toggle_token_visibility,
        )
        self.btn_toggle_token.grid(row=1, column=2, padx=(0, 16), pady=8, sticky="w")

        # Gist ID
        ctk.CTkLabel(form, text="Gist ID", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=2, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_gist_var = ctk.StringVar(value=str(self.config_data.get("gist_id") or ""))
        ctk.CTkEntry(
            form, textvariable=self.set_gist_var, placeholder_text="留空后可点击右侧一键创建"
        ).grid(row=2, column=1, padx=8, pady=8, sticky="ew")
        ctk.CTkButton(
            form,
            text="一键创建私有 Gist",
            width=136,
            fg_color=("#059669", "#047857"),
            hover_color=("#047857", "#065F46"),
            command=self._create_gist_clicked,
        ).grid(row=2, column=2, padx=(0, 16), pady=8)

        # Gist filename
        ctk.CTkLabel(form, text="云端文件名", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=3, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_gist_file_var = ctk.StringVar(
            value=str(self.config_data.get("gist_filename") or "keys_db.json")
        )
        ctk.CTkEntry(form, textvariable=self.set_gist_file_var).grid(
            row=3, column=1, padx=8, pady=8, sticky="ew"
        )

        # Output dir
        ctk.CTkLabel(form, text="归档输出目录", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=4, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_out_var = ctk.StringVar(
            value=str(self.config_data.get("output_dir") or "output_archives")
        )
        ctk.CTkEntry(form, textvariable=self.set_out_var).grid(
            row=4, column=1, padx=8, pady=8, sticky="ew"
        )
        ctk.CTkButton(
            form,
            text="浏览",
            width=64,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            command=lambda: self._browse_dir(self.set_out_var),
        ).grid(row=4, column=2, padx=(0, 16), pady=8, sticky="w")

        # Restore dir
        ctk.CTkLabel(form, text="解压还原目录", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=5, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_restore_var = ctk.StringVar(
            value=str(self.config_data.get("restore_dir") or "restored_files")
        )
        ctk.CTkEntry(form, textvariable=self.set_restore_var).grid(
            row=5, column=1, padx=8, pady=8, sticky="ew"
        )
        ctk.CTkButton(
            form,
            text="浏览",
            width=64,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            command=lambda: self._browse_dir(self.set_restore_var),
        ).grid(row=5, column=2, padx=(0, 16), pady=8, sticky="w")

        # Theme selector
        ctk.CTkLabel(form, text="外观主题", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=6, column=0, padx=16, pady=8, sticky="w"
        )
        self.set_theme_var = ctk.StringVar(value=str(self.config_data.get("theme") or "Dark"))
        ctk.CTkSegmentedButton(
            form,
            values=["Dark", "Light", "System"],
            variable=self.set_theme_var,
            command=ctk.set_appearance_mode,
        ).grid(row=6, column=1, padx=8, pady=8, sticky="w")

        # Feedback label
        self.settings_feedback = ctk.CTkLabel(
            form,
            text="",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            wraplength=520,
            justify="left",
        )
        self.settings_feedback.grid(row=7, column=0, columnspan=3, padx=16, pady=(10, 6), sticky="w")

        # Bottom action buttons
        action_row = ctk.CTkFrame(page, fg_color="transparent")
        action_row.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ctk.CTkButton(
            action_row,
            text="测试云端连接",
            width=128,
            fg_color=("gray75", "gray28"),
            text_color=("gray10", "gray95"),
            hover_color=("gray65", "gray36"),
            command=self._test_cloud_clicked,
        ).pack(side="left")
        ctk.CTkButton(
            action_row,
            text="保存设置",
            width=128,
            command=self._save_settings_clicked,
        ).pack(side="right")

        return page

    # ------------------------------------------------------------------
    # UI State Helpers
    # ------------------------------------------------------------------
    def _append_log_ui(self, message: str) -> None:
        text = message if message.endswith("\n") else message + "\n"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _set_status_ui(self, text: str, tone: str) -> None:
        colors = {
            "idle": ("#15803D", "#4ADE80"),
            "busy": ("#B45309", "#FBBF24"),
            "error": ("#B91C1C", "#F87171"),
            "ok": ("#15803D", "#4ADE80"),
        }
        self.status_label.configure(text=text, text_color=colors.get(tone, colors["idle"]))

    def _set_busy_ui(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for btn in (self.btn_pick_folder, self.btn_pick_file, self.btn_pick_archive):
            btn.configure(state=state)
        if busy:
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.set(1.0)

    def _refresh_cloud_badge(self) -> None:
        configured = config_manager.is_cloud_configured(self.config_data)
        if configured:
            self.cloud_badge.configure(
                text="● GitHub Gist 已配置",
                text_color=("#15803D", "#4ADE80"),
            )
            self.onboarding_banner.grid_forget()
        else:
            self.cloud_badge.configure(
                text="● 仅本地保险库",
                text_color=("#B45309", "#FBBF24"),
            )
            self.onboarding_banner.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        detected = config_manager.detect_7z_path(str(self.config_data.get("seven_zip_path") or ""))
        if detected:
            self.seven_zip_badge.configure(text="7-Zip: 已就绪 ✓")
        else:
            self.seven_zip_badge.configure(
                text="7-Zip: 未检测到 (请设置)", text_color=("#B91C1C", "#F87171")
            )

    # ------------------------------------------------------------------
    # Actions: Drag & Drop / File Pickers / Task Runner
    # ------------------------------------------------------------------
    def _on_drop(self, event: Any) -> None:
        if self._busy:
            self._emit_log("⚠️ 当前有任务正在执行，请稍后再拖入。")
            return
        try:
            paths = list(self.tk.splitlist(event.data))
        except Exception:
            raw = str(event.data).strip()
            if raw.startswith("{") and raw.endswith("}"):
                raw = raw[1:-1]
            paths = [raw]
        paths = [p.strip() for p in paths if p and p.strip()]
        if paths:
            self._dispatch_paths(paths)

    def _pick_folder(self) -> None:
        path = filedialog.askdirectory(title="选择要加密归档的文件夹")
        if path:
            self._dispatch_paths([path])

    def _pick_file(self) -> None:
        path = filedialog.askopenfilename(title="选择要加密归档的文件")
        if path:
            self._dispatch_paths([path])

    def _pick_archive(self) -> None:
        path = filedialog.askopenfilename(
            title="选择要解密的压缩包",
            filetypes=[("7-Zip Archives", "*.7z *.001"), ("All Files", "*.*")],
        )
        if path:
            self._dispatch_paths([path])

    def _dispatch_paths(self, paths: list[str]) -> None:
        comp_level = COMPRESSION_OPTIONS.get(self.comp_var.get(), 0)
        split_size = SPLIT_OPTIONS.get(self.split_var.get(), "")
        cfg = dict(self.config_data)

        def worker() -> None:
            self._emit_busy(True)
            ok_count = 0
            fail_count = 0
            for idx, raw_path in enumerate(paths, start=1):
                p = Path(raw_path)
                self._emit_log(f"\n── 任务 {idx}/{len(paths)}: {p.name} ──")
                if not p.exists():
                    self._emit_log(f"❌ 路径不存在: {p}")
                    fail_count += 1
                    continue

                if p.is_file() and unpacker.is_supported_archive(p):
                    self._emit_status(f"🟡 正在解密: {p.name}", "busy")
                    res = unpacker.unpack_archive(p, config=cfg, log=self._emit_log)
                    if res.success:
                        ok_count += 1
                    else:
                        fail_count += 1
                else:
                    self._emit_status(f"🟡 正在加密归档: {p.name}", "busy")
                    res = packer.archive_folder(
                        p,
                        config=cfg,
                        compression_level=comp_level,
                        split_size=split_size,
                        log=self._emit_log,
                    )
                    if res.success:
                        ok_count += 1
                    else:
                        fail_count += 1

            self._emit_busy(False)
            if fail_count == 0:
                self._emit_status(f"🟢 完成：成功 {ok_count} 项", "ok")
            else:
                self._emit_status(f"🔴 结束：成功 {ok_count} / 失败 {fail_count}", "error")
            self._emit_callback(self._refresh_vault_list)

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Vault Page Logic
    # ------------------------------------------------------------------
    def _refresh_vault_list(self) -> None:
        self._vault_records = sorted(
            [r for r in vault.load_local_keys() if vault.is_valid_record(r)],
            key=lambda r: str(r.get("created_at") or ""),
            reverse=True,
        )
        self._render_vault_rows()

    def _render_vault_rows(self) -> None:
        for child in self.vault_scroll.winfo_children():
            child.destroy()

        query = self.vault_search_var.get().strip().lower()
        filtered = [
            r
            for r in self._vault_records
            if not query
            or query in str(r.get("original_name") or "").lower()
            or query in str(r.get("archive_name") or "").lower()
            or query in str(r.get("md5") or "").lower()
        ]
        self.vault_count_label.configure(
            text=f"显示 {len(filtered)} / {len(self._vault_records)} 条有效记录"
        )

        if not filtered:
            ctk.CTkLabel(
                self.vault_scroll,
                text="暂无匹配的密钥记录",
                font=ctk.CTkFont(size=13),
                text_color=("gray45", "gray60"),
            ).grid(row=0, column=0, pady=40)
            return

        for idx, rec in enumerate(filtered):
            card = ctk.CTkFrame(self.vault_scroll, corner_radius=10)
            card.grid(row=idx, column=0, sticky="ew", padx=6, pady=5)
            card.grid_columnconfigure(0, weight=1)

            orig = str(rec.get("original_name") or "未命名")
            arc_name = str(rec.get("archive_name") or "")
            created = str(rec.get("created_at") or "")
            md5_short = str(rec.get("md5") or "")[:12]
            pw = str(rec.get("password") or "")

            ctk.CTkLabel(
                card,
                text=orig,
                font=ctk.CTkFont(size=14, weight="bold"),
                anchor="w",
            ).grid(row=0, column=0, padx=14, pady=(10, 2), sticky="ew")

            meta = f"{arc_name}   ·   MD5: {md5_short}…   ·   {created}"
            ctk.CTkLabel(
                card,
                text=meta,
                font=ctk.CTkFont(family="Consolas", size=11),
                text_color=("gray40", "gray65"),
                anchor="w",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="ew")

            copy_btn = ctk.CTkButton(card, text="复制密码", width=92, height=30)
            copy_btn.configure(command=lambda p=pw, b=copy_btn: self._copy_password(p, b))
            copy_btn.grid(row=0, column=1, rowspan=2, padx=14, pady=10)

    def _copy_password(self, password: str, btn: ctk.CTkButton) -> None:
        self.clipboard_clear()
        self.clipboard_append(password)
        btn.configure(text="已复制 ✓", fg_color=("#059669", "#047857"))
        self.after(
            1400,
            lambda: btn.configure(text="复制密码", fg_color=ctk.ThemeManager.theme["CTkButton"]["fg_color"]),
        )

    def _sync_vault_clicked(self) -> None:
        cfg = dict(self.config_data)
        if not config_manager.is_cloud_configured(cfg):
            messagebox.showinfo("提示", "请先在「系统设置」中配置 GitHub Token 和 Gist ID。")
            return

        def worker() -> None:
            self._emit_status("🟡 正在执行云端双向同步...", "busy")
            try:
                local_recs = vault.load_local_keys()
                merged = cloud_sync.sync_all_keys(
                    local_recs,
                    token=str(cfg.get("github_token") or ""),
                    gist_id=str(cfg.get("gist_id") or ""),
                    filename=str(cfg.get("gist_filename") or "keys_db.json"),
                    log=self._emit_log,
                )
                vault.save_local_keys(merged)
                self._emit_status(f"🟢 同步成功（共 {len(merged)} 条记录）", "ok")
                self._emit_callback(self._refresh_vault_list)
                self._emit_callback(
                    lambda: messagebox.showinfo("同步成功", f"本地与云端已合并，共 {len(merged)} 条有效记录。")
                )
            except cloud_sync.CloudSyncError as exc:
                self._emit_log(f"❌ 双向同步失败: {exc}")
                self._emit_status("🔴 云端同步失败", "error")
                self._emit_callback(lambda: messagebox.showerror("同步失败", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _export_vault_json(self) -> None:
        dest = filedialog.asksaveasfilename(
            title="导出密钥备份",
            defaultextension=".json",
            initialfile=f"autoarchive_keys_backup_{time.strftime('%Y%m%d')}.json",
            filetypes=[("JSON Files", "*.json")],
        )
        if not dest:
            return
        try:
            records = vault.load_local_keys()
            with open(dest, "w", encoding="utf-8") as f:
                json.dump(records, f, indent=4, ensure_ascii=False)
            messagebox.showinfo("导出成功", f"已导出 {len(records)} 条记录至:\n{dest}")
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc))

    # ------------------------------------------------------------------
    # Settings Page Logic
    # ------------------------------------------------------------------
    def _auto_detect_7z(self) -> None:
        found = config_manager.detect_7z_path("")
        if found:
            self.set_7z_var.set(found)
            self._set_settings_feedback(f"✅ 已检测到 7-Zip: {found}", ok=True)
        else:
            self._set_settings_feedback("❌ 未检测到 7-Zip，请确认已安装或手动浏览选择 7z.exe。", ok=False)

    def _browse_7z(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 7z.exe",
            filetypes=[("Executable", "7z.exe 7z"), ("All Files", "*.*")],
        )
        if path:
            self.set_7z_var.set(path)

    def _browse_dir(self, var: ctk.StringVar) -> None:
        path = filedialog.askdirectory(title="选择目录")
        if path:
            var.set(path)

    def _toggle_token_visibility(self) -> None:
        self._token_visible = not self._token_visible
        self.set_token_entry.configure(show="" if self._token_visible else "•")
        self.btn_toggle_token.configure(text="隐藏" if self._token_visible else "显示")

    def _set_settings_feedback(self, text: str, ok: bool = True) -> None:
        color = ("#15803D", "#4ADE80") if ok else ("#B91C1C", "#F87171")
        self.settings_feedback.configure(text=text, text_color=color)

    def _collect_settings(self) -> dict[str, Any]:
        return {
            "seven_zip_path": self.set_7z_var.get().strip(),
            "github_token": self.set_token_var.get().strip(),
            "gist_id": self.set_gist_var.get().strip(),
            "gist_filename": self.set_gist_file_var.get().strip() or "keys_db.json",
            "output_dir": self.set_out_var.get().strip() or "output_archives",
            "restore_dir": self.set_restore_var.get().strip() or "restored_files",
            "compression_level": COMPRESSION_OPTIONS.get(self.comp_var.get(), 0),
            "split_size": SPLIT_OPTIONS.get(self.split_var.get(), ""),
            "theme": self.set_theme_var.get(),
        }

    def _save_settings_clicked(self) -> None:
        new_cfg = self._collect_settings()
        try:
            saved_path = config_manager.save_config(new_cfg)
            self.config_data = new_cfg
            ctk.set_appearance_mode(new_cfg["theme"])
            self._refresh_cloud_badge()
            self._set_settings_feedback(f"✅ 设置已保存至 {saved_path.name} 并立即生效。", ok=True)
        except Exception as exc:
            self._set_settings_feedback(f"❌ 保存失败: {exc}", ok=False)

    def _test_cloud_clicked(self) -> None:
        token = self.set_token_var.get().strip()
        gist_id = self.set_gist_var.get().strip()
        filename = self.set_gist_file_var.get().strip() or "keys_db.json"
        self._set_settings_feedback("⏳ 正在测试连接 GitHub Gist...", ok=True)

        def worker() -> None:
            ok, msg, _ = cloud_sync.test_connection(token=token, gist_id=gist_id, filename=filename)
            self._emit_callback(lambda: self._set_settings_feedback(("✅ " if ok else "❌ ") + msg, ok=ok))

        threading.Thread(target=worker, daemon=True).start()

    def _create_gist_clicked(self) -> None:
        token = self.set_token_var.get().strip()
        filename = self.set_gist_file_var.get().strip() or "keys_db.json"
        if not token:
            self._set_settings_feedback("❌ 请先填写 GitHub Token（勾选 gist 权限）。", ok=False)
            return
        self._set_settings_feedback("⏳ 正在创建私有 Gist...", ok=True)

        def worker() -> None:
            try:
                gist_id = cloud_sync.create_secret_gist(token=token, filename=filename)
                def on_done() -> None:
                    self.set_gist_var.set(gist_id)
                    self._save_settings_clicked()
                    self._set_settings_feedback(
                        f"✅ 已创建私有 Gist ({gist_id[:10]}…) 并自动保存配置！", ok=True
                    )
                self._emit_callback(on_done)
            except cloud_sync.CloudSyncError as exc:
                self._emit_callback(lambda: self._set_settings_feedback(f"❌ {exc}", ok=False))

        threading.Thread(target=worker, daemon=True).start()


def main() -> None:
    app = AutoArchiveApp()
    app.mainloop()


if __name__ == "__main__":
    main()
