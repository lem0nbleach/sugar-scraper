"""Tkinter desktop UI: browse the saved reels, preview covers, and download."""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageOps, ImageTk

from . import (
    __version__,
    browser,
    collect,
    download as downloader,
    firefox,
    history,
    remote,
    store,
    thumbs,
    updater,
)
from .cli import DEFAULT_USERNAME

BG = "#0E1014"
SIDEBAR_BG = "#151820"
CARD_BG = "#1B1F29"
CARD_ALT = "#222734"
LOG_BG = "#11141B"
BORDER = "#2C3241"
TEXT = "#F4F1EA"
MUTED = "#9AA3B2"
ACCENT = "#FF6B9A"
ACCENT_HOVER = "#FF87AD"
ACCENT_TEXT = "#1A1015"
SUCCESS = "#6EE7B7"
HOVER = "#2E3544"
SELECT_BG = "#4E2C3C"
ROW_ODD = "#1B1F29"
ROW_EVEN = "#171B24"
CAL_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
CAL_FILLS = {0: "#1B1F29", 1: "#2C2029", 2: "#3D2634", 3: "#512C40", 4: "#65344E"}


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"Sugar Scraper v{__version__}")
        self.root.geometry("1180x760")
        self.root.minsize(980, 680)
        self.root.configure(bg=BG)

        self.queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.busy = False
        self.rows: list[dict[str, Any]] = []
        self.username = DEFAULT_USERNAME
        self.sort_desc = True
        self.checked: set[str] = set()
        self._shown_count = 0
        self._query_active = False
        self.update_available: updater.Release | None = None
        self.update_button: tk.Button | None = None
        self.installed = updater.is_installed()
        self._thumb_cache: dict[str, ImageTk.PhotoImage] = {}
        self._thumb_selected_cache: dict[str, ImageTk.PhotoImage] = {}
        self._preview_cache: dict[str, ImageTk.PhotoImage] = {}
        self._preview_photo: ImageTk.PhotoImage | None = None
        self.auto_previews_enabled = True
        self._preview_queue: queue.Queue[tuple[dict[str, Any], bool]] = queue.Queue()
        self._preview_queued: set[str] = set()
        self._preview_inflight: set[str] = set()
        self._preview_loading: set[str] = set()
        self._preview_lock = threading.Lock()
        self._preview_worker: threading.Thread | None = None
        self._prime_after: str | None = None
        self._code_to_iid: dict[str, str] = {}
        self._painted_selection: set[str] = set()
        self.calendar_window: tk.Toplevel | None = None
        self._calendar_counts_cache: dict[date, int] = {}
        self._calendar_urls_by_day: dict[date, list[str]] = {}
        self._compacting = False

        self.font_family = self._pick_font(
            (
                "Segoe UI Variable",
                "Segoe UI",
                "SF Pro Display",
                "Helvetica Neue",
                "Inter",
                "DejaVu Sans",
            )
        )
        self.mono_family = self._pick_font(
            ("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New")
        )

        self._setup_style()
        self._small_placeholder = self._placeholder(thumbs.LIST_SIZE)
        self._preview_box = (220, 280)
        self._preview_placeholder = self._placeholder(self._preview_box)
        self._preview_photo = self._preview_placeholder
        self.search_var = tk.StringVar()

        self._build()
        self.refresh()
        self._start_preview_compaction()
        self.root.after(100, self._drain)
        if self.installed:
            self.root.after(1500, self._auto_check_updates)

    # ------------------------------------------------------------------ styling

    def _pick_font(self, candidates: tuple[str, ...]) -> str:
        available = set(tkfont.families(self.root))
        for family in candidates:
            if family in available:
                return family
        return "TkDefaultFont"

    def _setup_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(".", font=(self.font_family, 10))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD_BG)
        style.configure(
            "Reels.Treeview",
            background=CARD_BG,
            fieldbackground=CARD_BG,
            foreground=TEXT,
            rowheight=92,
            borderwidth=0,
            font=(self.font_family, 10),
        )
        style.map(
            "Reels.Treeview",
            background=[("selected", SELECT_BG)],
            foreground=[("selected", TEXT)],
        )
        style.configure(
            "Reels.Treeview.Heading",
            background=CARD_ALT,
            foreground=MUTED,
            relief="flat",
            font=(self.font_family, 9, "bold"),
            padding=(10, 9),
        )
        style.map(
            "Reels.Treeview.Heading",
            background=[("active", "#2A303D")],
        )
        style.configure(
            "Calendar.TCombobox",
            fieldbackground=CARD_ALT,
            background=CARD_ALT,
            foreground=TEXT,
            arrowcolor=TEXT,
            bordercolor=BORDER,
            lightcolor=CARD_ALT,
            darkcolor=CARD_ALT,
            padding=4,
        )
        style.map(
            "Calendar.TCombobox",
            fieldbackground=[("readonly", CARD_ALT)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", CARD_ALT)],
            selectforeground=[("readonly", TEXT)],
        )
        self.root.option_add("*TCombobox*Listbox.background", CARD_ALT)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", ACCENT_TEXT)
        style.configure(
            "Vertical.TScrollbar",
            background=CARD_ALT,
            troughcolor=CARD_BG,
            bordercolor=CARD_BG,
            arrowcolor=MUTED,
            relief="flat",
        )
        style.map(
            "Vertical.TScrollbar",
            background=[("active", "#3A4252")],
        )

    def _placeholder(self, size: tuple[int, int]) -> ImageTk.PhotoImage:
        image = Image.new("RGB", size, CARD_ALT)
        draw = ImageDraw.Draw(image)
        width, height = size
        draw.polygon(
            [
                (width * 0.43, height * 0.43),
                (width * 0.43, height * 0.57),
                (width * 0.58, height * 0.5),
            ],
            fill="#3A4252",
        )
        return ImageTk.PhotoImage(image)

    def _button(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        *,
        kind: str = "secondary",
        anchor: str = "w",
    ) -> tk.Button:
        if kind == "primary":
            normal, hover, fg, active_fg = ACCENT, ACCENT_HOVER, ACCENT_TEXT, ACCENT_TEXT
        elif kind == "ghost":
            normal, hover, fg, active_fg = str(parent.cget("bg")), CARD_ALT, MUTED, TEXT
        else:
            normal, hover, fg, active_fg = CARD_ALT, HOVER, TEXT, TEXT

        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=normal,
            fg=fg,
            activebackground=hover,
            activeforeground=active_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=14,
            pady=9,
            cursor="hand2",
            anchor=anchor,
            font=(self.font_family, 10, "bold" if kind == "primary" else "normal"),
        )
        button.bind(
            "<Enter>",
            lambda _event, widget=button, color=hover: self._hover(widget, color),
        )
        button.bind(
            "<Leave>",
            lambda _event, widget=button, color=normal: self._hover(widget, color),
        )
        return button

    @staticmethod
    def _hover(button: tk.Button, color: str) -> None:
        if str(button["state"]) != "disabled":
            button.configure(bg=color)

    @staticmethod
    def _separator(parent: tk.Misc) -> tk.Frame:
        return tk.Frame(parent, bg=BORDER, height=1)

    # --------------------------------------------------------------------- build

    def _build(self) -> None:
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        sidebar = tk.Frame(shell, bg=SIDEBAR_BG, width=236)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        main = tk.Frame(shell, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        self._build_sidebar(sidebar)
        self._build_main(main)

    def _build_sidebar(self, sidebar: tk.Frame) -> None:
        inner = tk.Frame(sidebar, bg=SIDEBAR_BG)
        inner.pack(fill="both", expand=True, padx=18, pady=20)

        brand = tk.Frame(inner, bg=SIDEBAR_BG)
        brand.pack(fill="x")
        tk.Label(
            brand,
            text="sugar",
            bg=SIDEBAR_BG,
            fg=ACCENT,
            font=(self.font_family, 20, "bold"),
        ).pack(side="left")
        tk.Label(
            brand,
            text="Scraper",
            bg=SIDEBAR_BG,
            fg=TEXT,
            font=(self.font_family, 20, "bold"),
        ).pack(side="left")
        tk.Label(
            inner,
            text="reel archive, minus the noise",
            bg=SIDEBAR_BG,
            fg=MUTED,
            font=(self.font_family, 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        profile = tk.Frame(
            inner,
            bg=CARD_ALT,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        profile.pack(fill="x", pady=(20, 18))
        tk.Label(
            profile,
            text="●",
            bg=CARD_ALT,
            fg=SUCCESS,
            font=(self.font_family, 9),
        ).pack(side="left", padx=(10, 6), pady=8)
        tk.Label(
            profile,
            text="@",
            bg=CARD_ALT,
            fg=MUTED,
            font=(self.font_family, 10, "bold"),
        ).pack(side="left", pady=8)
        self.username_var = tk.StringVar(value=self.username)
        self.profile_entry = tk.Entry(
            profile,
            textvariable=self.username_var,
            bg=CARD_ALT,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=14,
            font=(self.font_family, 10, "bold"),
        )
        self.profile_entry.pack(side="left", fill="x", expand=True, pady=8)
        self.profile_entry.bind("<Return>", self._on_username_submit)
        self.profile_entry.bind("<KP_Enter>", self._on_username_submit)
        self.profile_load_button = self._button(
            profile,
            "Load",
            self._on_username_submit,
            kind="ghost",
            anchor="center",
        )
        self.profile_load_button.configure(
            padx=6, pady=2, font=(self.font_family, 8, "bold")
        )
        self.profile_load_button.pack(side="right", padx=(4, 6), pady=6)

        self._separator(inner).pack(fill="x", pady=(0, 14))
        tk.Label(
            inner,
            text="ACTIONS",
            bg=SIDEBAR_BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self.sync_button = self._button(
            inner,
            "Sync new reels",
            self.on_sync,
            kind="primary",
        )
        self.sync_button.pack(fill="x", pady=(0, 6))

        self.login_button = self._button(
            inner,
            "Login / refresh session",
            self.on_login,
        )
        self.login_button.pack(fill="x", pady=(0, 6))

        self.fetch_previews_button = self._button(
            inner,
            "Fetch previews",
            self.on_fetch_previews,
        )
        self.fetch_previews_button.pack(fill="x", pady=(0, 6))

        self.calendar_button = self._button(
            inner,
            "Posting calendar",
            self.open_calendar,
        )
        self.calendar_button.pack(fill="x", pady=(0, 6))

        self.open_downloads_button = self._button(
            inner,
            "Open downloads",
            self.open_downloads,
        )
        self.open_downloads_button.pack(fill="x", pady=(0, 6))

        tk.Frame(inner, bg=SIDEBAR_BG).pack(fill="both", expand=True)

        if self.installed:
            self.update_button = self._button(
                inner,
                "Check for updates",
                self.on_check_updates,
            )
            self.update_button.pack(fill="x", pady=(0, 8))

        tk.Label(
            inner,
            text=f"v{__version__}",
            bg=SIDEBAR_BG,
            fg="#687080",
            font=(self.font_family, 8),
            anchor="w",
        ).pack(fill="x")

    def _build_main(self, main: tk.Frame) -> None:
        header = tk.Frame(main, bg=BG)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 12))
        header.grid_columnconfigure(0, weight=1)

        title_block = tk.Frame(header, bg=BG)
        title_block.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_block,
            text="Reels",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 24, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.status_label = tk.Label(
            title_block,
            text="",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 10),
            anchor="w",
        )
        self.status_label.pack(anchor="w", pady=(1, 0))

        right = tk.Frame(header, bg=BG)
        right.grid(row=0, column=1, sticky="e")

        search = tk.Frame(
            right,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        search.pack(side="left", pady=(4, 0))
        tk.Label(
            search,
            text="Search",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 9),
        ).pack(side="left", padx=(10, 4))
        self.search_entry = tk.Entry(
            search,
            textvariable=self.search_var,
            bg=CARD_BG,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            width=22,
            font=(self.font_family, 10),
        )
        self.search_entry.pack(side="left", padx=(0, 10), pady=7)
        self.search_var.trace_add("write", lambda *_args: self._on_search())

        self.refresh_button = self._button(
            right,
            "Refresh",
            self.refresh,
            kind="ghost",
            anchor="center",
        )
        self.refresh_button.pack(side="left", padx=(10, 0), pady=(4, 0))

        content = tk.Frame(main, bg=BG)
        content.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 10))
        content.grid_columnconfigure(0, weight=1)
        content.grid_columnconfigure(1, minsize=310)
        content.grid_rowconfigure(0, weight=1)

        self._build_list_card(content)
        self._build_preview_card(content)
        self._build_log(main)

    def _build_list_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        top = tk.Frame(card, bg=CARD_BG)
        top.pack(fill="x", padx=16, pady=(12, 9))
        tk.Label(
            top,
            text="SORT",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
        ).pack(side="left", padx=(0, 6))
        self.sort_button = self._button(
            top,
            "Newest first",
            self.toggle_sort,
            kind="ghost",
            anchor="center",
        )
        self.sort_button.configure(padx=8, pady=2, font=(self.font_family, 8, "bold"))
        self.sort_button.pack(side="left")

        self.list_hint = tk.Label(
            top,
            text="",
            bg=CARD_BG,
            fg="#687080",
            font=(self.font_family, 8),
        )
        self.list_hint.pack(side="right", padx=(8, 0))

        self.clear_selection_button = self._button(
            top,
            "Clear",
            self.clear_selection,
            kind="ghost",
            anchor="center",
        )
        self.clear_selection_button.configure(
            padx=8, pady=2, font=(self.font_family, 8, "bold")
        )
        self.clear_selection_button.pack(side="right", padx=(4, 0))

        self.select_all_button = self._button(
            top,
            "Select all",
            self.select_all,
            kind="ghost",
            anchor="center",
        )
        self.select_all_button.configure(
            padx=8, pady=2, font=(self.font_family, 8, "bold")
        )
        self.select_all_button.pack(side="right")

        self._separator(card).pack(fill="x")

        tree_frame = tk.Frame(card, bg=CARD_BG)
        tree_frame.pack(fill="both", expand=True, padx=1, pady=(1, 1))

        self.tree = ttk.Treeview(
            tree_frame,
            columns=("sel", "posted", "url", "copy"),
            show="tree headings",
            selectmode="extended",
            style="Reels.Treeview",
        )
        self.tree.heading("#0", text="")
        self.tree.column("#0", width=82, minwidth=82, stretch=False, anchor="center")
        self.tree.heading("sel", text="")
        self.tree.column("sel", width=42, minwidth=42, stretch=False, anchor="center")
        self.tree.heading("posted", text="POSTED (UTC)")
        self.tree.column("posted", width=165, stretch=False, anchor="w")
        self.tree.heading("url", text="LINK")
        self.tree.column("url", anchor="w", stretch=True)
        self.tree.heading("copy", text="COPY")
        self.tree.column("copy", width=64, minwidth=64, stretch=False, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("odd", background=ROW_ODD)
        self.tree.tag_configure("even", background=ROW_EVEN)

        scrollbar = ttk.Scrollbar(
            tree_frame,
            orient="vertical",
            command=self._scroll_tree,
            style="Vertical.TScrollbar",
        )
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_space)
        self.tree.bind("<Double-1>", self.on_double_click)
        self.tree.bind("<Control-c>", self._copy_selected_url)
        self.tree.bind("<Control-C>", self._copy_selected_url)
        self.tree.bind("<Button-3>", self._on_tree_context)
        self.tree.bind("<Button-2>", self._on_tree_context)
        self.tree.bind("<MouseWheel>", self._on_tree_scroll, add="+")
        self.tree.bind("<Button-4>", self._on_tree_scroll, add="+")
        self.tree.bind("<Button-5>", self._on_tree_scroll, add="+")
        self.tree.bind("<KeyRelease>", self._on_tree_scroll, add="+")
        self.tree.bind("<Configure>", self._on_tree_scroll, add="+")

        self._context_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=CARD_ALT,
            fg=TEXT,
            activebackground=HOVER,
            activeforeground=TEXT,
            bd=0,
        )
        self._context_menu.add_command(label="Copy link", command=self._copy_selected_url)
        self._context_menu.add_command(label="Download video", command=self.on_download)
        self._context_menu.add_command(label="Download audio", command=self.on_download_audio)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Open on Instagram", command=self.on_open_reel)

        self.empty_label = tk.Label(
            tree_frame,
            text="",
            bg=CARD_BG,
            fg=MUTED,
            justify="center",
            font=(self.font_family, 11),
        )

    def _build_preview_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.grid(row=0, column=1, sticky="nsew")

        inner = tk.Frame(card, bg=CARD_BG)
        inner.pack(fill="both", expand=True, padx=18, pady=16)

        tk.Label(
            inner,
            text="PREVIEW",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
            anchor="w",
        ).pack(fill="x")

        self.preview_image_label = tk.Label(
            inner,
            bg=CARD_ALT,
            bd=0,
            image=self._preview_placeholder,
        )
        self.preview_image_label.pack(pady=(10, 14))

        self.preview_date = tk.Label(
            inner,
            text="No reel selected",
            bg=CARD_BG,
            fg=TEXT,
            font=(self.font_family, 13, "bold"),
            justify="left",
            anchor="w",
            wraplength=260,
        )
        self.preview_date.pack(fill="x")

        self.preview_note = tk.Label(
            inner,
            text="Select a reel to see its cover image.",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 9),
            justify="left",
            anchor="w",
            wraplength=260,
        )
        self.preview_note.pack(fill="x", pady=(4, 8))

        self.preview_url = tk.Label(
            inner,
            text="",
            bg=CARD_BG,
            fg="#687080",
            font=(self.font_family, 8),
            justify="left",
            anchor="w",
            wraplength=260,
        )
        self.preview_url.pack(fill="x")

        buttons = tk.Frame(inner, bg=CARD_BG)
        buttons.pack(fill="x", pady=(14, 0))

        self.download_button = self._button(
            buttons,
            "Download selected",
            self.on_download,
            kind="primary",
            anchor="center",
        )
        self.download_button.pack(fill="x", pady=(0, 6))
        self.download_button.configure(state="disabled")

        self.download_audio_button = self._button(
            buttons,
            "Download audio",
            self.on_download_audio,
            anchor="center",
        )
        self.download_audio_button.pack(fill="x", pady=(0, 6))
        self.download_audio_button.configure(state="disabled")

        self.preview_fetch_button = self._button(
            buttons,
            "Fetch preview",
            self.on_fetch_selected_preview,
            anchor="center",
        )
        self.preview_fetch_button.pack(fill="x", pady=(0, 6))
        self.preview_fetch_button.configure(state="disabled")

        self.copy_button = self._button(
            buttons,
            "Copy link",
            self._copy_selected_url,
            kind="ghost",
            anchor="center",
        )
        self.copy_button.pack(fill="x", pady=(0, 6))
        self.copy_button.configure(state="disabled")

        self.open_button = self._button(
            buttons,
            "Open on Instagram",
            self.on_open_reel,
            kind="ghost",
            anchor="center",
        )
        self.open_button.pack(fill="x")
        self.open_button.configure(state="disabled")

        inner.bind("<Configure>", self._on_preview_resize)

    def _build_log(self, main: tk.Frame) -> None:
        card = tk.Frame(
            main,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 18))

        head = tk.Frame(card, bg=CARD_BG)
        head.pack(fill="x", padx=16, pady=(10, 6))
        tk.Label(
            head,
            text="ACTIVITY",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
        ).pack(side="left")
        clear = self._button(
            head,
            "Clear",
            self.clear_log,
            kind="ghost",
            anchor="center",
        )
        clear.configure(padx=8, pady=2, font=(self.font_family, 8))
        clear.pack(side="right")

        self._separator(card).pack(fill="x")
        self.log = tk.Text(
            card,
            height=5,
            bg=LOG_BG,
            fg=MUTED,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            padx=14,
            pady=8,
            wrap="word",
            state="disabled",
            font=(self.mono_family, 9),
        )
        self.log.pack(fill="x", padx=1, pady=(1, 1))

    # --------------------------------------------------------------------- data

    def refresh(self) -> None:
        self._thumb_cache.clear()
        self._thumb_selected_cache.clear()
        self._preview_cache.clear()
        payload = store.load(self.username)
        if not payload:
            self.rows = []
            self.checked.clear()
            self.username_var.set(self.username)
            self._render_rows()
            self._update_preview()
            self.log_line(
                f"No reels saved for @{self.username} yet. "
                "Use Sync to pull them."
            )
            self._refresh_calendar_if_open()
            return

        self.username = str(payload.get("username") or self.username)
        self.username_var.set(self.username)
        self.rows = payload.get("reels", [])
        valid = {str(record.get("shortcode") or "") for record in self.rows}
        valid.discard("")
        self.checked &= valid
        self._render_rows()
        self._update_preview()
        self._refresh_calendar_if_open()

    @staticmethod
    def _normalize_handle(raw: str) -> str:
        value = (raw or "").strip()
        if not value:
            return ""
        value = re.sub(
            r"^https?://(?:www\.)?instagram\.com/", "", value, flags=re.IGNORECASE
        )
        value = value.split("?", 1)[0]
        value = value.strip("/")
        if "/" in value:
            value = value.split("/", 1)[0]
        return value.lstrip("@").strip()

    def _apply_username(self) -> bool:
        """Read the handle field and switch the active account if it changed."""
        handle = self._normalize_handle(self.username_var.get())
        if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", handle):
            self.username_var.set(self.username)
            self.log_line(
                "Enter an Instagram handle like @angelina.zhq "
                "(or paste the profile URL)."
            )
            return False
        changed = handle.lower() != self.username.lower()
        self.username = handle
        self.username_var.set(handle)
        if changed:
            self.checked.clear()
            self.log_line(f"Switched to @{handle}.")
        return True

    def _on_username_submit(self, _event: tk.Event | None = None) -> str | None:
        if self.busy:
            return "break"
        if self._apply_username():
            self.refresh()
        return "break"

    def _on_search(self) -> None:
        self._render_rows()
        self._update_preview()

    def toggle_sort(self) -> None:
        self.sort_desc = not self.sort_desc
        self.sort_button.configure(
            text="Newest first" if self.sort_desc else "Oldest first"
        )
        self._render_rows()
        self._update_preview()

    def _ordered_rows(self) -> list[tuple[int, dict[str, Any]]]:
        indexed = list(enumerate(self.rows))
        dated = [
            (index, record)
            for index, record in indexed
            if isinstance(record.get("taken_at"), (int, float))
        ]
        undated = [
            (index, record)
            for index, record in indexed
            if not isinstance(record.get("taken_at"), (int, float))
        ]
        dated.sort(
            key=lambda item: float(item[1]["taken_at"]),
            reverse=self.sort_desc,
        )
        return dated + undated

    def _on_select(self, _event: tk.Event | None = None) -> None:
        self._sync_selection_images()
        self._update_preview()
        self._queue_selected_preview()

    def _record_for_iid(self, iid: str) -> dict[str, Any] | None:
        try:
            return self.rows[int(iid)]
        except (IndexError, ValueError):
            return None

    def _sync_selection_images(self) -> None:
        selection = set(self.tree.selection())
        previous = self._painted_selection
        for iid in previous - selection:
            record = self._record_for_iid(iid)
            if record is not None and self.tree.exists(iid):
                self.tree.item(iid, image=self._thumb_for(record))
        for iid in selection - previous:
            record = self._record_for_iid(iid)
            if record is not None and self.tree.exists(iid):
                self.tree.item(iid, image=self._selected_thumb(record))
        self._painted_selection = selection

    def _selected_thumb(self, record: dict[str, Any]) -> ImageTk.PhotoImage:
        code = str(record.get("shortcode") or "")
        cached = self._thumb_selected_cache.get(code)
        if cached is not None:
            return cached
        base = self._thumb_for(record)
        photo = base
        try:
            width, height = base.width(), base.height()
            composite = tk.PhotoImage(width=width, height=height)
            composite.tk.call(composite.name, "copy", str(base), "-to", 0, 0)
            composite.put(ACCENT, to=(0, 0, 4, height))
            photo = composite
        except tk.TclError:
            photo = base
        self._thumb_selected_cache[code] = photo
        return photo

    def _copy_selected_url(self, _event: tk.Event | None = None) -> str | None:
        urls: list[str] = []
        for iid in self.tree.selection():
            record = self._record_for_iid(iid)
            if record is not None and record.get("url"):
                urls.append(str(record["url"]))
        if not urls:
            return None
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(urls))
            self.root.update_idletasks()
        except tk.TclError:
            return None
        if len(urls) == 1:
            self.log_line(f"Copied link: {urls[0]}")
        else:
            self.log_line(f"Copied {len(urls)} links.")
        return "break"

    def _on_tree_context(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()

    def _check_mark(self, code: str) -> str:
        return "☑" if code and code in self.checked else "☐"

    def _on_tree_click(self, event: tk.Event) -> str | None:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        column = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not iid:
            return None
        if column == "#1":
            self._toggle_checked_iid(iid)
            return "break"
        if column == "#4":
            self._copy_iid_url(iid)
            return "break"
        return None

    def _copy_iid_url(self, iid: str) -> None:
        record = self._record_for_iid(iid)
        url = str(record.get("url") or "") if record else ""
        if not url:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update_idletasks()
        except tk.TclError:
            return
        self.log_line(f"Copied link: {url}")

    def _on_space(self, _event: tk.Event) -> str | None:
        iid = self.tree.focus()
        if not iid:
            return None
        self._toggle_checked_iid(iid)
        return "break"

    def _toggle_checked_iid(self, iid: str) -> None:
        try:
            record = self.rows[int(iid)]
        except (IndexError, ValueError):
            return
        code = str(record.get("shortcode") or "")
        if not code:
            return
        if code in self.checked:
            self.checked.discard(code)
        else:
            self.checked.add(code)
        values = list(self.tree.item(iid, "values"))
        if values:
            values[0] = self._check_mark(code)
            self.tree.item(iid, values=values)
        self._update_selection_status()
        self._update_action_states()

    def select_all(self) -> None:
        for iid in self.tree.get_children():
            try:
                record = self.rows[int(iid)]
            except (IndexError, ValueError):
                continue
            code = str(record.get("shortcode") or "")
            if not code:
                continue
            self.checked.add(code)
            values = list(self.tree.item(iid, "values"))
            if values:
                values[0] = self._check_mark(code)
                self.tree.item(iid, values=values)
        self._update_selection_status()
        self._update_action_states()

    def clear_selection(self) -> None:
        self.checked.clear()
        for iid in self.tree.get_children():
            values = list(self.tree.item(iid, "values"))
            if values:
                values[0] = self._check_mark("")
                self.tree.item(iid, values=values)
        existing = self.tree.selection()
        if existing:
            self.tree.selection_remove(*existing)
        self._update_selection_status()
        self._update_action_states()
        self._update_preview()

    def _render_rows(self) -> None:
        selected_code = ""
        selection = self.tree.selection()
        if selection:
            try:
                selected_code = str(self.rows[int(selection[0])].get("shortcode") or "")
            except (IndexError, ValueError):
                selected_code = ""

        self.tree.delete(*self.tree.get_children())
        self._code_to_iid = {}
        self._painted_selection = set()
        query = self.search_var.get().strip().lower()
        shown = 0
        for index, record in self._ordered_rows():
            haystack = " ".join(
                str(record.get(key) or "")
                for key in ("url", "posted_at", "shortcode")
            ).lower()
            if query and query not in haystack:
                continue
            tag = "odd" if shown % 2 == 0 else "even"
            iid = str(index)
            code = str(record.get("shortcode") or "")
            self.tree.insert(
                "",
                "end",
                iid=iid,
                image=self._thumb_for(record),
                values=(
                    self._check_mark(code),
                    self._history_mark(record) + self._format_posted(record),
                    record.get("url", ""),
                    "Copy",
                ),
                tags=(tag,),
            )
            if code:
                self._code_to_iid[code] = iid
            shown += 1

        if selected_code:
            for iid in self.tree.get_children():
                try:
                    record = self.rows[int(iid)]
                except (IndexError, ValueError):
                    continue
                if str(record.get("shortcode") or "") == selected_code:
                    self.tree.selection_set(iid)
                    self.tree.focus(iid)
                    self.tree.see(iid)
                    break
        else:
            existing = self.tree.selection()
            if existing:
                self.tree.selection_remove(*existing)

        self._sync_selection_images()

        if shown == 0:
            self.empty_label.config(
                text=(
                    "No reels match your search."
                    if self.rows
                    else "No reels yet.\nUse Sync to build the archive."
                )
            )
            self.empty_label.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty_label.place_forget()

        self._shown_count = shown
        self._query_active = bool(query)
        if query:
            self.list_hint.config(text=f"{shown} shown")
        else:
            self.list_hint.config(text="")
        self._update_selection_status()
        self._update_action_states()
        self._schedule_visible_previews()

    @staticmethod
    def _format_posted(record: dict[str, Any]) -> str:
        posted = record.get("posted_at")
        if not posted:
            return "Unknown date"
        value = str(posted).replace("T", " ").replace("Z", "")[:16]
        return f"~{value}" if record.get("estimated") else value

    def _thumb_for(self, record: dict[str, Any]) -> ImageTk.PhotoImage:
        code = str(record.get("shortcode") or "")
        cached = self._thumb_cache.get(code)
        if cached is not None:
            return cached

        photo = self._small_placeholder
        try:
            thumbs.ensure_small(code)
            path = thumbs.list_path(code)
            if path.is_file():
                with Image.open(path) as image:
                    photo = ImageTk.PhotoImage(image.convert("RGB"))
        except Exception:
            photo = self._small_placeholder
        self._thumb_cache[code] = photo
        return photo

    def _preview_for(self, record: dict[str, Any]) -> ImageTk.PhotoImage:
        code = str(record.get("shortcode") or "")
        cached = self._preview_cache.get(code)
        if cached is not None:
            return cached

        photo = self._preview_placeholder
        try:
            path = thumbs.preview_path(code)
            if path.is_file():
                canvas = Image.new("RGB", self._preview_box, CARD_ALT)
                with Image.open(path) as image:
                    image = ImageOps.exif_transpose(image).convert("RGB")
                    image.thumbnail(self._preview_box, Image.Resampling.LANCZOS)
                    x = (canvas.width - image.width) // 2
                    y = (canvas.height - image.height) // 2
                    canvas.paste(image, (x, y))
                photo = ImageTk.PhotoImage(canvas)
        except Exception:
            photo = self._preview_placeholder
        self._preview_cache[code] = photo
        return photo

    def _on_preview_resize(self, event: tk.Event) -> None:
        width = max(120, min(thumbs.PREVIEW_BOX[0], event.width - 36))
        height = max(140, min(thumbs.PREVIEW_BOX[1], event.height - 260))
        box = (int(width), int(height))
        if abs(box[0] - self._preview_box[0]) < 8 and abs(box[1] - self._preview_box[1]) < 8:
            return
        self._preview_box = box
        self._preview_placeholder = self._placeholder(box)
        self._preview_cache.clear()
        self._update_preview()

    def _update_preview(self) -> None:
        selection = self.tree.selection()
        if not selection:
            self._preview_photo = self._preview_placeholder
            self.preview_image_label.configure(image=self._preview_photo)
            self.preview_date.config(text="No reel selected")
            self.preview_note.config(text="Select a reel to see its cover image.")
            self.preview_url.config(text="")
            self.preview_fetch_button.configure(text="Fetch preview")
            self._update_action_states()
            return

        record = self.rows[int(selection[0])]
        code = str(record.get("shortcode") or "")
        self._preview_photo = self._preview_for(record)
        self.preview_image_label.configure(image=self._preview_photo)
        self.preview_date.config(text=self._format_posted(record))
        self.preview_url.config(text=str(record.get("url") or ""))
        has_preview = thumbs.has(code)
        loading = code in self._preview_loading
        if len(selection) > 1:
            note = f"{len(selection)} selected; showing the first."
        elif loading:
            note = "Loading cover image..."
        elif has_preview:
            note = "Compressed cover image from Instagram."
        else:
            note = "No cover saved yet. Use Fetch previews."
        self.preview_note.config(text=note)
        if loading:
            button_text = "Loading..."
        elif has_preview:
            button_text = "Preview saved"
        else:
            button_text = "Fetch preview"
        self.preview_fetch_button.configure(text=button_text)
        self._update_action_states()

    def _selected_record(self) -> dict[str, Any] | None:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return self.rows[int(selection[0])]
        except (IndexError, ValueError):
            return None

    # ------------------------------------------------------------------ calendar

    def open_calendar(self) -> None:
        window = self.calendar_window
        if window is not None and window.winfo_exists():
            window.lift()
            self._populate_calendar()
            return

        window = tk.Toplevel(self.root)
        window.title("Sugar Scraper · Posting calendar")
        window.configure(bg=BG)
        window.geometry("740x720")
        window.minsize(560, 420)
        self.calendar_window = window

        header = tk.Frame(window, bg=BG)
        header.pack(fill="x", padx=18, pady=(16, 4))
        tk.Label(
            header,
            text="Posting calendar",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 18, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.calendar_summary = tk.Label(
            header,
            text="",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 10),
            anchor="w",
            justify="left",
        )
        self.calendar_summary.pack(anchor="w", pady=(2, 0))

        controls = tk.Frame(header, bg=BG)
        controls.pack(anchor="w", pady=(8, 0))
        tk.Label(
            controls,
            text="YEAR",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
        ).pack(side="left", padx=(0, 6))
        self.calendar_year_var = tk.StringVar()
        self.calendar_year_box = ttk.Combobox(
            controls,
            textvariable=self.calendar_year_var,
            state="readonly",
            width=10,
            values=[],
            font=(self.font_family, 9),
            style="Calendar.TCombobox",
        )
        self.calendar_year_box.pack(side="left")
        self.calendar_year_box.bind("<<ComboboxSelected>>", self._on_calendar_year)

        body = tk.Frame(window, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(8, 4))
        self.calendar_canvas = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(
            body,
            orient="vertical",
            command=self.calendar_canvas.yview,
            style="Vertical.TScrollbar",
        )
        self.calendar_canvas.configure(yscrollcommand=scrollbar.set)
        self.calendar_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.calendar_canvas.bind("<MouseWheel>", self._on_calendar_scroll)
        self.calendar_canvas.bind("<Button-4>", self._on_calendar_scroll)
        self.calendar_canvas.bind("<Button-5>", self._on_calendar_scroll)
        self.calendar_canvas.bind("<Motion>", self._on_calendar_motion)
        self.calendar_canvas.bind("<Button-1>", self._on_calendar_click)

        self.calendar_status = tk.Label(
            window,
            text="Hover a date for details. Click a date to copy its links.",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 9),
            anchor="w",
        )
        self.calendar_status.pack(fill="x", padx=18, pady=(0, 12))

        if sys.platform == "win32":
            _enable_dark_title_bar(window)  # type: ignore[arg-type]
        self._populate_calendar()

    def _populate_calendar(self) -> None:
        canvas = getattr(self, "calendar_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        canvas.delete("all")
        counts = self._calendar_counts()
        self._calendar_counts_cache = counts
        urls_by_day: dict[date, list[str]] = {}
        for record in self.rows:
            day = self._reel_date(record)
            url = record.get("url")
            if day is not None and url:
                urls_by_day.setdefault(day, []).append(str(url))
        self._calendar_urls_by_day = urls_by_day

        if not counts:
            self.calendar_summary.config(text=f"@{self.username} · no dated reels yet")
            self.calendar_status.config(text="Sync reels to see their post dates.")
            canvas.configure(scrollregion=(0, 0, 0, 0))
            return

        days = sorted(counts)
        first, last = days[0], days[-1]
        years = ["All years"] + [str(year) for year in sorted({d.year for d in counts}, reverse=True)]
        try:
            self.calendar_year_box.configure(values=years)
            if self.calendar_year_var.get() not in years:
                self.calendar_year_var.set(str(last.year))
        except tk.TclError:
            pass
        busiest = max(counts.values())
        busiest_day = max(counts, key=lambda day: (counts[day], day))
        self.calendar_summary.config(
            text=(
                f"@{self.username} · {len(self.rows)} reels · {len(counts)} active days · "
                f"busiest {busiest} on {busiest_day.strftime('%b %d, %Y')} (UTC)"
            )
        )
        if not str(self.calendar_status.cget("text")).startswith("Copied"):
            self.calendar_status.config(
                text="Hover a date for details. Click a date to copy its links."
            )

        months = self._month_starts(first, last)
        selected = self.calendar_year_var.get() if hasattr(self, "calendar_year_var") else ""
        if selected and selected != "All years":
            try:
                year = int(selected)
            except ValueError:
                year = None
            if year is not None:
                months = [date(year, month, 1) for month in range(12, 0, -1)]
        cell = 32
        gap = 4
        pad = 10
        month_w = 7 * (cell + gap) + 28
        month_h = 28 + 20 + 6 * (cell + gap) + 14
        columns = 2
        rows = (len(months) + columns - 1) // columns
        total_w = columns * month_w + (columns + 1) * pad
        total_h = rows * month_h + (rows + 1) * pad
        canvas.configure(scrollregion=(0, 0, total_w, total_h))
        for index, month in enumerate(months):
            column = index % columns
            row = index // columns
            ox = pad + column * (month_w + pad)
            oy = pad + row * (month_h + pad)
            self._draw_calendar_month(canvas, month, counts, ox, oy, cell, gap)

    def _draw_calendar_month(
        self,
        canvas: tk.Canvas,
        month: date,
        counts: dict[date, int],
        ox: int,
        oy: int,
        cell: int,
        gap: int,
    ) -> None:
        canvas.create_text(
            ox + 14,
            oy + 14,
            text=month.strftime("%B %Y"),
            anchor="w",
            fill=TEXT,
            font=(self.font_family, 11, "bold"),
        )
        for index, name in enumerate(CAL_DAYS):
            x = ox + 14 + index * (cell + gap) + cell / 2
            canvas.create_text(
                x,
                oy + 34,
                text=name,
                fill=MUTED,
                font=(self.font_family, 7, "bold"),
            )

        offset = month.weekday()
        days_in_month = monthrange(month.year, month.month)[1]
        today = datetime.now(timezone.utc).date()
        for day_number in range(1, days_in_month + 1):
            slot = offset + day_number - 1
            column = slot % 7
            row = slot // 7
            x = ox + 14 + column * (cell + gap)
            y = oy + 48 + row * (cell + gap)
            current = date(month.year, month.month, day_number)
            count = counts.get(current, 0)
            fill = CAL_FILLS.get(min(count, 4), CAL_FILLS[0])
            outline = ACCENT if current == today else ""
            tag = f"d:{current.isoformat()}"
            canvas.create_rectangle(
                x,
                y,
                x + cell,
                y + cell,
                fill=fill,
                outline=outline,
                width=1,
                tags=(tag,),
            )
            canvas.create_text(
                x + cell / 2,
                y + 10,
                text=str(day_number),
                fill=TEXT if count else MUTED,
                font=(self.font_family, 8),
                tags=(tag,),
            )
            if count:
                dots = min(count, 4)
                spacing = 4.5
                radius = 1.8
                total = (dots - 1) * spacing
                start = x + cell / 2 - total / 2
                dot_y = y + cell - 7
                for dot in range(dots):
                    cx = start + dot * spacing
                    canvas.create_oval(
                        cx - radius,
                        dot_y - radius,
                        cx + radius,
                        dot_y + radius,
                        fill=ACCENT,
                        outline="",
                        tags=(tag,),
                    )

    def _calendar_counts(self) -> dict[date, int]:
        counts: dict[date, int] = {}
        for record in self.rows:
            day = self._reel_date(record)
            if day is not None:
                counts[day] = counts.get(day, 0) + 1
        return counts

    @staticmethod
    def _reel_date(record: dict[str, Any]) -> date | None:
        posted = record.get("posted_at")
        if isinstance(posted, str) and len(posted) >= 10:
            try:
                return date.fromisoformat(posted[:10])
            except ValueError:
                pass
        taken = record.get("taken_at")
        if isinstance(taken, int):
            try:
                return datetime.fromtimestamp(taken, timezone.utc).date()
            except (OverflowError, OSError, ValueError):
                return None
        return None

    @staticmethod
    def _month_starts(first: date, last: date) -> list[date]:
        months: list[date] = []
        year, month = last.year, last.month
        while (year, month) >= (first.year, first.month):
            months.append(date(year, month, 1))
            month -= 1
            if month == 0:
                month = 12
                year -= 1
        return months

    def _calendar_day_at(self, event: tk.Event) -> date | None:
        canvas = self.calendar_canvas
        items = canvas.find_closest(canvas.canvasx(event.x), canvas.canvasy(event.y))
        if not items:
            return None
        for tag in canvas.gettags(items[0]):
            if tag.startswith("d:"):
                try:
                    return date.fromisoformat(tag[2:])
                except ValueError:
                    return None
        return None

    def _on_calendar_motion(self, event: tk.Event) -> None:
        day = self._calendar_day_at(event)
        if day is None:
            self.calendar_status.config(
                text="Hover a date for details. Click a date to copy its links."
            )
            return
        count = self._calendar_counts_cache.get(day, 0)
        if count:
            self.calendar_status.config(
                text=(
                    f"{day.strftime('%b %d, %Y')} (UTC) · {count} reel(s) · "
                    "click to copy"
                )
            )
        else:
            self.calendar_status.config(
                text=f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
            )

    def _on_calendar_click(self, event: tk.Event) -> None:
        day = self._calendar_day_at(event)
        if day is None:
            return
        urls = self._calendar_urls_by_day.get(day, [])
        if not urls:
            self.calendar_status.config(
                text=f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
            )
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(urls))
            self.root.update_idletasks()
        except tk.TclError:
            return
        self.calendar_status.config(
            text=f"Copied {len(urls)} link(s) from {day.strftime('%b %d, %Y')}."
        )
        self.log_line(f"Copied {len(urls)} link(s) from {day.isoformat()}.")

    def _on_calendar_year(self, _event: tk.Event | None = None) -> None:
        self._populate_calendar()

    def _on_calendar_scroll(self, event: tk.Event) -> None:
        number = getattr(event, "num", None)
        if number == 4:
            delta = -1
        elif number == 5:
            delta = 1
        else:
            delta = -1 if getattr(event, "delta", 0) > 0 else 1
        self.calendar_canvas.yview_scroll(delta, "units")

    def _refresh_calendar_if_open(self) -> None:
        window = self.calendar_window
        if window is not None and window.winfo_exists():
            self._populate_calendar()

    def _update_selection_status(self) -> None:
        if self._query_active:
            text = f"{self._shown_count} of {len(self.rows)} reels"
        else:
            text = f"{len(self.rows)} reels"
        if self.checked:
            text += f" · {len(self.checked)} checked"
        self.status_label.config(text=text)
        self.download_button.configure(
            text=(
                f"Download checked ({len(self.checked)})"
                if self.checked
                else "Download selected"
            )
        )
        self.download_audio_button.configure(
            text=(
                f"Download audio ({len(self.checked)})"
                if self.checked
                else "Download audio"
            )
        )

    def _update_action_states(self) -> None:
        if self.busy:
            return
        selection = self.tree.selection()
        has_selection = bool(selection)
        has_targets = has_selection or bool(self.checked)
        target_state = "normal" if has_targets else "disabled"
        self.download_button.configure(state=target_state)
        self.download_audio_button.configure(state=target_state)
        self.copy_button.configure(state="normal" if has_selection else "disabled")
        self.open_button.configure(state="normal" if has_selection else "disabled")

        selected_has_preview = False
        selected_loading = False
        record = self._selected_record()
        if record is not None:
            code = str(record.get("shortcode") or "")
            selected_has_preview = thumbs.has(code)
            selected_loading = code in self._preview_loading
        self.preview_fetch_button.configure(
            state=(
                "disabled"
                if selected_has_preview or selected_loading or not has_selection
                else "normal"
            )
        )

    def _schedule_visible_previews(self, delay: int = 600) -> None:
        if self._prime_after is not None:
            try:
                self.root.after_cancel(self._prime_after)
            except tk.TclError:
                pass
        self._prime_after = self.root.after(delay, self._prime_visible_previews)

    def _prime_visible_previews(self) -> None:
        self._prime_after = None
        if not self.auto_previews_enabled or self.busy or self._compacting:
            return
        for record in self._visible_preview_records():
            self._queue_preview(record)

    def _visible_preview_records(self, limit: int = 24) -> list[dict[str, Any]]:
        visible: list[dict[str, Any]] = []
        for iid in self.tree.get_children():
            try:
                box = self.tree.bbox(iid)
            except tk.TclError:
                box = ()
            if not box:
                continue
            try:
                record = self.rows[int(iid)]
            except (IndexError, ValueError):
                continue
            visible.append(record)
            if len(visible) >= limit:
                break
        return visible

    def _on_tree_scroll(self, _event: tk.Event | None = None) -> None:
        self._schedule_visible_previews(300)

    def _scroll_tree(self, *args: Any) -> None:
        self.tree.yview(*args)
        self._on_tree_scroll()

    def _queue_selected_preview(self) -> None:
        record = self._selected_record()
        if record is not None:
            self._queue_preview(record)

    def _queue_preview(self, record: dict[str, Any], *, force: bool = False) -> None:
        if not self.auto_previews_enabled or self.busy or self._compacting:
            return
        code = record.get("shortcode")
        if not isinstance(code, str) or not code:
            return
        if thumbs.has(code):
            return
        if not force and not thumbs.should_retry(code):
            return

        with self._preview_lock:
            if code in self._preview_queued or code in self._preview_inflight:
                return
            if self._preview_queue.qsize() >= 50:
                return
            self._preview_queued.add(code)
            self._preview_loading.add(code)
            self._preview_queue.put((record, force))
            if self._preview_worker is None or not self._preview_worker.is_alive():
                self._preview_worker = threading.Thread(
                    target=self._auto_preview_worker,
                    daemon=True,
                )
                self._preview_worker.start()

        selected = self._selected_record()
        if selected is not None and str(selected.get("shortcode") or "") == code:
            self._update_preview()

    def _auto_preview_worker(self) -> None:
        try:
            cookie = self._cookie_file()
        except Exception:
            cookie = None

        while True:
            with self._preview_lock:
                try:
                    record, force = self._preview_queue.get_nowait()
                except queue.Empty:
                    self._preview_worker = None
                    return
                code = str(record.get("shortcode") or "")
                self._preview_queued.discard(code)
                self._preview_inflight.add(code)

            while self.busy:
                time.sleep(0.5)

            try:
                if thumbs.has(code):
                    thumbs.mark_ok(code)
                    self.queue.put(("preview_ready", code))
                    continue
                if not force and not thumbs.should_retry(code):
                    self.queue.put(("preview_failed", code))
                    continue
                if cookie is None:
                    try:
                        cookie = self._cookie_file()
                    except Exception:
                        cookie = None
                thumbs.fetch(record, cookie)
                thumbs.mark_ok(code)
                self.queue.put(("preview_ready", code))
            except Exception as exc:
                thumbs.mark_failed(code)
                self.post_log(f"Preview unavailable for {code}: {exc}")
                self.queue.put(("preview_failed", code))
            finally:
                with self._preview_lock:
                    self._preview_inflight.discard(code)
                    self._preview_loading.discard(code)

    def _on_preview_ready(self, code: str) -> None:
        self._preview_loading.discard(code)
        self._thumb_cache.pop(code, None)
        self._thumb_selected_cache.pop(code, None)
        self._preview_cache.pop(code, None)
        iid = self._code_to_iid.get(code)
        if iid and self.tree.exists(iid):
            try:
                record = self.rows[int(iid)]
            except (IndexError, ValueError):
                record = None
            if record is not None:
                image = (
                    self._selected_thumb(record)
                    if iid in self.tree.selection()
                    else self._thumb_for(record)
                )
                self.tree.item(iid, image=image)
        selected = self._selected_record()
        if selected is not None and str(selected.get("shortcode") or "") == code:
            self._update_preview()

    def _on_preview_failed(self, code: str) -> None:
        self._preview_loading.discard(code)
        selected = self._selected_record()
        if selected is not None and str(selected.get("shortcode") or "") == code:
            self._update_preview()

    def _start_preview_compaction(self) -> None:
        try:
            needed = thumbs.needs_compaction()
        except Exception:
            needed = False
        if not needed:
            return
        self._compacting = True
        self.log_line("Compacting preview cache...")
        thread = threading.Thread(target=self._compact_previews_worker, daemon=True)
        thread.start()

    def _compact_previews_worker(self) -> None:
        try:
            count = thumbs.compact_all()
        except Exception:
            self.post_log(traceback.format_exc())
            count = 0
        self.queue.put(("compacted", count))

    # ------------------------------------------------------------------- logging

    def log_line(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M:%S')}  {text.rstrip()}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def post_log(self, text: str) -> None:
        self.queue.put(("log", text))

    def post_done(self) -> None:
        self.queue.put(("done", None))

    def _drain(self) -> None:
        try:
            while True:
                kind, value = self.queue.get_nowait()
                if kind == "log":
                    self.log_line(str(value))
                elif kind == "refresh":
                    self.refresh()
                elif kind == "update_checked":
                    self._handle_update_check(value)
                elif kind == "preview_ready":
                    self._on_preview_ready(str(value))
                elif kind == "preview_failed":
                    self._on_preview_failed(str(value))
                elif kind == "compacted":
                    self._compacting = False
                    if value:
                        self.log_line(f"Compacted {int(value)} preview(s).")
                    self.refresh()
                elif kind == "done":
                    self._set_busy(False)
                elif kind == "quit":
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    # --------------------------------------------------------------- task runner

    def _buttons(self) -> list[tk.Button]:
        buttons = [
            self.login_button,
            self.sync_button,
            self.profile_load_button,
            self.refresh_button,
            self.sort_button,
            self.select_all_button,
            self.clear_selection_button,
            self.fetch_previews_button,
            self.calendar_button,
            self.open_downloads_button,
            self.download_button,
            self.download_audio_button,
            self.copy_button,
            self.preview_fetch_button,
            self.open_button,
        ]
        if self.update_button is not None:
            buttons.append(self.update_button)
        return buttons

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in self._buttons():
            button.configure(state=state)
        try:
            self.profile_entry.configure(state=state)
        except tk.TclError:
            pass
        if not busy:
            self._update_action_states()
            self._schedule_visible_previews()

    def _run(self, worker: Callable[[], None]) -> None:
        if self.busy:
            return
        self._set_busy(True)
        thread = threading.Thread(target=self._wrap_worker, args=(worker,), daemon=True)
        thread.start()

    def _wrap_worker(self, worker: Callable[[], None]) -> None:
        try:
            worker()
        except Exception:
            self.post_log(traceback.format_exc())
        finally:
            self.post_done()

    # ------------------------------------------------------------------- updates

    def on_check_updates(self) -> None:
        if self.busy:
            return
        if self.update_available is not None:
            release = self.update_available
            if messagebox.askyesno(
                "Sugar Scraper",
                f"Install Sugar Scraper v{release.version} now?",
            ):
                self._start_update(release)
            return
        thread = threading.Thread(
            target=self._check_updates,
            args=(True,),
            daemon=True,
        )
        thread.start()

    def _auto_check_updates(self) -> None:
        if self.busy:
            return
        thread = threading.Thread(
            target=self._check_updates,
            args=(False,),
            daemon=True,
        )
        thread.start()

    def _check_updates(self, manual: bool) -> None:
        try:
            release = updater.check_for_update(__version__)
        except updater.UpdateError as exc:
            self.queue.put(("update_checked", (manual, None, str(exc))))
            return
        self.queue.put(("update_checked", (manual, release, None)))

    def _handle_update_check(
        self,
        result: tuple[bool, updater.Release | None, str | None],
    ) -> None:
        manual, release, error = result
        if error is not None:
            if manual:
                self.log_line(error)
            return
        if release is None:
            if self.update_button is not None:
                self.update_button.config(text="Check for updates")
            if manual:
                self.log_line(f"Already up to date (v{__version__}).")
            return

        self.update_available = release
        if self.update_button is not None:
            self.update_button.config(text=f"Update to v{release.version}")
        self.log_line(f"Update available: v{release.version}")
        if self.busy:
            return
        if messagebox.askyesno(
            "Sugar Scraper",
            f"Version {release.version} is available.\n\nDownload and install it now?",
        ):
            self._start_update(release)

    def _start_update(self, release: updater.Release) -> None:
        if self.busy:
            return
        self._set_busy(True)
        thread = threading.Thread(
            target=self._update_worker,
            args=(release,),
            daemon=True,
        )
        thread.start()

    def _update_worker(self, release: updater.Release) -> None:
        try:
            self.post_log(f"Downloading Sugar Scraper v{release.version}...")
            installer = updater.download(release)
            self.post_log("Installing update. Sugar Scraper will restart when it finishes.")
            updater.launch_installer(installer, version=release.version)
            self.queue.put(("quit", None))
        except updater.UpdateError as exc:
            self.post_log(str(exc))
            self.post_done()
        except Exception:
            self.post_log(traceback.format_exc())
            self.post_done()

    # -------------------------------------------------------------------- login

    def on_login(self) -> None:
        self._run(self._login)

    def _login(self) -> None:
        browser.ensure_dirs()
        self.post_log(
            "Opening a login window. Log in to Instagram there; this waits up to 5 minutes."
        )
        with browser.browser_context(
            headless=False,
            engine="firefox",
            import_firefox=True,
        ) as ctx:
            if browser.has_session(ctx):
                thumbs.clear_failures()
                self.post_log("Already logged in. Session saved.")
                return
            page = browser.open_page(ctx)
            page.goto(
                "https://www.instagram.com/accounts/login/",
                wait_until="domcontentloaded",
            )
            for _ in range(300):
                try:
                    if browser.has_session(ctx):
                        thumbs.clear_failures()
                        self.post_log("Logged in. Session saved.")
                        return
                except Exception:
                    self.post_log("The login window was closed.")
                    return
                time.sleep(1)
            self.post_log("Timed out waiting for login.")

    def _has_any_session(self) -> bool:
        try:
            if firefox.find_session() is not None:
                return True
        except Exception:
            pass
        try:
            text = browser.COOKIE_FILE.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        return "sessionid" in text

    # --------------------------------------------------------------------- sync

    def on_sync(self) -> None:
        previous = self.username
        if not self._apply_username():
            return
        if self.username != previous:
            self.refresh()
        username = self.username
        self._run(lambda: self._sync(username))

    def _sync(self, username: str) -> None:
        if not self._has_any_session():
            self.post_log(
                "Not logged in. Click Login, or log in at instagram.com in Firefox, then retry."
            )
            return

        session = firefox.find_session()
        if session is not None:
            self.post_log(f"Using the Instagram session from Firefox: {session.profile}")

        payload = store.load(username)
        pulled = self._pull_shared(username, payload)
        if pulled:
            payload = store.load(username)

        known = store.shortcodes(payload)
        browser.ensure_dirs()
        self.post_log(f"Looking for new reels from @{username}...")
        with browser.browser_context(
            headless=False,
            engine="firefox",
            import_firefox=True,
        ) as ctx:
            if not browser.has_session(ctx):
                self.post_log(
                    "The Firefox session is not logged in. "
                    "Log in at instagram.com and retry."
                )
                return
            reels = collect.collect_reels(
                ctx,
                username,
                known=known,
                stop_on_known=True,
            )

        if reels:
            store.save(reels, username, merge=True)
            self.post_log(f"Found {len(reels)} new reel(s) for @{username}.")

        if not reels and not pulled:
            self.post_log(f"No new reels for @{username}. Nothing to save.")
            return

        total = self._archive_total(username)
        if total:
            self.post_log(f"Archive for @{username} now has {total} reels.")
        self.queue.put(("refresh", None))

        fresh = pulled + [reel.to_dict() for reel in reels]
        if fresh:
            self._publish_shared(username)
        # Sync only collects links; covers for the new rows are queued lazily by
        # the auto-preview worker as they scroll into view.

    def _pull_shared(
        self,
        username: str,
        payload: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        if not remote.enabled_for(username):
            return []
        try:
            shared = remote.pull(username)
        except remote.RemoteError as exc:
            self.post_log(f"Shared feed skipped: {exc}")
            return []
        if not shared:
            return []
        before = store.shortcodes(payload)
        merged = store.merge_remote(payload, shared, username)
        fresh = [
            record
            for record in merged.get("reels", [])
            if str(record.get("shortcode") or "") not in before
        ]
        if not fresh:
            return []
        store.save_payload(merged, username)
        self.post_log(
            f"Pulled {len(fresh)} new link(s) for @{username} from the shared feed."
        )
        return fresh

    def _publish_shared(self, username: str) -> None:
        if not remote.enabled_for(username):
            return
        try:
            result = remote.publish(username, store.load(username))
        except remote.RemoteError as exc:
            self.post_log(f"Share skipped: {exc}")
            return
        self.post_log(
            f"Shared feed updated for @{username}: "
            f"added {result.added}, now {result.total} reels."
        )

    def _archive_total(self, username: str) -> int:
        payload = store.load(username)
        if not payload:
            return 0
        return int(payload.get("count", len(payload.get("reels", []))))

    # --------------------------------------------------------------- thumbnails

    def _missing_previews(self) -> list[dict[str, Any]]:
        missing: list[dict[str, Any]] = []
        seen: set[str] = set()
        for record in self.rows:
            code = record.get("shortcode")
            if not isinstance(code, str) or not code or code in seen:
                continue
            seen.add(code)
            if not thumbs.has(code):
                missing.append(record)
        return missing

    def on_fetch_previews(self) -> None:
        if self.busy:
            return
        missing = self._missing_previews()
        if not missing:
            self.log_line("All previews are already saved.")
            return
        if len(missing) > 20 and not messagebox.askyesno(
            "Fetch previews",
            f"{len(missing)} cover images are missing.\n\n"
            "Only compressed cover images are downloaded, but this can take "
            "several minutes for the bundled archive. Continue?",
        ):
            return
        self._run(lambda: self._fetch_thumbnail_records(missing, force=True))

    def on_fetch_selected_preview(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        record = self.rows[int(selection[0])]
        self._run(lambda: self._fetch_thumbnail_records([record], force=True))

    def _fetch_thumbnail_records(
        self,
        records: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> None:
        while self._compacting:
            time.sleep(0.5)

        todo: list[dict[str, Any]] = []
        seen: set[str] = set()
        for record in records:
            code = record.get("shortcode")
            if not isinstance(code, str) or not code or code in seen:
                continue
            seen.add(code)
            if not thumbs.has(code) and (force or thumbs.should_retry(code)):
                todo.append(record)

        if not todo:
            return

        cookie = self._cookie_file()
        if cookie is None:
            self.post_log("No Instagram cookies found; trying anonymous cover downloads.")
        total = len(todo)
        self.post_log(f"Downloading {total} compressed cover image(s)...")

        work: queue.Queue[dict[str, Any] | None] = queue.Queue()
        for record in todo:
            work.put(record)
        workers = min(4, total)
        for _ in range(workers):
            work.put(None)

        lock = threading.Lock()
        stats = {"done": 0, "ok": 0, "failed": 0}

        def worker() -> None:
            while True:
                record = work.get()
                if record is None:
                    return
                code = str(record.get("shortcode") or "")
                try:
                    thumbs.fetch(record, cookie)
                    thumbs.mark_ok(code)
                    with lock:
                        stats["ok"] += 1
                except thumbs.ThumbnailFailed as exc:
                    thumbs.mark_failed(code)
                    self.post_log(f"  {code}: {exc}")
                    with lock:
                        stats["failed"] += 1
                except Exception as exc:
                    thumbs.mark_failed(code)
                    self.post_log(f"  {code}: {exc}")
                    with lock:
                        stats["failed"] += 1

                with lock:
                    stats["done"] += 1
                    done = stats["done"]
                if done == total or done % 10 == 0:
                    self.post_log(f"  processed {done}/{total}")

        threads = [
            threading.Thread(target=worker, daemon=True)
            for _ in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.post_log(f"Previews ready: {stats['ok']}/{total}.")
        self.queue.put(("refresh", None))

    # ---------------------------------------------------------------- downloads

    def _history_mark(self, record: dict[str, Any]) -> str:
        code = str(record.get("shortcode") or "")
        if not code:
            return ""
        return "\u2713 " if history.has(self.username, code) else ""

    def _download_targets(self) -> list[dict[str, Any]]:
        if self.checked:
            targets = [
                record
                for _, record in self._ordered_rows()
                if str(record.get("shortcode") or "") in self.checked
            ]
            if targets:
                return targets
        return [self.rows[int(iid)] for iid in self.tree.selection()]

    def on_download(self) -> None:
        selected = self._download_targets()
        if not selected:
            messagebox.showinfo(
                "Sugar Scraper",
                "Check one or more rows, or select rows with Ctrl/Shift.",
            )
            return
        account = self.username
        self._run(lambda: self._download_records(selected, username=account))

    def on_download_audio(self) -> None:
        selected = self._download_targets()
        if not selected:
            messagebox.showinfo(
                "Sugar Scraper",
                "Check one or more rows, or select rows with Ctrl/Shift.",
            )
            return
        account = self.username
        self._run(
            lambda: self._download_records(selected, username=account, audio=True)
        )

    def on_double_click(self, event: tk.Event) -> None:
        if self.tree.identify_column(event.x) in ("#1", "#4"):
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            self.on_download()
            return
        try:
            record = self.rows[int(iid)]
        except (IndexError, ValueError):
            return
        account = self.username
        self._run(lambda: self._download_records([record], username=account))

    def on_open_reel(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        url = self.rows[int(selection[0])].get("url")
        if url:
            webbrowser.open(str(url))

    def _download_records(
        self,
        records: list[dict[str, Any]],
        *,
        username: str | None = None,
        audio: bool = False,
    ) -> None:
        account = username or self.username
        out_dir = browser.account_download_dir(account, audio=audio)
        out_dir.mkdir(parents=True, exist_ok=True)
        cookie = self._cookie_file()
        if cookie is not None:
            self.post_log(f"Using cookies from {cookie}")
        else:
            self.post_log("No Instagram cookies found; trying an anonymous download.")

        kind = "audio" if audio else "video"
        failures = 0
        for record in records:
            url = record.get("url")
            if not url:
                continue
            self.post_log(f"Downloading {kind}: {url}")
            try:
                path = downloader.download(str(url), out_dir, cookie, audio=audio)
                self.post_log(f"  saved to {path}")
                history.add(
                    account,
                    record,
                    [path],
                    mode="audio" if audio else "video",
                )
            except downloader.DownloadFailed as exc:
                failures += 1
                self.post_log(f"  failed: {exc}")

        succeeded = len(records) - failures
        self.post_log(
            f"Done ({kind}). {succeeded} succeeded, {failures} failed. Folder: {out_dir}"
        )
        if succeeded:
            self.queue.put(("refresh", None))

    def _cookie_file(self) -> Path | None:
        if browser.COOKIE_FILE.exists():
            return browser.COOKIE_FILE
        try:
            session = firefox.find_session()
        except Exception:
            session = None
        if session is None:
            return None
        return browser.write_netscape(session.cookies, browser.COOKIE_FILE)

    def open_downloads(self) -> None:
        path = browser.account_download_root(self.username)
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            messagebox.showerror("Sugar Scraper", f"Could not open {path}: {exc}")


def _enable_dark_title_bar(root: tk.Tk) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                attribute,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if result == 0:
                break
    except Exception:
        pass


def main() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    if sys.platform == "win32":
        try:
            icon = Path(__file__).resolve().parent / "assets" / "sugarScraper.ico"
            root.iconbitmap(default=str(icon))
        except Exception:
            pass
        _enable_dark_title_bar(root)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
