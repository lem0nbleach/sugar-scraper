"""Tkinter desktop UI: browse the saved reels, preview covers, and download."""

from __future__ import annotations

import os
import queue
import re
import shutil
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
    clipboard,
    collect,
    download as downloader,
    file_library,
    firefox,
    preview_audio,
    preview_video,
    remote,
    store,
    thumbs,
    updater,
)
from .cli import DEFAULT_USERNAME

BG = "#0B0D12"
SIDEBAR_BG = "#10131A"
CARD_BG = "#161A24"
CARD_ALT = "#1F2432"
LOG_BG = "#0E1117"
BORDER = "#262C3C"
TEXT = "#F5F2EC"
MUTED = "#9AA4B6"
FAINT = "#6D778B"
ACCENT = "#FF6B9A"
ACCENT_HOVER = "#FF88AF"
ACCENT_TEXT = "#1A0F14"
SUCCESS = "#6EE7B7"
HOVER = "#2A3244"
SELECT_BG = "#4A2F3E"
ROW_ODD = "#161A24"
ROW_EVEN = "#131720"
SENT_FG = "#6E798D"
CAL_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
CAL_FILLS = {0: "#1B202C", 1: "#33222B", 2: "#4A2A38", 3: "#663449", 4: "#84415C"}
CAL_SENT_FILLS = {0: "#1B202C", 1: "#1D2B27", 2: "#233A32", 3: "#2C4D41", 4: "#376355"}
SENT_FILTERS = ("all", "unsent", "sent")
SENT_FILTER_LABELS = {"all": "All", "unsent": "Unsent", "sent": "Sent"}
LIST_PANE_MAX = 1400
LIST_PANE_MIN = 230
LIST_HEADER_WIDE_WIDTH = 348
PREVIEW_PANE_MIN = 310
PREVIEW_PANE_MAX = 430
PREVIEW_GAP = 14
SIDEBAR_WIDTH = 252
SIDEBAR_COLLAPSED_WIDTH = 56
SIDEBAR_AUTO_COLLAPSE_WIDTH = 1160
CALENDAR_PANE_MIN = 320
CALENDAR_PANE_PAD = 12
CALENDAR_CHROME_W = 40
CALENDAR_GAP = 12
DOWNLOADS_NAV_WIDTH = 220
DOWNLOADS_GRID_MIN = 230
DOWNLOADS_PANE_GAP = 14
CALENDAR_CELL_MIN = 20
CALENDAR_CELL_MAX = 32
CALENDAR_COLUMNS_MAX = 3
PREVIEW_DISPLAY_MAX = (390, 600)
GRID_PAD = 12
GRID_GAP = 12
GRID_ROW_GAP = 14
GRID_MIN_TILE = 180
GRID_LABEL_H = 36
GRID_SCROLL_UNIT = 24


def _calendar_gap(cell: int) -> int:
    return max(2, round(cell * 4 / 30))


def _calendar_month_width(cell: int) -> int:
    gap = _calendar_gap(cell)
    return 7 * (cell + gap) - gap + 24


def _calendar_columns(canvas_width: int) -> int:
    """Pick the month column count before cells grow past a comfy size."""
    threshold = _calendar_month_width(26) + CALENDAR_PANE_PAD
    return max(
        1,
        min(CALENDAR_COLUMNS_MAX, int((canvas_width - 12) // threshold)),
    )


def _calendar_pane_width(room: int) -> int:
    """Width the calendar needs for its month grid, never more than room."""
    room = max(CALENDAR_PANE_MIN, room)
    columns = _calendar_columns(max(0, room - CALENDAR_CHROME_W))
    natural = (
        columns * _calendar_month_width(CALENDAR_CELL_MAX)
        + (columns + 1) * CALENDAR_PANE_PAD
        + CALENDAR_CHROME_W
    )
    return max(CALENDAR_PANE_MIN, min(room, natural))


def _widget_bg(widget: tk.Misc) -> str:
    try:
        return str(widget.cget("bg"))
    except Exception:
        return BG


def _draw_round_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs: Any,
) -> int:
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


class PillButton(tk.Canvas):
    """Rounded flat button drawn on a canvas (tk buttons cannot round corners)."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        *,
        kind: str = "secondary",
        font: tuple[Any, ...] | None = None,
        height: int = 36,
        padding: int = 14,
        radius: int | None = None,
        active: bool = False,
    ) -> None:
        self._parent_bg = _widget_bg(parent)
        super().__init__(
            parent,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            height=height,
            cursor="hand2",
            takefocus=1,
        )
        self._text = text
        self._command = command
        self._kind = kind
        self._font = font or ("TkDefaultFont", 10)
        self._padding = padding
        self._fixed_height = height
        self._radius = radius
        self._active = active
        self._state = "normal"
        self._hovering = False
        self._pressed = False
        self._desired_width = 40
        self._measure = tkfont.Font(font=self._font)
        self._sync_width()
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", self._on_key)
        self.bind("<space>", self._on_key)

    # -- public API compatible with the tk.Button calls in this module -------

    def configure(self, cnf: Any = None, **kwargs: Any) -> Any:
        if cnf is not None and not isinstance(cnf, dict):
            return super().configure(cnf)
        if not hasattr(self, "_state"):
            return super().configure(cnf, **kwargs)
        if cnf is None and not kwargs:
            return super().configure()
        options: dict[str, Any] = {}
        if isinstance(cnf, dict):
            options.update(cnf)
        options.update(kwargs)
        redraw = False
        if "text" in options:
            self._text = str(options.pop("text"))
            self._sync_width()
            redraw = True
        if "state" in options:
            self._state = str(options.pop("state"))
            if self._state != "normal":
                self._hovering = False
                self._pressed = False
            try:
                super().configure(
                    cursor="hand2" if self._state == "normal" else "arrow"
                )
            except tk.TclError:
                pass
            redraw = True
        if "active" in options:
            self._active = bool(options.pop("active"))
            redraw = True
        if "kind" in options:
            self._kind = str(options.pop("kind"))
            redraw = True
        for legacy in (
            "padx",
            "pady",
            "font",
            "bg",
            "fg",
            "activebackground",
            "activeforeground",
            "relief",
            "bd",
            "highlightthickness",
            "anchor",
            "width",
        ):
            options.pop(legacy, None)
        result = super().configure(**options) if options else None
        if redraw:
            self._redraw()
        return result

    config = configure

    # -- drawing ---------------------------------------------------------------

    def _sync_width(self) -> None:
        desired = int(self._measure.measure(self._text)) + 2 * self._padding
        self._desired_width = max(24, desired)
        try:
            super().configure(width=self._desired_width)
        except tk.TclError:
            pass

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    def _colors(self) -> tuple[str, str, str, str]:
        if self._kind == "primary":
            return ACCENT, ACCENT_HOVER, ACCENT_TEXT, ACCENT_TEXT
        if self._kind == "soft":
            return "#35222C", "#4A2D3A", "#FFD9E4", "#FFD9E4"
        if self._kind == "calendar":
            if self._active:
                return ACCENT, ACCENT_HOVER, ACCENT_TEXT, ACCENT_TEXT
            return "#2B1E2B", "#3C2938", "#FFC2D4", "#FFC2D4"
        if self._kind == "tab":
            if self._active:
                return ACCENT, ACCENT_HOVER, ACCENT_TEXT, ACCENT_TEXT
            return CARD_ALT, HOVER, MUTED, TEXT
        if self._kind == "ghost":
            return self._parent_bg, HOVER, MUTED, TEXT
        if self._kind == "quiet":
            return self._parent_bg, CARD_ALT, FAINT, TEXT
        return CARD_ALT, HOVER, TEXT, TEXT

    def _disabled_colors(self) -> tuple[str, str]:
        if self._kind == "primary":
            return "#3B2831", "#8A6A78"
        if self._kind == "soft":
            return "#2A2126", "#6D5560"
        if self._kind == "calendar":
            return "#231A24", "#6B5261"
        if self._kind in ("ghost", "quiet"):
            return self._parent_bg, "#4B5466"
        return CARD_ALT, "#4B5466"

    def _redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        width = self.winfo_width()
        if width <= 1:
            width = self._desired_width
        height = self.winfo_height()
        if height <= 1:
            height = self._fixed_height
        fill, hover, fg, active_fg = self._colors()
        if self._state != "normal":
            fill, fg = self._disabled_colors()
        elif self._pressed or self._hovering:
            fill = hover
            fg = active_fg
        radius = self._radius
        if radius is None:
            radius = max(4, min(12, height // 2 - 1))
        self._rounded_rect(1, 1, width - 1, height - 1, radius, fill)
        self.create_text(
            width / 2,
            height / 2,
            text=self._text,
            fill=fg,
            font=self._font,
            anchor="center",
        )

    def _rounded_rect(
        self, x1: float, y1: float, x2: float, y2: float, r: float, fill: str
    ) -> None:
        r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        if r <= 0:
            self.create_rectangle(x1, y1, x2, y2, fill=fill, outline=fill)
            return
        self.create_arc(
            x1, y1, x1 + 2 * r, y1 + 2 * r,
            start=90, extent=90, style="pieslice", fill=fill, outline=fill,
        )
        self.create_arc(
            x2 - 2 * r, y1, x2, y1 + 2 * r,
            start=0, extent=90, style="pieslice", fill=fill, outline=fill,
        )
        self.create_arc(
            x1, y2 - 2 * r, x1 + 2 * r, y2,
            start=180, extent=90, style="pieslice", fill=fill, outline=fill,
        )
        self.create_arc(
            x2 - 2 * r, y2 - 2 * r, x2, y2,
            start=270, extent=90, style="pieslice", fill=fill, outline=fill,
        )
        self.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline=fill)
        self.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline=fill)

    # -- events ----------------------------------------------------------------

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state != "normal":
            return
        self._hovering = True
        self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovering = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _event: tk.Event) -> None:
        if self._state != "normal":
            return
        self._pressed = True
        self._redraw()

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if not was_pressed or self._state != "normal":
            return
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        if inside:
            self._command()

    def _on_key(self, _event: tk.Event) -> str:
        if self._state == "normal":
            self._command()
        return "break"


class CalendarPanel:
    """Reusable posting calendar: embedded in the main window or a pop-out."""

    def __init__(
        self,
        parent: tk.Misc,
        app: App,
        *,
        docked: bool = False,
        on_date_select: Callable[[date | None], None] | None = None,
        current_date_filter: Callable[[], date | None] | None = None,
        sort_desc: Callable[[], bool] | None = None,
        on_toggle_sort: Callable[[], None] | None = None,
        summary_prefix: str | None = None,
        empty_status: str = "Sync reels to see their post dates.",
        show_popout: bool = True,
    ) -> None:
        self.app = app
        self.docked = docked
        self._on_date_select = on_date_select
        self._current_date_filter = current_date_filter
        self._sort_desc_cb = sort_desc
        self._toggle_sort_cb = on_toggle_sort
        self._summary_prefix = summary_prefix
        self._empty_status = empty_status
        self._show_popout = show_popout
        self.summary_text = ""
        self._rows: list[dict[str, Any]] = []
        self._username = ""
        self._counts: dict[date, int] = {}
        self._sent_counts: dict[date, int] = {}
        self._unsent_counts: dict[date, int] = {}
        self._urls_by_day: dict[date, list[str]] = {}
        self._months: list[date] = []
        self._cells: dict[str, int] = {}
        self._hover: date | None = None
        self._layout_after: str | None = None
        self._last_width = 0
        self._font = app.font_family
        self._bg = CARD_BG if docked else BG
        bg = self._bg
        self.idle_status = (
            "Click a date to filter · right-click to copy links"
            if docked
            else "Click a date to show its reels in the list · right-click to copy its links."
        )

        header = tk.Frame(parent, bg=bg)
        if docked:
            header.pack(fill="x", padx=16, pady=(14, 10))
        else:
            header.pack(fill="x", padx=20, pady=(18, 6))
        top = tk.Frame(header, bg=bg)
        top.pack(fill="x")
        if docked:
            self.sort_button = PillButton(
                top,
                self._sort_label(),
                self.toggle_sort,
                height=28,
                padding=6,
                font=(self._font, 8, "bold"),
            )
            self.sort_button.pack(side="left")
            controls = tk.Frame(top, bg=bg)
            controls.pack(side="left", padx=(8, 0))
            if self._show_popout:
                self.popout_button = PillButton(
                    top,
                    "Pop out",
                    self.app.open_calendar_window,
                    kind="ghost",
                    height=28,
                    padding=8,
                    font=(self._font, 8, "bold"),
                )
                self.popout_button.pack(side="right")
        else:
            tk.Label(
                top,
                text="Calendar",
                bg=bg,
                fg=TEXT,
                font=(self._font, 20, "bold"),
                anchor="w",
            ).pack(side="left")
            controls = tk.Frame(top, bg=bg)
            controls.pack(side="right")
        tk.Label(
            controls,
            text="YEAR",
            bg=bg,
            fg=FAINT,
            font=(self._font, 8, "bold"),
        ).pack(side="left", padx=(0, 6))
        self.year_var = tk.StringVar()
        self.year_box = ttk.Combobox(
            controls,
            textvariable=self.year_var,
            state="readonly",
            width=7 if docked else 10,
            values=[],
            font=(self._font, 9),
            style="Calendar.TCombobox",
        )
        self.year_box.pack(side="left")
        self.year_box.bind("<<ComboboxSelected>>", self._on_year)
        if not docked:
            self.sort_button = PillButton(
                controls,
                self._sort_label(),
                self.toggle_sort,
                height=28,
                padding=8,
                font=(self._font, 8, "bold"),
            )
            self.sort_button.pack(side="left", padx=(8, 0))

        self.summary_label: tk.Label | None = None
        if not docked:
            self.summary_label = tk.Label(
                header,
                text="",
                bg=bg,
                fg=MUTED,
                font=(self._font, 10),
                anchor="w",
                justify="left",
            )
            self.summary_label.pack(fill="x", pady=(6, 0))

        legend = tk.Frame(header, bg=bg)
        legend.pack(fill="x", pady=(8, 0))
        tk.Label(
            legend,
            text="Dots = reels:" if docked else "Each dot is a reel:",
            bg=bg,
            fg=FAINT,
            font=(self._font, 8),
        ).pack(side="left")
        for dots, label in ((1, "1"), (2, "2"), (3, "3+")):
            tk.Label(
                legend,
                text="●" * dots,
                bg=bg,
                fg=ACCENT,
                font=(self._font, 8),
            ).pack(side="left", padx=(8, 2))
            tk.Label(
                legend,
                text=label,
                bg=bg,
                fg=FAINT,
                font=(self._font, 8),
            ).pack(side="left")
        sent_row = tk.Frame(header, bg=bg) if docked else legend
        if docked:
            sent_row.pack(fill="x", pady=(4, 0))
        tk.Label(
            sent_row,
            text="●",
            bg=bg,
            fg=SUCCESS,
            font=(self._font, 8),
        ).pack(side="left", padx=(0 if docked else 8, 2))
        tk.Label(
            sent_row,
            text="sent",
            bg=bg,
            fg=FAINT,
            font=(self._font, 8),
        ).pack(side="left")

        if docked:
            tk.Frame(parent, bg=BORDER, height=1).pack(fill="x")

        body = tk.Frame(parent, bg=bg)
        body.pack(
            fill="both",
            expand=True,
            padx=10 if docked else 20,
            pady=(8, 4),
        )
        self.canvas = tk.Canvas(body, bg=bg, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(
            body,
            orient="vertical",
            command=self.canvas.yview,
            style="Vertical.TScrollbar",
        )
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.canvas.bind("<MouseWheel>", self._on_scroll)
        self.canvas.bind("<Button-4>", self._on_scroll)
        self.canvas.bind("<Button-5>", self._on_scroll)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Button-3>", self._on_copy)
        self.canvas.bind("<Configure>", self._on_configure)

        self.status = tk.Label(
            parent,
            text=self.idle_status,
            bg=bg,
            fg=FAINT,
            font=(self._font, 9),
            anchor="w",
            justify="left",
            wraplength=(CALENDAR_PANE_MIN - 44) if docked else 0,
        )
        self.status.pack(
            fill="x",
            padx=16 if docked else 20,
            pady=(0, 10) if docked else (0, 14),
        )

    # -- data ---------------------------------------------------------------

    def populate(self, rows: list[dict[str, Any]], username: str) -> None:
        self._rows = rows
        self._username = username
        counts: dict[date, int] = {}
        sent_counts: dict[date, int] = {}
        unsent_counts: dict[date, int] = {}
        urls_by_day: dict[date, list[str]] = {}
        sent_codes = self.app.sent
        for record in rows:
            day = self.app._reel_date(record)
            if day is None:
                continue
            counts[day] = counts.get(day, 0) + 1
            code = str(record.get("shortcode") or "")
            if code and code in sent_codes:
                sent_counts[day] = sent_counts.get(day, 0) + 1
            else:
                unsent_counts[day] = unsent_counts.get(day, 0) + 1
            url = record.get("url")
            if url:
                urls_by_day.setdefault(day, []).append(str(url))
        self._counts = counts
        self._sent_counts = sent_counts
        self._unsent_counts = unsent_counts
        self._urls_by_day = urls_by_day
        summary_prefix = self._summary_prefix or f"@{username}"
        if not counts:
            self.summary_text = f"{summary_prefix} · no dated reels yet"
            if self.summary_label is not None:
                self.summary_label.config(text=self.summary_text)
            self.status.config(text=self._empty_status)
            self._months = []
            self.canvas.delete("all")
            self.canvas.configure(scrollregion=(0, 0, 0, 0))
            return

        days = sorted(counts)
        first, last = days[0], days[-1]
        years = ["All"] + [
            str(year) for year in sorted({d.year for d in counts}, reverse=True)
        ]
        try:
            self.year_box.configure(values=years)
            if self.year_var.get() not in years:
                self.year_var.set("All")
        except tk.TclError:
            pass
        busiest = max(counts.values())
        busiest_day = max(counts, key=lambda day: (counts[day], day))
        self.summary_text = (
            f"{summary_prefix} · {len(rows)} reels · {len(counts)} active days · "
            f"busiest {busiest} on {busiest_day.strftime('%b %d, %Y')} (UTC)"
        )
        if self.summary_label is not None:
            self.summary_label.config(text=self.summary_text)
        if not str(self.status.cget("text")).startswith(
            ("Copied", "Showing", "Cleared", "Filtered")
        ):
            self.status.config(text=self.idle_status)

        months = list(reversed(self.app._month_starts(first, last)))
        selected = self.year_var.get()
        if selected and selected != "All":
            try:
                year = int(selected)
            except ValueError:
                year = None
            if year is not None:
                months = [date(year, month, 1) for month in range(1, 13)]
        self._months = months
        self._layout()

    def _sort_desc(self) -> bool:
        if self._sort_desc_cb is not None:
            return bool(self._sort_desc_cb())
        return bool(self.app.sort_desc)

    def _current_filter_day(self) -> date | None:
        if self._current_date_filter is not None:
            return self._current_date_filter()
        return self.app.date_filter

    def _set_filter_day(self, day: date | None) -> None:
        if self._on_date_select is not None:
            self._on_date_select(day)
            return
        if day is None:
            self.app.clear_date_filter()
        else:
            self.app.set_date_filter(day)

    def _sort_label(self) -> str:
        return "Newest" if self._sort_desc() else "Oldest"

    def toggle_sort(self) -> None:
        if self._toggle_sort_cb is not None:
            self._toggle_sort_cb()
        else:
            self.app.toggle_sort()

    def refresh_sort(self) -> None:
        try:
            self.sort_button.configure(text=self._sort_label())
        except tk.TclError:
            return
        self._layout()
        try:
            self.canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _layout(self) -> None:
        self._layout_after = None
        self._hover = None
        try:
            top_fraction = self.canvas.yview()[0]
        except tk.TclError:
            top_fraction = 0.0
        self.canvas.delete("all")
        self._cells = {}
        if not self._months:
            self.canvas.configure(scrollregion=(0, 0, 0, 0))
            return
        width = self.canvas.winfo_width()
        if width <= 1:
            width = 780
        base_cell = 30
        columns = _calendar_columns(width)
        min_month_w = _calendar_month_width(CALENDAR_CELL_MIN)
        pad = max(4, min(12, int((width - columns * min_month_w) // (columns + 1))))
        target_w = (width - (columns + 1) * pad) / columns
        cell = float(base_cell)
        for _ in range(6):
            month_w = _calendar_month_width(int(round(cell)))
            diff = target_w - month_w
            if abs(diff) < 1:
                break
            cell += diff / 7.0
        cell = max(
            CALENDAR_CELL_MIN,
            min(CALENDAR_CELL_MAX, int(round(cell))),
        )
        month_w = _calendar_month_width(cell)
        while (
            columns * month_w + (columns + 1) * pad > width
            and cell > CALENDAR_CELL_MIN
        ):
            cell -= 1
            month_w = _calendar_month_width(cell)
        gap = _calendar_gap(cell)
        month_h = 60 + 6 * (cell + gap)
        months = list(self._months)
        if self._sort_desc():
            months.reverse()
        rows = (len(months) + columns - 1) // columns
        total_w = columns * month_w + (columns + 1) * pad
        total_h = rows * month_h + (rows + 1) * pad
        offset_x = max(0, (width - total_w) // 2)
        self.canvas.configure(scrollregion=(0, 0, total_w + 2 * offset_x, total_h))
        for index, month in enumerate(months):
            column = index % columns
            row = index // columns
            ox = offset_x + pad + column * (month_w + pad)
            oy = pad + row * (month_h + pad)
            self._draw_month(month, ox, oy, cell, gap, month_w, month_h)
        if top_fraction:
            try:
                self.canvas.yview_moveto(top_fraction)
            except tk.TclError:
                pass

    def _draw_month(
        self,
        month: date,
        ox: int,
        oy: int,
        cell: int,
        gap: int,
        month_w: int,
        month_h: int,
    ) -> None:
        canvas = self.canvas
        scale = cell / 30.0
        title_font = max(11, min(14, round(11 * scale)))
        label_font = max(7, min(9, round(7 * scale)))
        count_font = max(8, min(10, round(8 * scale)))
        day_font = max(8, min(14, round(8 * scale)))
        _draw_round_rect(
            canvas,
            ox,
            oy,
            ox + month_w,
            oy + month_h,
            10,
            fill=CARD_ALT if self.docked else CARD_BG,
            outline=BORDER,
            width=1,
        )
        canvas.create_text(
            ox + 12,
            oy + 14,
            text=month.strftime("%B %Y"),
            anchor="w",
            fill=TEXT,
            font=(self._font, title_font, "bold"),
        )
        month_total = sum(
            count
            for day, count in self._counts.items()
            if day.year == month.year and day.month == month.month
        )
        if month_total:
            canvas.create_text(
                ox + month_w - 12,
                oy + 14,
                text=f"{month_total} reel(s)",
                anchor="e",
                fill=FAINT,
                font=(self._font, count_font),
            )
        for index, name in enumerate(CAL_DAYS):
            x = ox + 12 + index * (cell + gap) + cell / 2
            canvas.create_text(
                x,
                oy + 36,
                text=name,
                fill=FAINT,
                font=(self._font, label_font, "bold"),
            )

        offset = month.weekday()
        days_in_month = monthrange(month.year, month.month)[1]
        today = datetime.now(timezone.utc).date()
        for day_number in range(1, days_in_month + 1):
            slot = offset + day_number - 1
            column = slot % 7
            row = slot // 7
            x = ox + 12 + column * (cell + gap)
            y = oy + 50 + row * (cell + gap)
            current = date(month.year, month.month, day_number)
            count = self._counts.get(current, 0)
            sent = self._sent_counts.get(current, 0)
            if count and sent == count:
                fill = CAL_SENT_FILLS.get(min(count, 4), CAL_SENT_FILLS[0])
                day_fg = SUCCESS
            else:
                fill = CAL_FILLS.get(min(count, 4), CAL_FILLS[0])
                day_fg = TEXT if count else FAINT
            tag = f"d:{current.isoformat()}"
            if current == today:
                outline, outline_width = ACCENT, 2
            else:
                outline, outline_width = BORDER, 1
            rect = canvas.create_rectangle(
                x,
                y,
                x + cell,
                y + cell,
                fill=fill,
                outline=outline,
                width=outline_width,
                tags=(tag,),
            )
            self._cells[current.isoformat()] = rect
            canvas.create_text(
                x + cell / 2,
                y + cell * 0.37,
                text=str(day_number),
                fill=day_fg,
                font=(self._font, day_font),
                tags=(tag,),
            )
            if count:
                total_dots = min(count, 4)
                green_dots = min(sent, total_dots)
                dot_colors = [SUCCESS] * green_dots + [ACCENT] * (
                    total_dots - green_dots
                )
                spacing = 4.5 * scale
                radius = max(1.2, 1.8 * scale)
                total = (total_dots - 1) * spacing
                start = x + cell / 2 - total / 2
                dot_y = y + cell - 7 * scale
                for dot, color in enumerate(dot_colors):
                    cx = start + dot * spacing
                    canvas.create_oval(
                        cx - radius,
                        dot_y - radius,
                        cx + radius,
                        dot_y + radius,
                        fill=color,
                        outline="",
                        tags=(tag,),
                    )

    # -- events -------------------------------------------------------------

    def _day_at(self, event: tk.Event) -> date | None:
        canvas = self.canvas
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

    def _update_status(self, day: date) -> None:
        count = self._counts.get(day, 0)
        if count:
            text = f"{day.strftime('%b %d, %Y')} (UTC) · {count} reel(s)"
            if not self.docked:
                text += " · click to show in the list · right-click to copy"
        else:
            text = f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
        self.status.config(text=text)

    def _highlight(self, day: date | None, hovered: bool) -> None:
        if day is None:
            return
        item = self._cells.get(day.isoformat())
        if not item:
            return
        if hovered:
            self.canvas.itemconfigure(item, outline=TEXT, width=2)
        elif day == datetime.now(timezone.utc).date():
            self.canvas.itemconfigure(item, outline=ACCENT, width=2)
        else:
            self.canvas.itemconfigure(item, outline=BORDER, width=1)

    def _on_motion(self, event: tk.Event) -> None:
        day = self._day_at(event)
        if day == self._hover:
            return
        if self._hover is not None:
            self._highlight(self._hover, False)
        self._hover = day
        if day is None:
            self.status.config(text=self.idle_status)
            return
        self._highlight(day, True)
        self._update_status(day)

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover is not None:
            self._highlight(self._hover, False)
        self._hover = None
        self.status.config(text=self.idle_status)

    def _on_configure(self, event: tk.Event) -> None:
        width = int(event.width)
        if self.docked:
            try:
                self.status.configure(wraplength=max(180, width - 8))
            except tk.TclError:
                pass
        if abs(width - self._last_width) < 20:
            return
        self._last_width = width
        if self._layout_after is not None:
            try:
                self.canvas.after_cancel(self._layout_after)
            except tk.TclError:
                pass
        self._layout_after = self.canvas.after(60, self._layout)

    def _on_click(self, event: tk.Event) -> None:
        day = self._day_at(event)
        if day is None:
            return
        urls = self._urls_by_day.get(day, [])
        if not urls:
            self.status.config(
                text=f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
            )
            return
        if self._current_filter_day() == day:
            self._set_filter_day(None)
            self.app.log_line(f"Cleared date filter ({day.isoformat()}).")
            self.status.config(
                text=f"Cleared the date filter for {day.strftime('%b %d, %Y')}."
            )
            return
        self._set_filter_day(day)
        self.app.log_line(f"Filtered list to {day.isoformat()} ({len(urls)} reels).")
        self.status.config(
            text=(
                f"Showing {len(urls)} reel(s) from {day.strftime('%b %d, %Y')} "
                "in the list."
            )
        )

    def _on_copy(self, event: tk.Event) -> str | None:
        day = self._day_at(event)
        if day is None:
            return None
        urls = self._urls_by_day.get(day, [])
        if not urls:
            self.status.config(
                text=f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
            )
            return "break"
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append("\n".join(urls))
            self.app.root.update_idletasks()
        except tk.TclError:
            return "break"
        self.status.config(
            text=f"Copied {len(urls)} link(s) from {day.strftime('%b %d, %Y')}."
        )
        self.app.log_line(f"Copied {len(urls)} link(s) from {day.isoformat()}.")
        return "break"

    def _on_year(self, _event: tk.Event | None = None) -> None:
        self.populate(self._rows, self._username)
        try:
            self.canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _on_scroll(self, event: tk.Event) -> None:
        number = getattr(event, "num", None)
        if number == 4:
            delta = -1
        elif number == 5:
            delta = 1
        else:
            delta = -1 if getattr(event, "delta", 0) > 0 else 1
        self.canvas.yview_scroll(delta, "units")


class FlatSlider(tk.Canvas):
    """Minimal horizontal slider used for the preview scrubber and volume."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_change: Callable[[float, bool], None],
        height: int = 22,
        width: int | None = None,
        enabled: bool = False,
    ) -> None:
        self._parent_bg = _widget_bg(parent)
        super().__init__(
            parent,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            height=height,
            width=width or 120,
            cursor="hand2" if enabled else "arrow",
        )
        self._on_change = on_change
        self._value = 0.0
        self._enabled = enabled
        self._dragging = False
        self._hovering = False
        self._fixed_height = height
        if width is not None:
            self.configure(width=width)
        self.bind("<Configure>", lambda _event: self._redraw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_motion)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def value(self) -> float:
        return self._value

    def set_value(self, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if abs(clamped - self._value) < 0.001:
            return
        self._value = clamped
        self._redraw()

    def set_enabled(self, enabled: bool) -> None:
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if not enabled:
            self._dragging = False
        try:
            super().configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._redraw()

    def dragging(self) -> bool:
        return self._dragging

    def _on_enter(self, _event: tk.Event) -> None:
        self._hovering = True
        self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovering = False
        self._redraw()

    def _on_press(self, event: tk.Event) -> str:
        if not self._enabled:
            return "break"
        self._dragging = True
        self._update_from_x(int(event.x), final=False)
        return "break"

    def _on_motion(self, event: tk.Event) -> str:
        if not self._enabled or not self._dragging:
            return "break"
        self._update_from_x(int(event.x), final=False)
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        if not self._enabled or not self._dragging:
            return "break"
        self._dragging = False
        self._update_from_x(int(event.x), final=True)
        return "break"

    def _update_from_x(self, x: int, *, final: bool) -> None:
        width = max(1, self.winfo_width())
        pad = 7
        usable = max(1, width - 2 * pad)
        fraction = max(0.0, min(1.0, (x - pad) / usable))
        self._value = fraction
        self._redraw()
        self._on_change(fraction, final)

    def _redraw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        if height <= 1:
            height = self._fixed_height
        pad = 7
        mid = height / 2
        x1 = pad
        x2 = width - pad
        if x2 <= x1:
            return
        track_color = CARD_ALT if self._enabled else "#1A1F2A"
        fill_color = ACCENT if self._enabled else "#3B4252"
        knob_color = TEXT if self._hovering and self._enabled else (ACCENT if self._enabled else "#4B5466")
        self.create_line(x1, mid, x2, mid, width=4, fill=track_color, capstyle="round")
        pos = x1 + (x2 - x1) * self._value
        if self._value > 0.001:
            self.create_line(
                x1, mid, max(x1 + 0.5, pos), mid,
                width=4, fill=fill_color, capstyle="round",
            )
        if self._enabled or self._value > 0.001:
            radius = 5 if self._hovering or self._dragging else 4
            self.create_oval(
                pos - radius, mid - radius,
                pos + radius, mid + radius,
                fill=knob_color, outline="",
            )


class CoverGrid(tk.Frame):
    """Scrollable grid of reel covers with date labels and multi-select."""

    def __init__(
        self,
        parent: tk.Misc,
        app: "App",
        *,
        on_select: Callable[[], None],
        on_context: Callable[[tk.Event], None],
        on_scroll: Callable[[], None],
        on_activate: Callable[[str], None],
        tile_renderer: Callable[[tk.Canvas, str, int, int, int, bool], None]
        | None = None,
        on_tile_size_change: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=CARD_BG)
        self.app = app
        self._on_select = on_select
        self._on_context = on_context
        self._on_scroll = on_scroll
        self._on_activate = on_activate
        self._tile_renderer = tile_renderer
        self._on_tile_size_change = on_tile_size_change

        self._iids: list[str] = []
        self._index_by_iid: dict[str, int] = {}
        self._selected: set[str] = set()
        self._focus: str | None = None
        self._anchor: str | None = None
        self._press_iid: str | None = None
        self._drag_anchor: str | None = None
        self._drag_last: str | None = None
        self._drag_base: set[str] = set()
        self._drag_additive = False

        self._columns = 1
        self._tile = 150
        self._row_h = 186
        self._row_gap = GRID_ROW_GAP
        self._pad = GRID_PAD
        self._grid_gap = GRID_GAP
        self._grid_x0 = GRID_PAD
        self._total_h = 0
        self._redraw_after: str | None = None

        self.canvas = tk.Canvas(
            self,
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
            yscrollincrement=GRID_SCROLL_UNIT,
        )
        self.scrollbar = ttk.Scrollbar(
            self,
            orient="vertical",
            command=self._scrollbar_command,
            style="Vertical.TScrollbar",
        )
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_context_click)
        self.canvas.bind("<Button-2>", self._on_context_click)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)

    # -- data ---------------------------------------------------------------

    def set_items(self, iids: list[str]) -> None:
        top = 0.0
        try:
            top = self.canvas.yview()[0]
        except tk.TclError:
            pass
        self._iids = list(iids)
        self._index_by_iid = {iid: index for index, iid in enumerate(self._iids)}
        self._selected = {iid for iid in self._selected if iid in self._index_by_iid}
        if self._focus not in self._index_by_iid:
            self._focus = None
        if self._anchor not in self._index_by_iid:
            self._anchor = None
        self._redraw()
        if top:
            try:
                self.canvas.yview_moveto(top)
            except tk.TclError:
                pass
            self._redraw()

    def get_children(self) -> tuple[str, ...]:
        return tuple(self._iids)

    def exists(self, iid: str) -> bool:
        return iid in self._index_by_iid

    def index(self, iid: str) -> int:
        return self._index_by_iid[iid]

    def selection(self) -> tuple[str, ...]:
        return tuple(iid for iid in self._iids if iid in self._selected)

    def selection_set(self, *iids: str) -> None:
        self._selected = {iid for iid in iids if iid in self._index_by_iid}
        if self._focus not in self._index_by_iid:
            self._focus = None
        self._redraw()

    def selection_remove(self, *iids: str) -> None:
        if not iids:
            return
        removed = set(iids)
        self._selected -= removed
        if self._focus in removed:
            self._focus = None
        self._redraw()

    def focus(self, iid: str | None = None) -> None:
        if iid is None:
            return
        if iid in self._index_by_iid:
            self._focus = iid
            self._anchor = iid
            self._redraw()

    def see(self, iid: str) -> None:
        idx = self._index_by_iid.get(iid)
        if idx is None or self._row_h <= 0:
            return
        row = idx // max(1, self._columns)
        top = self._pad + row * (self._row_h + self._row_gap)
        height = max(1, self.canvas.winfo_height())
        scrollable = max(1, self._total_h - height)
        try:
            self.canvas.yview_moveto(max(0.0, min(1.0, top / scrollable)))
        except tk.TclError:
            return
        self._redraw()

    def visible_iids(self, limit: int = 24) -> list[str]:
        if not self._iids or self._row_h <= 0:
            return []
        height = max(1, self.canvas.winfo_height())
        top = self.canvas.canvasy(0)
        bottom = top + height
        stride = self._row_h + self._row_gap
        first = max(0, int((top - self._pad) // stride))
        last = int((bottom - self._pad) // stride)
        visible: list[str] = []
        for row in range(first, last + 1):
            for col in range(self._columns):
                idx = row * self._columns + col
                if idx >= len(self._iids):
                    break
                visible.append(self._iids[idx])
                if len(visible) >= limit:
                    return visible
        return visible

    def redraw(self) -> None:
        self._redraw()

    # -- layout / drawing ---------------------------------------------------

    def _on_configure(self, _event: tk.Event) -> None:
        if self._redraw_after is not None:
            try:
                self.canvas.after_cancel(self._redraw_after)
            except tk.TclError:
                pass
        self._redraw_after = self.canvas.after(20, self._redraw)

    def _redraw(self) -> None:
        self._redraw_after = None
        canvas = self.canvas
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        canvas.delete("all")
        if width <= 1:
            return
        if not self._iids:
            self._total_h = 0
            canvas.configure(scrollregion=(0, 0, width, max(1, height)))
            return
        pad = GRID_PAD
        gap = GRID_GAP
        columns = max(1, min(5, int((width - 2 * pad + gap) // (GRID_MIN_TILE + gap))))
        tile = max(96, int((width - 2 * pad - (columns - 1) * gap) // columns))
        if tile != self._tile:
            if self._on_tile_size_change is not None:
                self._on_tile_size_change()
            else:
                self.app._clear_grid_caches()
        row_h = tile + GRID_LABEL_H
        self._columns = columns
        self._tile = tile
        self._row_h = row_h
        self._row_gap = GRID_ROW_GAP
        self._pad = pad
        self._grid_gap = gap
        self._grid_x0 = max(pad, (width - (columns * tile + (columns - 1) * gap)) // 2)
        count = len(self._iids)
        rows = (count + columns - 1) // columns
        stride = row_h + GRID_ROW_GAP
        total_h = pad + rows * row_h + max(0, rows - 1) * GRID_ROW_GAP + pad
        self._total_h = max(total_h, height)
        canvas.configure(scrollregion=(0, 0, width, self._total_h))
        top = canvas.canvasy(0)
        bottom = top + max(1, height)
        first_row = max(0, int((top - pad) // stride))
        last_row = min(rows - 1, int((bottom - pad) // stride) + 1)
        for row in range(first_row, last_row + 1):
            for col in range(columns):
                idx = row * columns + col
                if idx >= count:
                    break
                x = self._grid_x0 + col * (tile + gap)
                y = pad + row * stride
                self._draw_tile(self._iids[idx], x, y, tile)

    def _draw_tile(self, iid: str, x: int, y: int, tile: int) -> None:
        if self._tile_renderer is not None:
            self._tile_renderer(
                self.canvas, iid, x, y, tile, iid in self._selected
            )
            return
        record = self.app._record_for_iid(iid)
        if record is None:
            return
        canvas = self.canvas
        code = str(record.get("shortcode") or "")
        selected = iid in self._selected
        sent = bool(code) and code in self.app.sent
        photo = self.app._grid_photo(record, tile)
        canvas.create_image(x, y, anchor="nw", image=photo)
        outline = ACCENT if selected else BORDER
        canvas.create_rectangle(
            x - 1,
            y - 1,
            x + tile,
            y + tile,
            outline=outline,
            width=3 if selected else 1,
        )
        if sent:
            radius = 5
            cx = x + tile - radius - 5
            cy = y + tile - radius - 5
            canvas.create_oval(
                cx - radius - 2,
                cy - radius - 2,
                cx + radius + 2,
                cy + radius + 2,
                fill=CARD_BG,
                outline="",
            )
            canvas.create_oval(
                cx - radius,
                cy - radius,
                cx + radius,
                cy + radius,
                fill=SUCCESS,
                outline="",
            )
        date_text, time_text = self.app._posted_parts(record)
        label_fg = SENT_FG if sent else TEXT
        sub_fg = SENT_FG if sent else MUTED
        text_y = y + tile + 5
        canvas.create_text(
            x,
            text_y,
            text=date_text,
            anchor="nw",
            fill=label_fg,
            font=(self.app.font_family, 9, "bold"),
        )
        if time_text:
            canvas.create_text(
                x,
                text_y + 15,
                text=time_text,
                anchor="nw",
                fill=sub_fg,
                font=(self.app.font_family, 8),
            )

    # -- selection / events -------------------------------------------------

    def _tile_at(self, x: int, y: int) -> str | None:
        if not self._iids or self._tile <= 0:
            return None
        cx = self.canvas.canvasx(x)
        cy = self.canvas.canvasy(y)
        stride = self._row_h + self._row_gap
        if cy < self._pad:
            return None
        row = int((cy - self._pad) // stride)
        if row < 0:
            return None
        row_top = self._pad + row * stride
        if cy > row_top + self._row_h:
            return None
        col = int((cx - self._grid_x0) // (self._tile + self._grid_gap))
        if col < 0 or col >= self._columns:
            return None
        col_left = self._grid_x0 + col * (self._tile + self._grid_gap)
        if cx > col_left + self._tile:
            return None
        idx = row * self._columns + col
        if idx < 0 or idx >= len(self._iids):
            return None
        return self._iids[idx]

    def _set_selection(self, new: set[str], *, notify: bool = True) -> None:
        filtered = {iid for iid in new if iid in self._index_by_iid}
        if filtered == self._selected:
            return
        self._selected = filtered
        self._redraw()
        if notify:
            self._on_select()

    def _select_range(
        self,
        start: str,
        end: str,
        *,
        additive: bool,
        base: set[str] | None = None,
    ) -> None:
        start_idx = self._index_by_iid.get(start)
        end_idx = self._index_by_iid.get(end)
        if start_idx is None or end_idx is None:
            return
        low, high = sorted((start_idx, end_idx))
        range_iids = {self._iids[i] for i in range(low, high + 1)}
        if additive:
            new = set(base if base is not None else self._selected) | range_iids
        else:
            new = range_iids
        self._focus = end
        self._set_selection(new)

    def _on_press(self, event: tk.Event) -> None:
        try:
            self.canvas.focus_set()
        except tk.TclError:
            pass
        iid = self._tile_at(event.x, event.y)
        state = int(getattr(event, "state", 0))
        shift = bool(state & 0x0001)
        ctrl = bool(state & 0x0004) or bool(state & 0x0008)
        self._press_iid = iid
        self._drag_last = iid
        self._drag_additive = ctrl or shift
        if iid is None:
            self._drag_anchor = None
            self._drag_base = set()
            if not ctrl and not shift:
                self._anchor = None
                self._set_selection(set())
            return
        self._drag_base = set(self._selected) if self._drag_additive else set()
        if shift and self._anchor in self._index_by_iid:
            self._drag_anchor = self._anchor
            self._select_range(self._anchor, iid, additive=ctrl)
        elif ctrl:
            self._drag_anchor = iid
            self._anchor = iid
            self._focus = iid
            new = set(self._selected)
            if iid in new:
                new.discard(iid)
            else:
                new.add(iid)
            self._set_selection(new)
        else:
            self._drag_anchor = iid
            self._anchor = iid
            self._focus = iid
            self._set_selection({iid})

    def _on_drag(self, event: tk.Event) -> None:
        if self._press_iid is None or self._drag_anchor is None:
            return
        y = event.y
        height = max(1, self.canvas.winfo_height())
        scrolled = False
        if y < 0:
            self.canvas.yview_scroll(-2, "units")
            scrolled = True
            y = 1
        elif y >= height:
            self.canvas.yview_scroll(2, "units")
            scrolled = True
            y = height - 2
        iid = self._tile_at(event.x, y)
        if iid is None:
            if scrolled:
                self._redraw()
            return
        if iid != self._drag_last:
            self._drag_last = iid
            self._select_range(
                self._drag_anchor,
                iid,
                additive=self._drag_additive,
                base=self._drag_base,
            )
        if scrolled:
            self._redraw()

    def _on_release(self, _event: tk.Event) -> None:
        self._press_iid = None
        self._drag_anchor = None
        self._drag_last = None
        self._drag_base = set()
        self._drag_additive = False

    def _on_double_click(self, event: tk.Event) -> str:
        iid = self._tile_at(event.x, event.y)
        if iid is None:
            return "break"
        if iid not in self._selected:
            self._anchor = iid
            self._focus = iid
            self._set_selection({iid})
        self._on_activate(iid)
        return "break"

    def _on_context_click(self, event: tk.Event) -> None:
        iid = self._tile_at(event.x, event.y)
        if iid is None:
            return
        if iid not in self._selected:
            self._anchor = iid
            self._focus = iid
            self._set_selection({iid})
        self._on_context(event)

    def _on_wheel(self, event: tk.Event) -> str:
        number = getattr(event, "num", None)
        if number == 4:
            delta = -1
        elif number == 5:
            delta = 1
        else:
            delta = -1 if getattr(event, "delta", 0) > 0 else 1
        self.canvas.yview_scroll(delta * 3, "units")
        self._redraw()
        self._on_scroll()
        return "break"

    def _scrollbar_command(self, *args: Any) -> None:
        self.canvas.yview(*args)
        self._redraw()
        self._on_scroll()


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"Sugar Scraper v{__version__}")
        self.root.geometry("1180x760")
        self.root.minsize(1040, 680)
        self.root.configure(bg=BG)

        self.queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.busy = False
        self.rows: list[dict[str, Any]] = []
        self.username = DEFAULT_USERNAME
        self.sort_desc = True
        self.sent: set[str] = set()
        self.sent_filter = "all"
        self.date_filter: date | None = None
        self._shown_count = 0
        self._query_active = False
        self.update_available: updater.Release | None = None
        self.update_button: PillButton | None = None
        self.installed = updater.is_installed()
        self._thumb_state_cache: dict[tuple[str, bool, bool], ImageTk.PhotoImage] = {}
        self._thumb_base_cache: dict[str, Image.Image] = {}
        self._grid_base_cache: dict[tuple[str, int], Image.Image] = {}
        self._grid_photo_cache: dict[tuple[str, int, bool], ImageTk.PhotoImage] = {}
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
        self._drag_anchor: str | None = None
        self._drag_last: str | None = None
        self._drag_base: set[str] = set()
        self._drag_additive = False
        self.calendar_window: tk.Toplevel | None = None
        self.window_calendar: CalendarPanel | None = None
        self.calendar_visible = False
        self._calendar_auto_hidden = False
        self._calendar_enabled = False
        self._calendar_restore_width: int | None = None
        self._calendar_open_width = 0
        self._calendar_counts_cache: dict[date, int] = {}
        self._calendar_urls_by_day: dict[date, list[str]] = {}
        self._compacting = False
        self._clipboard_slot: Path | None = None
        self._notice_after: str | None = None
        self._closing = False
        try:
            clipboard.cleanup_stale()
        except Exception:
            pass
        try:
            preview_video.cleanup_stale()
        except Exception:
            pass
        self._preview_video_slot: Path | None = None
        self._preview_video_code: str | None = None
        self._preview_video_target_code: str | None = None
        self._preview_video_loading_code: str | None = None
        self._preview_video_request = 0
        self._preview_video_playing = False
        self._preview_video_paused = False
        self._preview_video_proc: subprocess.Popen[bytes] | None = None
        self._preview_video_lock = threading.Lock()
        self._preview_video_stop: threading.Event | None = None
        self._preview_video_thread: threading.Thread | None = None
        self._preview_video_frames: queue.Queue[bytes] | None = None
        self._preview_video_size = (0, 0)
        self._preview_video_after: str | None = None
        self._preview_video_path: Path | None = None
        self._preview_video_duration = 0.0
        self._preview_video_start = 0.0
        self._preview_video_frames_shown = 0
        self._preview_video_eof: threading.Event | None = None
        self._preview_audio_available = preview_audio.available()
        self._preview_audio: Any = None
        self._preview_video_muted = False
        self._preview_video_volume = 0.8
        self._preview_volume_after: str | None = None
        self._preview_scrubbing = False
        self._main_view = "reels"
        self._downloads_filter_kind = "all"
        self._downloads_filter_account: str | None = None
        self._downloads_sort_desc = True
        self._downloads_files: list[dict[str, Any]] = []
        self._downloads_meta: dict[tuple[str, str], dict[str, Any]] = {}
        self._downloads_by_iid: dict[str, dict[str, Any]] = {}
        self._downloads_nav_buttons: dict[tuple[str, Any], PillButton] = {}
        self._downloads_notice_after: str | None = None
        self._downloads_calendar_visible = False
        self._downloads_calendar_auto_hidden = False
        self._downloads_date_filter: date | None = None
        self._download_thumb_base_cache: dict[tuple[str, int], Image.Image] = {}
        self._download_thumb_photo_cache: dict[tuple[str, int], ImageTk.PhotoImage] = {}
        self._download_placeholder_cache: dict[tuple[str, int], Image.Image] = {}
        self._download_thumb_lock = threading.Lock()
        self._download_thumb_pending: set[tuple[str, str]] = set()
        self._download_thumb_queue: queue.Queue[
            tuple[tuple[str, str], Path, Path]
        ] = queue.Queue()
        self._download_thumb_worker: threading.Thread | None = None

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
        self._preview_box = (220, 280)
        self._preview_placeholder = self._placeholder(self._preview_box)
        self._preview_photo = self._preview_placeholder
        self.search_var = tk.StringVar()

        self._build()
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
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
            rowheight=82,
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
            font=(self.font_family, 8, "bold"),
            padding=(10, 10),
        )
        style.map(
            "Reels.Treeview.Heading",
            background=[("active", HOVER)],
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
            fill="#39445A",
        )
        return ImageTk.PhotoImage(image)

    def _button(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        *,
        kind: str = "secondary",
        anchor: str = "center",
        height: int = 36,
        padding: int = 14,
        font: tuple[Any, ...] | None = None,
    ) -> PillButton:
        return PillButton(
            parent,
            text,
            command,
            kind=kind,
            height=height,
            padding=padding,
            font=font or (self.font_family, 10),
        )

    @staticmethod
    def _separator(parent: tk.Misc, color: str = BORDER) -> tk.Frame:
        return tk.Frame(parent, bg=color, height=1)

    def _section_label(self, parent: tk.Misc, text: str) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            bg=_widget_bg(parent),
            fg=FAINT,
            font=(self.font_family, 8, "bold"),
            anchor="w",
        )

    # --------------------------------------------------------------------- build

    def _build(self) -> None:
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        self.sidebar = tk.Frame(shell, bg=SIDEBAR_BG, width=SIDEBAR_WIDTH)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self._sidebar_collapsed = False
        self._sidebar_auto_collapsed = False

        main = tk.Frame(shell, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        self._build_sidebar(self.sidebar)
        self._build_main(main)

    def _build_sidebar(self, sidebar: tk.Frame) -> None:
        self.sidebar_expanded = tk.Frame(sidebar, bg=SIDEBAR_BG)
        self.sidebar_expanded.pack(fill="both", expand=True)
        inner = tk.Frame(self.sidebar_expanded, bg=SIDEBAR_BG)
        inner.pack(fill="both", expand=True, padx=18, pady=20)

        brand = tk.Frame(inner, bg=SIDEBAR_BG)
        brand.pack(fill="x")
        tk.Label(
            brand,
            text="Sugar",
            bg=SIDEBAR_BG,
            fg=TEXT,
            font=(self.font_family, 16, "bold"),
        ).pack(side="left")
        tk.Label(
            brand,
            text="Scraper",
            bg=SIDEBAR_BG,
            fg=ACCENT,
            font=(self.font_family, 16, "bold"),
        ).pack(side="left", padx=(5, 0))
        self.sidebar_collapse_button = self._button(
            brand,
            "☰",
            self.toggle_sidebar,
            kind="ghost",
            height=28,
            padding=6,
            font=(self.font_family, 12, "bold"),
        )
        self.sidebar_collapse_button.pack(side="right")

        self._section_label(inner, "ACCOUNT").pack(fill="x", pady=(22, 6))
        profile = tk.Frame(
            inner,
            bg=CARD_ALT,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        profile.pack(fill="x")
        tk.Label(
            profile,
            text="@",
            bg=CARD_ALT,
            fg=MUTED,
            font=(self.font_family, 10, "bold"),
        ).pack(side="left", padx=(10, 2), pady=9)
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
        self.profile_entry.pack(side="left", fill="x", expand=True, pady=9)
        self.profile_entry.bind("<Return>", self._on_username_submit)
        self.profile_entry.bind("<KP_Enter>", self._on_username_submit)
        self.profile_load_button = self._button(
            profile,
            "Load",
            self._on_username_submit,
            kind="ghost",
            height=28,
            padding=10,
            font=(self.font_family, 8, "bold"),
        )
        self.profile_load_button.pack(side="right", padx=(4, 6), pady=6)

        self._section_label(inner, "CAPTURE").pack(fill="x", pady=(18, 6))
        self.sync_button = self._button(
            inner,
            "Sync new reels",
            self.on_sync,
            kind="primary",
            height=40,
            font=(self.font_family, 10, "bold"),
        )
        self.sync_button.pack(fill="x")
        self.login_button = self._button(
            inner,
            "Log in / refresh session",
            self.on_login,
            height=34,
            font=(self.font_family, 9),
        )
        self.login_button.pack(fill="x", pady=(8, 0))
        self.fetch_previews_button = self._button(
            inner,
            "Fetch previews",
            self.on_fetch_previews,
            height=34,
            font=(self.font_family, 9),
        )
        self.fetch_previews_button.pack(fill="x", pady=(8, 0))

        self._section_label(inner, "LIBRARY").pack(fill="x", pady=(18, 6))
        self.reels_button = PillButton(
            inner,
            "Reels",
            self.show_reels_view,
            kind="tab",
            height=34,
            padding=14,
            font=(self.font_family, 9, "bold"),
            active=True,
        )
        self.reels_button.pack(fill="x", pady=(0, 6))
        self.downloads_button = PillButton(
            inner,
            "Downloads",
            self.toggle_downloads_view,
            kind="tab",
            height=34,
            padding=14,
            font=(self.font_family, 9, "bold"),
        )
        self.downloads_button.pack(fill="x")

        tk.Frame(inner, bg=BORDER, height=1).pack(fill="x", pady=(18, 14))
        self._section_label(inner, "CALENDAR").pack(fill="x", pady=(0, 6))
        self.calendar_button = PillButton(
            inner,
            "Show calendar",
            self.toggle_calendar_panel,
            kind="calendar",
            height=34,
            padding=14,
            font=(self.font_family, 9, "bold"),
        )
        self.calendar_button.pack(fill="x")

        tk.Frame(inner, bg=SIDEBAR_BG).pack(fill="both", expand=True)

        if self.installed:
            self.update_button = self._button(
                inner,
                "Check for updates",
                self.on_check_updates,
                kind="ghost",
                height=32,
                font=(self.font_family, 9),
            )
            self.update_button.pack(fill="x", pady=(0, 8))

        tk.Label(
            inner,
            text=f"v{__version__}",
            bg=SIDEBAR_BG,
            fg=FAINT,
            font=(self.font_family, 8),
            anchor="w",
        ).pack(fill="x")

        self.sidebar_collapsed_frame = tk.Frame(sidebar, bg=SIDEBAR_BG)
        self.sidebar_expand_button = self._button(
            self.sidebar_collapsed_frame,
            "☰",
            self.toggle_sidebar,
            kind="ghost",
            height=32,
            padding=6,
            font=(self.font_family, 12, "bold"),
        )
        self.sidebar_expand_button.pack(pady=(20, 0))
        self.downloads_rail_button = self._button(
            self.sidebar_collapsed_frame,
            "Files",
            self.toggle_downloads_view,
            kind="tab",
            height=34,
            padding=6,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_rail_button.pack(fill="x", padx=8, pady=(12, 0))
        tk.Frame(
            self.sidebar_collapsed_frame, bg=BORDER, height=1
        ).pack(fill="x", padx=10, pady=(12, 10))
        self.calendar_rail_button = self._button(
            self.sidebar_collapsed_frame,
            "Cal",
            self.toggle_calendar_panel,
            kind="calendar",
            height=34,
            padding=6,
            font=(self.font_family, 8, "bold"),
        )
        self.calendar_rail_button.pack(fill="x", padx=8)

    def _sidebar_effective_width(self) -> int:
        if self._sidebar_collapsed:
            return SIDEBAR_COLLAPSED_WIDTH
        return SIDEBAR_WIDTH

    def _apply_sidebar_state(self) -> None:
        if self._sidebar_collapsed:
            self.sidebar_expanded.pack_forget()
            self.sidebar_collapsed_frame.pack(fill="both", expand=True)
        else:
            self.sidebar_collapsed_frame.pack_forget()
            self.sidebar_expanded.pack(fill="both", expand=True)
        try:
            self.sidebar.configure(width=self._sidebar_effective_width())
        except tk.TclError:
            pass

    def toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._sidebar_auto_collapsed = False
        self._apply_sidebar_state()
        self.root.after_idle(self._relayout_after_sidebar)

    def _relayout_after_sidebar(self) -> None:
        try:
            self.root.update_idletasks()
        except tk.TclError:
            return
        if self._main_view == "downloads":
            return
        self._layout_panes(self.list_content.winfo_width())

    def _on_root_configure(self, event: tk.Event) -> None:
        if event.widget is not self.root:
            return
        width = int(event.width)
        if width < 400:
            return
        narrow = width < SIDEBAR_AUTO_COLLAPSE_WIDTH
        if narrow and not self._sidebar_collapsed:
            self._sidebar_collapsed = True
            self._sidebar_auto_collapsed = True
            self._apply_sidebar_state()
            self.root.after_idle(self._relayout_after_sidebar)
        elif not narrow and self._sidebar_auto_collapsed:
            self._sidebar_collapsed = False
            self._sidebar_auto_collapsed = False
            self._apply_sidebar_state()
            self.root.after_idle(self._relayout_after_sidebar)

    def _build_main(self, main: tk.Frame) -> None:
        self.main_frame = main
        header = tk.Frame(main, bg=BG)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 12))
        header.grid_columnconfigure(0, weight=1)
        self.main_header = header

        title_block = tk.Frame(header, bg=BG)
        title_block.grid(row=0, column=0, sticky="w")
        self.main_title_label = tk.Label(
            title_block,
            text="Reels",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 26, "bold"),
            anchor="w",
        )
        self.main_title_label.pack(anchor="w")
        self.status_label = tk.Label(
            title_block,
            text="",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 10),
            anchor="w",
        )
        self.status_label.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(header, bg=BG)
        right.grid(row=0, column=1, sticky="e")
        self.header_right = right

        search = tk.Frame(
            right,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.search_frame = search
        search.pack(side="left", pady=(4, 0))
        tk.Label(
            search,
            text="Search",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.font_family, 9),
        ).pack(side="left", padx=(12, 4))
        self.search_entry = tk.Entry(
            search,
            textvariable=self.search_var,
            bg=CARD_BG,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=24,
            font=(self.font_family, 10),
        )
        self.search_entry.pack(side="left", pady=8)
        self.search_var.trace_add("write", lambda *_args: self._on_search())
        self.search_clear_button = PillButton(
            search,
            "×",
            self.clear_search,
            kind="quiet",
            height=24,
            padding=8,
            font=(self.font_family, 10, "bold"),
        )
        self.search_clear_button.pack(side="left", padx=(2, 6), pady=3)

        self.refresh_button = self._button(
            right,
            "Refresh",
            self.refresh,
            height=34,
            padding=14,
            font=(self.font_family, 9, "bold"),
        )
        self.refresh_button.pack(side="left", padx=(10, 0), pady=(4, 0))

        content = tk.Frame(main, bg=BG)
        content.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 10))
        content.bind("<Configure>", self._on_content_configure)
        self.list_content = content
        self.main_content = content

        self.list_pane = tk.Frame(content, bg=BG, width=600)
        self.list_pane.pack(side="left", fill="y")
        self.list_pane.pack_propagate(False)
        self.calendar_pane = tk.Frame(
            content,
            bg=CARD_BG,
            width=CALENDAR_PANE_MIN,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.calendar_pane.pack_propagate(False)
        self.preview_pane = tk.Frame(content, bg=BG)
        self.preview_pane.pack(side="left", fill="both", expand=True, padx=(PREVIEW_GAP, 0))

        self._build_list_card(self.list_pane)
        self._build_preview_card(self.preview_pane)
        self._build_log(main)
        self._build_downloads_view(main)

        self.dock_calendar = CalendarPanel(
            self.calendar_pane, self, docked=True
        )

    def _on_content_configure(self, event: tk.Event) -> None:
        self._layout_panes(int(event.width))

    def _on_list_header_configure(self, event: tk.Event) -> None:
        wrapped = int(event.width) < LIST_HEADER_WIDE_WIDTH
        if wrapped == self._list_header_wrapped:
            return
        self._list_header_wrapped = wrapped
        left = self.list_header_left
        right = self.list_header_right
        left.pack_forget()
        right.pack_forget()
        if wrapped:
            left.pack(side="top", anchor="w")
            right.pack(side="top", anchor="w", pady=(6, 0))
        else:
            left.pack(side="left")
            right.pack(side="right")

    @staticmethod
    def _calendar_required_width() -> int:
        return (
            LIST_PANE_MIN
            + PREVIEW_PANE_MIN
            + CALENDAR_PANE_MIN
            + PREVIEW_GAP
            + CALENDAR_GAP
        )

    def _set_calendar_buttons_active(self, active: bool) -> None:
        try:
            self.calendar_button.configure(
                active=active,
                text="Hide calendar" if active else "Show calendar",
            )
        except (AttributeError, tk.TclError):
            pass
        try:
            self.calendar_rail_button.configure(active=active)
        except (AttributeError, tk.TclError):
            pass

    def _dock_calendar(self) -> None:
        self._calendar_enabled = True
        self.calendar_visible = True
        self.calendar_pane.pack(
            side="left",
            fill="y",
            padx=(0, CALENDAR_GAP),
            before=self.list_pane,
        )
        self._update_calendar_button_active()
        self.dock_calendar.populate(self.rows, self.username)

    def _auto_hide_calendar(self) -> None:
        self._calendar_auto_hidden = True
        self.calendar_visible = False
        self.calendar_pane.pack_forget()
        self._update_calendar_button_active()
        try:
            self.root.minsize(1040, 680)
        except tk.TclError:
            pass

    def _layout_panes(self, total: int) -> None:
        """Size the panes for the content width.

        The calendar hides itself when the window is too narrow to keep the
        preview readable, and comes back when there is room again.
        """
        required = self._calendar_required_width()
        if (
            not self.calendar_visible
            and self._calendar_auto_hidden
            and self.calendar_window is None
        ):
            if total >= required:
                self._calendar_auto_hidden = False
                self._dock_calendar()
        if self.calendar_visible:
            if total < required:
                self._auto_hide_calendar()
            else:
                usable = max(0, total - PREVIEW_GAP - CALENDAR_GAP)
                # The calendar only asks for the width its month grid needs;
                # the tile grid keeps the majority of the remaining space.
                list_floor = max(LIST_PANE_MIN, int(usable * 0.55))
                preview_w = min(
                    PREVIEW_PANE_MAX,
                    max(PREVIEW_PANE_MIN, usable - list_floor - CALENDAR_PANE_MIN),
                )
                calendar_w = _calendar_pane_width(usable - preview_w - list_floor)
                list_w = max(
                    LIST_PANE_MIN,
                    min(LIST_PANE_MAX, usable - calendar_w - preview_w),
                )
                self._set_pane_width(self.list_pane, list_w)
                self._set_pane_width(self.calendar_pane, calendar_w)
                return
        available = max(0, total - PREVIEW_GAP)
        preview_w = min(
            PREVIEW_PANE_MAX,
            max(PREVIEW_PANE_MIN, available - LIST_PANE_MIN),
        )
        list_w = max(LIST_PANE_MIN, available - preview_w)
        list_w = min(LIST_PANE_MAX, list_w)
        self._set_pane_width(self.list_pane, list_w)

    @staticmethod
    def _set_pane_width(pane: tk.Frame, width: int) -> None:
        try:
            current = int(pane.cget("width"))
        except (TypeError, ValueError, tk.TclError):
            current = -1
        if abs(current - width) >= 2:
            pane.configure(width=width)

    def _build_list_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.pack(fill="both", expand=True)

        top = tk.Frame(card, bg=CARD_BG)
        top.pack(fill="x", padx=10, pady=(14, 10))
        self.list_header = top
        self._list_header_wrapped = False
        top.bind("<Configure>", self._on_list_header_configure)

        left = tk.Frame(top, bg=CARD_BG)
        left.pack(side="left")
        self.list_header_left = left
        self.sort_button = self._button(
            left,
            "Newest",
            self.toggle_sort,
            height=28,
            padding=6,
            font=(self.font_family, 8, "bold"),
        )
        self.sort_button.pack(side="left")

        self.filter_buttons: dict[str, PillButton] = {}
        for index, value in enumerate(SENT_FILTERS):
            button = PillButton(
                left,
                SENT_FILTER_LABELS[value],
                lambda selected=value: self.set_sent_filter(selected),
                kind="tab",
                height=28,
                padding=6,
                font=(self.font_family, 8, "bold"),
            )
            button.pack(side="left", padx=(2 if index else 4, 0))
            self.filter_buttons[value] = button

        self.date_chip = PillButton(
            self.header_right,
            "",
            self.clear_date_filter,
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )

        right = tk.Frame(top, bg=CARD_BG)
        right.pack(side="right")
        self.list_header_right = right
        self.select_all_button = self._button(
            right,
            "Select all",
            self.select_all,
            kind="ghost",
            height=28,
            padding=6,
            font=(self.font_family, 8, "bold"),
        )
        self.select_all_button.pack(side="left")
        self.list_sent_button = self._button(
            right,
            "Mark sent",
            self.toggle_selected_sent,
            kind="soft",
            height=28,
            padding=6,
            font=(self.font_family, 8, "bold"),
        )
        self.list_sent_button.pack(side="left", padx=(2, 0))
        self.list_sent_button.configure(state="disabled")

        self._separator(card).pack(fill="x")

        tree_frame = tk.Frame(card, bg=CARD_BG)
        tree_frame.pack(fill="both", expand=True, padx=1, pady=(1, 1))
        self.grid = CoverGrid(
            tree_frame,
            self,
            on_select=self._on_select,
            on_context=self._on_grid_context,
            on_scroll=self._on_grid_scroll,
            on_activate=self._on_grid_activate,
        )
        self.grid.pack(fill="both", expand=True)
        self.grid.canvas.bind("<Control-c>", self._copy_selected_url)
        self.grid.canvas.bind("<Control-C>", self._copy_selected_url)
        self.grid.canvas.bind("<Control-a>", lambda _event: self.select_all())
        self.grid.canvas.bind("<Control-A>", lambda _event: self.select_all())
        self.grid.canvas.bind("<Escape>", lambda _event: self.clear_selection())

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
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Mark as sent", command=self.mark_selected_sent)
        self._context_menu.add_command(label="Mark as unsent", command=self.mark_selected_unsent)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Download video", command=self.on_download)
        self._context_menu.add_command(label="Download audio", command=self.on_download_audio)
        self._context_menu.add_command(label="Copy video", command=self.on_copy_video)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Open on Instagram", command=self.on_open_reel)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="Select all", command=self.select_all)
        self._context_menu.add_command(label="Clear selection", command=self.clear_selection)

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
        card.pack(fill="both", expand=True)

        inner = tk.Frame(card, bg=CARD_BG)
        inner.pack(fill="both", expand=True, padx=18, pady=16)

        head = tk.Frame(inner, bg=CARD_BG)
        head.pack(fill="x")
        self._section_label(head, "PREVIEW").pack(side="left")
        self.selection_label = tk.Label(
            head,
            text="Nothing selected",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.font_family, 8, "bold"),
            anchor="e",
        )
        self.selection_label.pack(side="right")

        self.preview_media = tk.Frame(inner, bg=CARD_ALT)
        self.preview_media.pack(pady=(12, 10))
        self.preview_image_label = tk.Label(
            self.preview_media,
            bg=CARD_ALT,
            bd=0,
            image=self._preview_placeholder,
            cursor="hand2",
        )
        self.preview_image_label.pack()
        self.preview_image_label.bind(
            "<Button-1>", lambda _event: self.toggle_preview_play()
        )

        scrub_row = tk.Frame(inner, bg=CARD_BG)
        scrub_row.pack(fill="x")
        self.preview_scrubber = FlatSlider(
            scrub_row,
            on_change=self._on_scrub_change,
            height=22,
        )
        self.preview_scrubber.pack(side="left", fill="x", expand=True)
        self.preview_time_label = tk.Label(
            scrub_row,
            text="0:00 / 0:00",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.mono_family, 8),
            anchor="e",
        )
        self.preview_time_label.pack(side="right", padx=(8, 0))

        controls = tk.Frame(inner, bg=CARD_BG)
        controls.pack(fill="x", pady=(6, 0))
        self.preview_play_button = PillButton(
            controls,
            "▶ Play",
            self.toggle_preview_play,
            kind="soft",
            height=28,
            padding=10,
            font=(self.font_family, 8, "bold"),
        )
        self.preview_play_button.pack(side="left")
        self.preview_sound_button = PillButton(
            controls,
            "Sound on",
            self.toggle_preview_sound,
            kind="ghost",
            height=28,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.preview_sound_button.pack(side="right")
        self.preview_volume_slider = FlatSlider(
            controls,
            on_change=self._on_volume_change,
            height=22,
            width=82,
        )
        self.preview_volume_slider.pack(side="right", padx=(6, 2))
        self.preview_volume_slider.set_value(self._preview_video_volume)

        self.preview_date = tk.Label(
            inner,
            text="No reel selected",
            bg=CARD_BG,
            fg=TEXT,
            font=(self.font_family, 14, "bold"),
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
        self.preview_note.pack(fill="x", pady=(4, 6))

        self.preview_url = tk.Label(
            inner,
            text="",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.mono_family, 8),
            justify="left",
            anchor="w",
            wraplength=260,
        )
        self.preview_url.pack(fill="x")

        self._separator(inner).pack(fill="x", pady=(14, 12))

        primary_row = tk.Frame(inner, bg=CARD_BG)
        primary_row.pack(fill="x")
        primary_row.grid_columnconfigure(0, weight=2)
        primary_row.grid_columnconfigure(1, weight=1)
        self.copy_video_button = self._button(
            primary_row,
            "Copy video",
            self.on_copy_video,
            kind="primary",
            height=38,
            padding=14,
            font=(self.font_family, 10, "bold"),
        )
        self.copy_video_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.download_button = self._button(
            primary_row,
            "Download video",
            self.on_download,
            height=38,
            padding=10,
            font=(self.font_family, 9, "bold"),
        )
        self.download_button.grid(row=0, column=1, sticky="ew")

        row = tk.Frame(inner, bg=CARD_BG)
        row.pack(fill="x", pady=(8, 0))
        for col in range(3):
            row.grid_columnconfigure(col, weight=1, uniform="preview_actions")
        self.download_audio_button = self._button(
            row,
            "Audio",
            self.on_download_audio,
            height=32,
            padding=8,
            font=(self.font_family, 9, "bold"),
        )
        self.download_audio_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.copy_button = self._button(
            row,
            "Copy link",
            self._copy_selected_url,
            height=32,
            padding=8,
            font=(self.font_family, 9, "bold"),
        )
        self.copy_button.grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.sent_action_button = self._button(
            row,
            "Mark sent",
            self.toggle_selected_sent,
            height=32,
            padding=8,
            font=(self.font_family, 9, "bold"),
        )
        self.sent_action_button.grid(row=0, column=2, sticky="ew")

        footer = tk.Frame(inner, bg=CARD_BG)
        footer.pack(fill="x", pady=(8, 0))
        for col in range(2):
            footer.grid_columnconfigure(col, weight=1, uniform="preview_footer")
        self.preview_fetch_button = self._button(
            footer,
            "Fetch preview",
            self.on_fetch_selected_preview,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.preview_fetch_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.open_button = self._button(
            footer,
            "Open on Instagram",
            self.on_open_reel,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.open_button.grid(row=0, column=1, sticky="ew")

        for button in (
            self.download_button,
            self.copy_video_button,
            self.download_audio_button,
            self.copy_button,
            self.sent_action_button,
            self.preview_fetch_button,
            self.preview_play_button,
            self.preview_sound_button,
            self.open_button,
        ):
            button.configure(state="disabled")

        inner.bind("<Configure>", self._on_preview_resize)

    def _build_log(self, main: tk.Frame) -> None:
        card = tk.Frame(
            main,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 18))
        self.main_log_card = card

        self._log_grip_active = False
        self._log_resizing = False
        self._log_drag_start_y = 0
        self._log_drag_start_h = 0
        self._log_max_h = 400
        self.log_grip = tk.Canvas(
            card,
            height=10,
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
            cursor="sb_v_double_arrow",
        )
        self.log_grip.pack(fill="x")
        self.log_grip.bind("<Configure>", self._draw_log_grip)
        self.log_grip.bind("<Button-1>", self._start_log_resize)
        self.log_grip.bind("<B1-Motion>", self._drag_log_resize)
        self.log_grip.bind("<ButtonRelease-1>", self._end_log_resize)
        self.log_grip.bind("<Enter>", self._log_grip_enter)
        self.log_grip.bind("<Leave>", self._log_grip_leave)

        head = tk.Frame(card, bg=CARD_BG)
        head.pack(fill="x", padx=16, pady=(0, 8))
        self._section_label(head, "ACTIVITY").pack(side="left")
        self.log_toggle_button = PillButton(
            head,
            "Hide",
            self.toggle_log,
            kind="quiet",
            height=26,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.log_toggle_button.pack(side="right")
        clear = PillButton(
            head,
            "Clear",
            self.clear_log,
            kind="quiet",
            height=26,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        clear.pack(side="right", padx=(0, 4))

        self._separator(card).pack(fill="x")
        line_height = tkfont.Font(font=(self.mono_family, 9)).metrics("linespace")
        self._log_height = max(70, int(line_height) * 4 + 20)
        self.log_body = tk.Frame(card, bg=CARD_BG, height=self._log_height)
        self.log_body.pack(fill="x")
        self.log_body.pack_propagate(False)
        self.log = tk.Text(
            self.log_body,
            height=4,
            bg=LOG_BG,
            fg=MUTED,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            highlightbackground=LOG_BG,
            highlightcolor=LOG_BG,
            selectbackground=SELECT_BG,
            selectforeground=TEXT,
            padx=14,
            pady=8,
            wrap="word",
            state="disabled",
            font=(self.mono_family, 9),
        )
        self.log.pack(fill="both", expand=True, padx=1, pady=(1, 1))

    # ------------------------------------------------------------- downloads view

    def _build_downloads_view(self, main: tk.Frame) -> None:
        view = tk.Frame(main, bg=BG)
        view.grid(
            row=0,
            column=0,
            rowspan=2,
            sticky="nsew",
            padx=24,
            pady=(18, 10),
        )
        view.grid_remove()
        self.downloads_view = view

        header = tk.Frame(view, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        title_block = tk.Frame(header, bg=BG)
        title_block.pack(side="left")
        tk.Label(
            title_block,
            text="Downloads",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 26, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.downloads_subtitle = tk.Label(
            title_block,
            text=str(browser.DOWNLOAD_DIR),
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 10),
            anchor="w",
        )
        self.downloads_subtitle.pack(anchor="w", pady=(2, 0))

        header_actions = tk.Frame(header, bg=BG)
        header_actions.pack(side="right")
        self.downloads_open_folder_button = self._button(
            header_actions,
            "Open folder",
            self.open_downloads_folder,
            kind="ghost",
            height=34,
            padding=12,
            font=(self.font_family, 9, "bold"),
        )
        self.downloads_open_folder_button.pack(side="left")
        self.downloads_refresh_button = self._button(
            header_actions,
            "Refresh",
            self.refresh_downloads_view,
            height=34,
            padding=14,
            font=(self.font_family, 9, "bold"),
        )
        self.downloads_refresh_button.pack(side="left", padx=(8, 0))
        self.downloads_back_button = self._button(
            header_actions,
            "Back to reels",
            self.show_reels_view,
            kind="ghost",
            height=34,
            padding=12,
            font=(self.font_family, 9, "bold"),
        )
        self.downloads_back_button.pack(side="left", padx=(8, 0))

        body = tk.Frame(view, bg=BG)
        body.pack(fill="both", expand=True)
        self.downloads_body = body
        body.bind("<Configure>", self._on_downloads_body_configure)

        nav_card = tk.Frame(
            body,
            bg=CARD_BG,
            width=DOWNLOADS_NAV_WIDTH,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        nav_card.pack(side="left", fill="y")
        nav_card.pack_propagate(False)
        nav_inner = tk.Frame(nav_card, bg=CARD_BG)
        nav_inner.pack(fill="both", expand=True, padx=12, pady=14)
        self._section_label(nav_inner, "MEDIA TYPE").pack(fill="x")
        self.downloads_type_nav = tk.Frame(nav_inner, bg=CARD_BG)
        self.downloads_type_nav.pack(fill="x", pady=(6, 0))
        self._section_label(nav_inner, "ACCOUNTS").pack(fill="x", pady=(16, 0))
        self.downloads_account_nav = tk.Frame(nav_inner, bg=CARD_BG)
        self.downloads_account_nav.pack(fill="x", pady=(6, 0))
        tk.Frame(nav_inner, bg=CARD_BG).pack(fill="both", expand=True)
        self.downloads_summary = tk.Label(
            nav_inner,
            text="",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 9),
            anchor="w",
            justify="left",
        )
        self.downloads_summary.pack(fill="x")

        self.downloads_calendar_pane = tk.Frame(
            body,
            bg=CARD_BG,
            width=CALENDAR_PANE_MIN,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.downloads_calendar_pane.pack_propagate(False)
        self.downloads_calendar = CalendarPanel(
            self.downloads_calendar_pane,
            self,
            docked=True,
            on_date_select=self._on_downloads_calendar_date,
            current_date_filter=lambda: self._downloads_date_filter,
            sort_desc=lambda: self._downloads_sort_desc,
            on_toggle_sort=self.toggle_downloads_sort,
            summary_prefix="Downloads",
            empty_status="Download reels to see their post dates.",
            show_popout=False,
        )
        list_card = tk.Frame(
            body,
            bg=CARD_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.downloads_list_card = list_card
        list_card.pack(
            side="left",
            fill="both",
            expand=True,
            padx=(DOWNLOADS_PANE_GAP, 0),
        )
        inner = tk.Frame(list_card, bg=CARD_BG)
        inner.pack(fill="both", expand=True, padx=14, pady=14)

        top = tk.Frame(inner, bg=CARD_BG)
        top.pack(fill="x")
        self.downloads_folder_label = tk.Label(
            top,
            text="All downloads",
            bg=CARD_BG,
            fg=TEXT,
            font=(self.font_family, 13, "bold"),
            anchor="w",
        )
        self.downloads_folder_label.pack(side="left")
        self.downloads_date_chip = PillButton(
            top,
            "",
            self.clear_downloads_date_filter,
            kind="soft",
            height=28,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        search = tk.Frame(
            top,
            bg=CARD_ALT,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        search.pack(side="right")
        tk.Label(
            search,
            text="Search",
            bg=CARD_ALT,
            fg=FAINT,
            font=(self.font_family, 9),
        ).pack(side="left", padx=(10, 4))
        self.downloads_search_var = tk.StringVar()
        self.downloads_search_entry = tk.Entry(
            search,
            textvariable=self.downloads_search_var,
            bg=CARD_ALT,
            fg=TEXT,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=20,
            font=(self.font_family, 10),
        )
        self.downloads_search_entry.pack(side="left", pady=7)
        self.downloads_search_var.trace_add(
            "write", lambda *_args: self._on_downloads_search()
        )
        self.downloads_search_clear = PillButton(
            search,
            "×",
            self.clear_downloads_search,
            kind="quiet",
            height=24,
            padding=8,
            font=(self.font_family, 10, "bold"),
        )
        self.downloads_search_clear.pack(side="left", padx=(2, 6), pady=3)

        actions = tk.Frame(inner, bg=CARD_BG)
        actions.pack(fill="x", pady=(10, 8))
        self.downloads_open_button = self._button(
            actions,
            "Open",
            self.on_downloads_open,
            kind="soft",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_open_button.pack(side="left")
        self.downloads_reveal_button = self._button(
            actions,
            "Reveal",
            self.on_downloads_reveal,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_reveal_button.pack(side="left", padx=(4, 0))
        self.downloads_copy_file_button = self._button(
            actions,
            "Copy file",
            self.on_downloads_copy_files,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_copy_file_button.pack(side="left", padx=(4, 0))
        self.downloads_copy_path_button = self._button(
            actions,
            "Copy path",
            self.on_downloads_copy_path,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_copy_path_button.pack(side="left", padx=(4, 0))
        self.downloads_copy_link_button = self._button(
            actions,
            "Copy link",
            self.on_downloads_copy_links,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_copy_link_button.pack(side="left", padx=(4, 0))
        self.downloads_delete_button = self._button(
            actions,
            "Delete",
            self.on_downloads_delete,
            kind="ghost",
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_delete_button.pack(side="left", padx=(4, 0))
        self.downloads_sort_button = self._button(
            actions,
            "Newest",
            self.toggle_downloads_sort,
            height=30,
            padding=8,
            font=(self.font_family, 8, "bold"),
        )
        self.downloads_sort_button.pack(side="right")

        self._separator(inner).pack(fill="x")

        self.downloads_list_area = tk.Frame(inner, bg=CARD_BG)
        self.downloads_list_area.pack(fill="both", expand=True, pady=(8, 0))

        self.downloads_grid = CoverGrid(
            self.downloads_list_area,
            self,
            on_select=self._on_downloads_select,
            on_context=self._on_downloads_context,
            on_scroll=self._on_downloads_scroll,
            on_activate=self._on_downloads_activate,
            tile_renderer=self._draw_download_tile,
            on_tile_size_change=self._clear_download_thumb_caches,
        )
        self.downloads_grid.pack(fill="both", expand=True)
        self.downloads_grid.canvas.bind(
            "<Control-c>", lambda _event: self.on_downloads_copy_links()
        )
        self.downloads_grid.canvas.bind(
            "<Control-a>", lambda _event: self.select_all_downloads()
        )
        self.downloads_grid.canvas.bind(
            "<Escape>", lambda _event: self.clear_downloads_selection()
        )
        self.downloads_grid.canvas.bind(
            "<Delete>", lambda _event: self.on_downloads_delete()
        )
        self.downloads_empty_label = tk.Label(
            self.downloads_list_area,
            text="No downloaded videos or audio yet.",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.font_family, 10),
            justify="center",
        )

        status_row = tk.Frame(inner, bg=CARD_BG)
        status_row.pack(fill="x", pady=(8, 0))
        self.downloads_status = tk.Label(
            status_row,
            text="",
            bg=CARD_BG,
            fg=FAINT,
            font=(self.font_family, 8),
            anchor="w",
        )
        self.downloads_status.pack(side="left")
        self.downloads_selection_label = tk.Label(
            status_row,
            text="",
            bg=CARD_BG,
            fg=MUTED,
            font=(self.font_family, 8, "bold"),
            anchor="e",
        )
        self.downloads_selection_label.pack(side="right")

        self.downloads_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=CARD_ALT,
            fg=TEXT,
            activebackground=HOVER,
            activeforeground=TEXT,
            bd=0,
        )
        self.downloads_menu.add_command(
            label="Open", command=self.on_downloads_open
        )
        self.downloads_menu.add_command(
            label="Show in folder", command=self.on_downloads_reveal
        )
        self.downloads_menu.add_separator()
        self.downloads_menu.add_command(
            label="Copy file", command=self.on_downloads_copy_files
        )
        self.downloads_menu.add_command(
            label="Copy path", command=self.on_downloads_copy_path
        )
        self.downloads_menu.add_command(
            label="Copy reel link", command=self.on_downloads_copy_links
        )
        self.downloads_menu.add_command(
            label="Open on Instagram", command=self.on_downloads_open_links
        )
        self.downloads_menu.add_separator()
        self.downloads_menu.add_command(
            label="Delete", command=self.on_downloads_delete
        )

    def _set_view_nav_active(self) -> None:
        downloads_active = self._main_view == "downloads"
        try:
            self.reels_button.configure(active=not downloads_active)
            self.downloads_button.configure(active=downloads_active)
            self.downloads_rail_button.configure(active=downloads_active)
        except (AttributeError, tk.TclError):
            pass
        self._update_calendar_button_active()

    def _update_calendar_button_active(self) -> None:
        if self._main_view == "downloads":
            active = self._downloads_calendar_visible
        else:
            active = self.calendar_visible
        self._set_calendar_buttons_active(active)

    def _downloads_calendar_min_width(self) -> int:
        return (
            DOWNLOADS_NAV_WIDTH
            + 2 * DOWNLOADS_PANE_GAP
            + CALENDAR_PANE_MIN
            + DOWNLOADS_GRID_MIN
        )

    def _layout_downloads_panes(self, total: int) -> None:
        if not self._downloads_calendar_visible:
            return
        available = total - DOWNLOADS_NAV_WIDTH - 2 * DOWNLOADS_PANE_GAP
        if available <= 0:
            return
        max_calendar = available - DOWNLOADS_GRID_MIN
        if max_calendar < CALENDAR_PANE_MIN:
            return
        desired = max(
            CALENDAR_PANE_MIN,
            min(max_calendar, int(available * 0.40)),
        )
        calendar_w = _calendar_pane_width(desired)
        calendar_w = max(CALENDAR_PANE_MIN, min(max_calendar, calendar_w))
        self._set_pane_width(self.downloads_calendar_pane, calendar_w)

    def _on_downloads_body_configure(self, event: tk.Event) -> None:
        width = int(event.width)
        if width < 200:
            return
        minimum = self._downloads_calendar_min_width()
        if self._downloads_calendar_visible and width < minimum:
            self._downloads_calendar_visible = False
            self._downloads_calendar_auto_hidden = True
            self.downloads_calendar_pane.pack_forget()
            self._update_calendar_button_active()
        elif (
            not self._downloads_calendar_visible
            and self._downloads_calendar_auto_hidden
            and self._main_view == "downloads"
            and width >= minimum
        ):
            self._downloads_calendar_auto_hidden = False
            self._downloads_calendar_visible = True
            self._refresh_downloads_calendar()
            self.downloads_calendar_pane.pack(
                side="left",
                fill="y",
                padx=(DOWNLOADS_PANE_GAP, 0),
                before=self.downloads_list_card,
            )
            self._update_calendar_button_active()
        if self._downloads_calendar_visible:
            self._layout_downloads_panes(width)

    def show_downloads_calendar_panel(self) -> None:
        self._calendar_enabled = True
        if self._main_view != "downloads":
            self.show_downloads_view()
        if self._downloads_calendar_visible:
            self._refresh_downloads_calendar()
            self._layout_downloads_panes(self.downloads_body.winfo_width())
            return
        self._downloads_calendar_auto_hidden = False
        self._downloads_calendar_visible = True
        self._refresh_downloads_calendar()
        self.downloads_calendar_pane.pack(
            side="left",
            fill="y",
            padx=(DOWNLOADS_PANE_GAP, 0),
            before=self.downloads_list_card,
        )
        self._update_calendar_button_active()
        self._layout_downloads_panes(self.downloads_body.winfo_width())

    def hide_downloads_calendar_panel(self) -> None:
        self._calendar_enabled = False
        self._downloads_calendar_auto_hidden = False
        if not self._downloads_calendar_visible:
            return
        self._downloads_calendar_visible = False
        self.downloads_calendar_pane.pack_forget()
        self._update_calendar_button_active()

    def toggle_downloads_calendar_panel(self) -> None:
        if self._downloads_calendar_visible:
            self._calendar_enabled = False
            self.hide_downloads_calendar_panel()
        else:
            self._calendar_enabled = True
            self.show_downloads_calendar_panel()

    def _downloads_calendar_records(self) -> list[dict[str, Any]]:
        kind = self._downloads_filter_kind
        account = self._downloads_filter_account
        seen: set[tuple[str, str]] = set()
        records: list[dict[str, Any]] = []
        for entry in self._downloads_files:
            if kind != "all" and entry["kind"] != kind:
                continue
            if account is not None and entry["account"] != account:
                continue
            key = (entry["account"], entry["shortcode"])
            if key in seen:
                continue
            meta = self._downloads_meta.get(key)
            record = dict(meta) if isinstance(meta, dict) else {}
            record["shortcode"] = entry["shortcode"]
            if not record.get("url"):
                url = self._download_url(entry)
                if url:
                    record["url"] = url
            if self._reel_date(record) is None:
                continue
            seen.add(key)
            records.append(record)
        return records

    def _refresh_downloads_calendar(self) -> None:
        if not hasattr(self, "downloads_calendar"):
            return
        self.downloads_calendar.populate(
            self._downloads_calendar_records(), "downloads"
        )

    def _on_downloads_calendar_date(self, day: date | None) -> None:
        self._downloads_date_filter = day
        self._render_downloads_table()

    def clear_downloads_date_filter(self) -> None:
        self._downloads_date_filter = None
        self._render_downloads_table()
        self._refresh_downloads_calendar()

    def show_downloads_view(self) -> None:
        if self._main_view == "downloads":
            self.refresh_downloads_view()
            return
        self._stop_preview_video(delete=True)
        self._main_view = "downloads"
        self.main_header.grid_remove()
        self.main_content.grid_remove()
        self.downloads_view.grid()
        self._set_view_nav_active()
        self.refresh_downloads_view()
        if self._calendar_enabled:
            self._downloads_calendar_auto_hidden = False
            self.show_downloads_calendar_panel()
        else:
            self._downloads_calendar_auto_hidden = False
            if self._downloads_calendar_visible:
                self._downloads_calendar_visible = False
            self.downloads_calendar_pane.pack_forget()
            self._update_calendar_button_active()

    def show_reels_view(self) -> None:
        if self._main_view == "reels":
            return
        self._main_view = "reels"
        self.downloads_view.grid_remove()
        self.main_header.grid()
        self.main_content.grid()
        if self._calendar_enabled:
            self._calendar_auto_hidden = False
            if not self.calendar_visible:
                self._dock_calendar()
        else:
            self._calendar_auto_hidden = False
            if self.calendar_visible:
                self.calendar_visible = False
            self.calendar_pane.pack_forget()
        self._set_view_nav_active()
        self._update_preview()
        self.root.after_idle(self._relayout_after_view)

    def toggle_downloads_view(self) -> None:
        if self._main_view == "downloads":
            self.show_reels_view()
        else:
            self.show_downloads_view()

    def _relayout_after_view(self) -> None:
        try:
            self.root.update_idletasks()
        except tk.TclError:
            return
        if self._main_view == "reels":
            self._layout_panes(self.list_content.winfo_width())

    def refresh_downloads_view(self) -> None:
        if not hasattr(self, "downloads_view"):
            return
        try:
            files = file_library.scan_downloads()
        except Exception:
            files = []
        self._downloads_files = files
        self._downloads_meta = self._build_downloads_meta(files)
        self._clear_download_thumb_caches()
        self._rebuild_downloads_nav()
        self._render_downloads_table()
        self._refresh_downloads_calendar()
        if self._downloads_calendar_visible:
            self._layout_downloads_panes(self.downloads_body.winfo_width())

    def _build_downloads_meta(
        self, files: list[dict[str, Any]]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        meta: dict[tuple[str, str], dict[str, Any]] = {}
        current = browser.account_slug(self.username)
        for record in self.rows:
            code = str(record.get("shortcode") or "")
            if code:
                meta[(current, code)] = record
        accounts = {entry["account"] for entry in files if entry["account"]}
        for account in accounts:
            if account == current:
                continue
            try:
                payload = store.load(account)
            except Exception:
                payload = None
            if not payload:
                continue
            for record in payload.get("reels", []):
                if not isinstance(record, dict):
                    continue
                code = str(record.get("shortcode") or "")
                if code:
                    meta[(account, code)] = record
        return meta

    def _rebuild_downloads_nav(self) -> None:
        for child in list(self.downloads_type_nav.winfo_children()):
            child.destroy()
        for child in list(self.downloads_account_nav.winfo_children()):
            child.destroy()
        self._downloads_nav_buttons = {}
        files = self._downloads_files
        counts = {"video": 0, "audio": 0}
        accounts: dict[str, int] = {}
        for entry in files:
            kind = entry["kind"]
            counts[kind] = counts.get(kind, 0) + 1
            account = entry["account"]
            accounts[account] = accounts.get(account, 0) + 1
        if (
            self._downloads_filter_account is not None
            and self._downloads_filter_account not in accounts
        ):
            self._downloads_filter_account = None
        total = len(files)
        type_entries = (
            ("all", "All types", total),
            ("video", "Videos", counts.get("video", 0)),
            ("audio", "Audio", counts.get("audio", 0)),
        )
        for value, label, count in type_entries:
            button = PillButton(
                self.downloads_type_nav,
                f"{label} · {count}",
                lambda selected=value: self._set_downloads_kind(selected),
                kind="tab",
                active=self._downloads_filter_kind == value,
                height=32,
                padding=10,
                font=(self.font_family, 8, "bold"),
            )
            button.pack(fill="x", pady=(0, 4))
            self._downloads_nav_buttons[("kind", value)] = button
        account_entries: list[tuple[str | None, str, int]] = [
            (None, "All accounts", total)
        ]
        for account in sorted(accounts):
            label = "Loose files" if account == "" else f"@{account}"
            account_entries.append((account, label, accounts[account]))
        for value, label, count in account_entries:
            button = PillButton(
                self.downloads_account_nav,
                f"{label} · {count}",
                lambda selected=value: self._set_downloads_account(selected),
                kind="tab",
                active=self._downloads_filter_account == value,
                height=32,
                padding=10,
                font=(self.font_family, 8, "bold"),
            )
            button.pack(fill="x", pady=(0, 4))
            self._downloads_nav_buttons[("account", value)] = button
        total_size = sum(int(entry["size"]) for entry in files)
        self.downloads_summary.config(
            text=(
                f"{total} file{'s' if total != 1 else ''} · "
                f"{file_library.format_size(total_size)}"
            )
        )

    def _set_downloads_kind(self, kind: str) -> None:
        self._downloads_filter_kind = kind
        self._update_downloads_nav_active()
        self._render_downloads_table()
        self._refresh_downloads_calendar()

    def _set_downloads_account(self, account: str | None) -> None:
        self._downloads_filter_account = account
        self._update_downloads_nav_active()
        self._render_downloads_table()
        self._refresh_downloads_calendar()

    def _update_downloads_nav_active(self) -> None:
        for (group, value), button in self._downloads_nav_buttons.items():
            if group == "kind":
                active = self._downloads_filter_kind == value
            else:
                active = self._downloads_filter_account == value
            try:
                button.configure(active=active)
            except tk.TclError:
                pass

    def _on_downloads_search(self) -> None:
        if hasattr(self, "downloads_grid"):
            self._render_downloads_table()

    def clear_downloads_search(self) -> None:
        self.downloads_search_var.set("")

    def toggle_downloads_sort(self) -> None:
        self._downloads_sort_desc = not self._downloads_sort_desc
        self.downloads_sort_button.configure(
            text="Newest" if self._downloads_sort_desc else "Oldest"
        )
        self._render_downloads_table()
        if hasattr(self, "downloads_calendar"):
            self.downloads_calendar.refresh_sort()

    def _downloads_filtered_entries(self) -> list[dict[str, Any]]:
        kind = self._downloads_filter_kind
        account = self._downloads_filter_account
        query = self.downloads_search_var.get().strip().lower()
        entries: list[tuple[float, dict[str, Any]]] = []
        for entry in self._downloads_files:
            if kind != "all" and entry["kind"] != kind:
                continue
            if account is not None and entry["account"] != account:
                continue
            if query:
                haystack = (
                    f"{entry['shortcode']} {entry['name']} "
                    f"{entry['account']} {entry['kind']}"
                ).lower()
                if query not in haystack:
                    continue
            meta = self._downloads_meta.get(
                (entry["account"], entry["shortcode"])
            )
            if self._downloads_date_filter is not None:
                day = self._reel_date(meta) if isinstance(meta, dict) else None
                if day != self._downloads_date_filter:
                    continue
            taken = meta.get("taken_at") if isinstance(meta, dict) else None
            if isinstance(taken, (int, float)):
                stamp = float(taken)
            else:
                stamp = float(entry["mtime"])
            entries.append((stamp, entry))
        entries.sort(
            key=lambda item: (
                item[0],
                float(item[1]["mtime"]),
                str(item[1]["shortcode"]).lower(),
                str(item[1]["kind"]),
            ),
            reverse=self._downloads_sort_desc,
        )
        return [entry for _, entry in entries]

    def _render_downloads_table(self) -> None:
        if not hasattr(self, "downloads_grid"):
            return
        entries = self._downloads_filtered_entries()
        self._downloads_by_iid.clear()
        iids: list[str] = []
        for entry in entries:
            iid = str(entry["path"])
            self._downloads_by_iid[iid] = entry
            iids.append(iid)
        self.downloads_grid.set_items(iids)
        if entries:
            self.downloads_empty_label.pack_forget()
            if not self.downloads_grid.winfo_manager():
                self.downloads_grid.pack(fill="both", expand=True)
        else:
            if self.downloads_grid.winfo_manager():
                self.downloads_grid.pack_forget()
            if not self.downloads_empty_label.winfo_manager():
                self.downloads_empty_label.pack(fill="both", expand=True)
            empty_text = (
                "No downloaded videos or audio yet."
                if not self._downloads_files
                else "Nothing matches these filters."
            )
            self.downloads_empty_label.config(text=empty_text)
        parts = [
            {"all": "All types", "video": "Videos", "audio": "Audio"}[
                self._downloads_filter_kind
            ]
        ]
        if self._downloads_filter_account is not None:
            if self._downloads_filter_account == "":
                parts.append("Loose files")
            else:
                parts.append(f"@{self._downloads_filter_account}")
        folder_text = " · ".join(parts)
        if len(parts) == 1 and parts[0] == "All types":
            folder_text = "All downloads"
        self.downloads_folder_label.config(text=folder_text)
        if self._downloads_date_filter is not None:
            self.downloads_date_chip.configure(
                text=f"{self._downloads_date_filter.strftime('%b %d, %Y')} ×"
            )
            if not self.downloads_date_chip.winfo_manager():
                self.downloads_date_chip.pack(side="left", padx=(10, 0))
        elif self.downloads_date_chip.winfo_manager():
            self.downloads_date_chip.pack_forget()
        shown_size = sum(int(entry["size"]) for entry in entries)
        self.downloads_status.config(
            text=(
                f"{len(entries)} file{'s' if len(entries) != 1 else ''} · "
                f"{file_library.format_size(shown_size)}"
            )
        )
        self._update_downloads_actions()

    # -- download tiles -----------------------------------------------------

    def _clear_download_thumb_caches(self) -> None:
        self._download_thumb_base_cache.clear()
        self._download_thumb_photo_cache.clear()

    def _download_thumb_file(self, entry: dict[str, Any]) -> Path:
        account = entry["account"] or "loose"
        stem = re.sub(
            r"[^A-Za-z0-9._-]+",
            "_",
            f"{account}__{entry['shortcode']}",
        )
        return browser.THUMBNAIL_DIR / "downloads" / f"{stem}.jpg"

    def _download_video_source(self, entry: dict[str, Any]) -> Path | None:
        if entry["kind"] == "video":
            path = entry["path"]
            return path if path.is_file() else None
        for other in self._downloads_files:
            if (
                other["kind"] == "video"
                and other["account"] == entry["account"]
                and other["shortcode"] == entry["shortcode"]
            ):
                path = other["path"]
                if path.is_file():
                    return path
        return None

    def _download_placeholder(self, kind: str, size: int) -> Image.Image:
        key = (kind, size)
        cached = self._download_placeholder_cache.get(key)
        if cached is not None:
            return cached
        image = Image.new("RGB", (size, size), CARD_ALT)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, size - 1, size - 1), outline=BORDER, width=1)
        if kind == "video":
            draw.polygon(
                [
                    (size * 0.43, size * 0.43),
                    (size * 0.43, size * 0.57),
                    (size * 0.58, size * 0.5),
                ],
                fill="#39445A",
            )
        else:
            font = None
            try:
                from PIL import ImageFont

                font = ImageFont.load_default(size=max(12, size // 7))
            except Exception:
                font = None
            draw.text(
                (size / 2, size / 2),
                "Audio",
                fill=FAINT,
                anchor="mm",
                font=font,
            )
        self._download_placeholder_cache[key] = image
        return image

    def _queue_download_thumb(
        self, source: Path, target: Path
    ) -> None:
        key = (str(source), str(target))
        with self._download_thumb_lock:
            if key in self._download_thumb_pending:
                return
            self._download_thumb_pending.add(key)
        self._download_thumb_queue.put((key, source, target))
        worker = self._download_thumb_worker
        if worker is None or not worker.is_alive():
            self._download_thumb_worker = threading.Thread(
                target=self._download_thumb_worker_run, daemon=True
            )
            self._download_thumb_worker.start()

    def _download_thumb_worker_run(self) -> None:
        while True:
            key, source, target = self._download_thumb_queue.get()
            try:
                if source.is_file() and preview_video.extract_frame(
                    source, target, max_size=400
                ):
                    self.queue.put(("downloads_thumb_ready", str(target)))
            except Exception:
                pass
            finally:
                with self._download_thumb_lock:
                    self._download_thumb_pending.discard(key)

    def _load_download_thumb(self, entry: dict[str, Any], size: int) -> Image.Image:
        target = self._download_thumb_file(entry)
        source = self._download_video_source(entry)
        cover = thumbs.preview_path(entry["shortcode"])
        image_path: Path | None = None
        try:
            if target.is_file():
                if source is None or target.stat().st_mtime >= source.stat().st_mtime:
                    image_path = target
        except OSError:
            image_path = None
        if image_path is None and cover.is_file():
            image_path = cover
        if image_path is not None:
            try:
                with Image.open(image_path) as opened:
                    return ImageOps.fit(
                        opened.convert("RGB"),
                        (size, size),
                        method=Image.Resampling.LANCZOS,
                        centering=(0.5, 0.35),
                    )
            except Exception:
                pass
        if source is not None:
            self._queue_download_thumb(source, target)
        return self._download_placeholder(entry["kind"], size).copy()

    def _download_tile_photo(
        self, entry: dict[str, Any], size: int
    ) -> ImageTk.PhotoImage:
        key = (str(entry["path"]), size)
        cached = self._download_thumb_photo_cache.get(key)
        if cached is not None:
            return cached
        base = self._download_thumb_base_cache.get(key)
        if base is None:
            base = self._load_download_thumb(entry, size)
            self._download_thumb_base_cache[key] = base
        photo = ImageTk.PhotoImage(base)
        self._download_thumb_photo_cache[key] = photo
        return photo

    def _draw_download_tile(
        self,
        canvas: tk.Canvas,
        iid: str,
        x: int,
        y: int,
        tile: int,
        selected: bool,
    ) -> None:
        entry = self._downloads_by_iid.get(iid)
        if entry is None:
            return
        photo = self._download_tile_photo(entry, tile)
        canvas.create_image(x, y, anchor="nw", image=photo)
        outline = ACCENT if selected else BORDER
        canvas.create_rectangle(
            x - 1,
            y - 1,
            x + tile,
            y + tile,
            outline=outline,
            width=3 if selected else 1,
        )
        kind_text = "Video" if entry["kind"] == "video" else "Audio"
        line2 = f"{kind_text} · {file_library.format_size(int(entry['size']))}"
        canvas.create_text(
            x,
            y + tile + 5,
            text=entry["shortcode"],
            anchor="nw",
            fill=TEXT,
            font=(self.font_family, 9, "bold"),
        )
        canvas.create_text(
            x,
            y + tile + 20,
            text=line2,
            anchor="nw",
            fill=MUTED,
            font=(self.font_family, 8),
        )

    def _on_downloads_select(self) -> None:
        self._update_downloads_actions()

    def _on_downloads_scroll(self) -> None:
        pass

    def _on_downloads_activate(self, iid: str) -> None:
        entry = self._downloads_by_iid.get(iid)
        if entry is not None:
            self._open_path(entry["path"])

    def select_all_downloads(self) -> None:
        if not hasattr(self, "downloads_grid"):
            return
        iids = self.downloads_grid.get_children()
        if not iids:
            return
        self.downloads_grid.selection_set(*iids)
        self.downloads_grid.redraw()
        self._update_downloads_actions()

    def clear_downloads_selection(self) -> None:
        if not hasattr(self, "downloads_grid"):
            return
        if self.downloads_grid.selection():
            self.downloads_grid.selection_set()
            self.downloads_grid.redraw()
            self._update_downloads_actions()

    def _downloads_selected_entries(self) -> list[dict[str, Any]]:
        if not hasattr(self, "downloads_grid"):
            return []
        selected: list[dict[str, Any]] = []
        for iid in self.downloads_grid.selection():
            entry = self._downloads_by_iid.get(iid)
            if entry is not None:
                selected.append(entry)
        return selected

    def _download_url(self, entry: dict[str, Any]) -> str | None:
        meta = self._downloads_meta.get((entry["account"], entry["shortcode"]))
        if isinstance(meta, dict):
            url = meta.get("url")
            if isinstance(url, str) and url:
                return url
        account = entry.get("account")
        if account:
            return (
                f"https://www.instagram.com/{account}/reel/"
                f"{entry['shortcode']}/"
            )
        return None

    def _update_downloads_actions(self) -> None:
        if not hasattr(self, "downloads_open_button"):
            return
        selected = self._downloads_selected_entries()
        state = "normal" if selected else "disabled"
        for button in (
            self.downloads_open_button,
            self.downloads_reveal_button,
            self.downloads_copy_file_button,
            self.downloads_copy_path_button,
            self.downloads_delete_button,
        ):
            button.configure(state=state)
        has_link = any(self._download_url(entry) for entry in selected)
        self.downloads_copy_link_button.configure(
            state="normal" if has_link else "disabled"
        )
        self.downloads_selection_label.config(
            text=f"{len(selected)} selected" if selected else ""
        )

    @staticmethod
    def _open_path(path: Path) -> None:
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            messagebox.showerror("Sugar Scraper", f"Could not open {path}: {exc}")

    def on_downloads_open(self) -> None:
        for entry in self._downloads_selected_entries():
            self._open_path(entry["path"])

    def on_downloads_reveal(self) -> None:
        selected = self._downloads_selected_entries()
        if not selected:
            return
        path = selected[0]["path"]
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except Exception as exc:
            messagebox.showerror(
                "Sugar Scraper", f"Could not reveal {path}: {exc}"
            )

    def _downloads_notice(self, text: str, *, error: bool = False) -> None:
        try:
            self.downloads_status.config(
                text=text, fg=ACCENT if error else SUCCESS
            )
        except tk.TclError:
            return
        if self._downloads_notice_after is not None:
            try:
                self.root.after_cancel(self._downloads_notice_after)
            except (tk.TclError, ValueError):
                pass
        self._downloads_notice_after = self.root.after(
            4000, self._clear_downloads_notice
        )

    def _clear_downloads_notice(self) -> None:
        self._downloads_notice_after = None
        try:
            self.downloads_status.config(fg=FAINT)
        except tk.TclError:
            return
        if self._main_view == "downloads":
            self._render_downloads_table()

    def _on_downloads_thumb_ready(self, _value: str) -> None:
        self._clear_download_thumb_caches()
        if hasattr(self, "downloads_grid"):
            self.downloads_grid.redraw()

    def on_downloads_copy_files(self) -> None:
        selected = self._downloads_selected_entries()
        if not selected:
            return
        try:
            clipboard.set_files([entry["path"] for entry in selected])
        except clipboard.ClipboardError as exc:
            self._downloads_notice(f"Copy failed: {exc}", error=True)
            return
        label = "1 file" if len(selected) == 1 else f"{len(selected)} files"
        self._downloads_notice(f"Copied {label} to the clipboard.")
        self.log_line(f"Copied {label} from downloads to the clipboard.")

    def on_downloads_copy_path(self) -> None:
        selected = self._downloads_selected_entries()
        if not selected:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(
                "\n".join(str(entry["path"]) for entry in selected)
            )
        except tk.TclError:
            return
        label = "path" if len(selected) == 1 else f"{len(selected)} paths"
        self._downloads_notice(f"Copied {label}.")
        self.log_line(f"Copied {label} from downloads.")

    def on_downloads_copy_links(self) -> None:
        selected = self._downloads_selected_entries()
        urls = [
            url
            for entry in selected
            for url in [self._download_url(entry)]
            if url
        ]
        if not urls:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(urls))
        except tk.TclError:
            return
        label = "link" if len(urls) == 1 else f"{len(urls)} links"
        self._downloads_notice(f"Copied {label}.")
        self.log_line(f"Copied {label} from downloads.")

    def on_downloads_open_links(self) -> None:
        for entry in self._downloads_selected_entries():
            url = self._download_url(entry)
            if url:
                webbrowser.open(url)
                break

    def on_downloads_delete(self) -> None:
        selected = self._downloads_selected_entries()
        if not selected:
            return
        count = len(selected)
        label = "1 file" if count == 1 else f"{count} files"
        if not messagebox.askyesno(
            "Sugar Scraper",
            f"Delete {label}? This cannot be undone.",
            icon="warning",
        ):
            return
        deleted = 0
        failures: list[str] = []
        for entry in selected:
            try:
                entry["path"].unlink()
                deleted += 1
            except OSError as exc:
                failures.append(f"{entry['name']}: {exc}")
        self.refresh_downloads_view()
        if failures:
            messagebox.showerror(
                "Sugar Scraper",
                "Could not delete:\n" + "\n".join(failures[:5]),
            )
        if deleted:
            self._downloads_notice(
                f"Deleted {deleted} file{'s' if deleted != 1 else ''}."
            )
            self.log_line(
                f"Deleted {deleted} downloaded file{'s' if deleted != 1 else ''}."
            )

    def _on_downloads_context(self, event: tk.Event) -> None:
        selected = self._downloads_selected_entries()
        if not selected:
            return
        self._update_downloads_actions()
        has_link = any(self._download_url(entry) for entry in selected)
        try:
            for label in ("Copy reel link", "Open on Instagram"):
                self.downloads_menu.entryconfigure(
                    label, state="normal" if has_link else "disabled"
                )
            self.downloads_menu.tk_popup(
                int(getattr(event, "x_root", 0)),
                int(getattr(event, "y_root", 0)),
            )
        finally:
            try:
                self.downloads_menu.grab_release()
            except tk.TclError:
                pass

    def open_downloads_folder(self) -> None:
        base = browser.DOWNLOAD_DIR
        account = self._downloads_filter_account
        if account not in (None, ""):
            account_dir = base / account
            folder = account_dir
            if self._downloads_filter_kind in ("video", "audio"):
                candidate = account_dir / self._downloads_filter_kind
                if candidate.is_dir():
                    folder = candidate
            base = folder
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                "Sugar Scraper", f"Could not open {base}: {exc}"
            )
            return
        self._open_path(base)


    # --------------------------------------------------------------------- data

    def refresh(self) -> None:
        self._thumb_state_cache.clear()
        self._thumb_base_cache.clear()
        self._grid_base_cache.clear()
        self._grid_photo_cache.clear()
        self._preview_cache.clear()
        payload = store.load(self.username)
        if not payload:
            self.rows = []
            self.sent = store.load_sent(self.username)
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
        self.sent = store.load_sent(self.username)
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
            self.date_filter = None
            if hasattr(self, "date_chip"):
                self._refresh_date_chip()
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

    def clear_search(self) -> None:
        if self.search_var.get():
            self.search_var.set("")

    def toggle_sort(self) -> None:
        self.sort_desc = not self.sort_desc
        self.sort_button.configure(
            text="Newest" if self.sort_desc else "Oldest"
        )
        self._render_rows()
        self._update_preview()
        dock = getattr(self, "dock_calendar", None)
        if dock is not None:
            dock.refresh_sort()
        window = self.window_calendar
        if window is not None:
            try:
                if self.calendar_window is not None and self.calendar_window.winfo_exists():
                    window.refresh_sort()
            except tk.TclError:
                pass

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
        self._update_selection_status()
        self._queue_selected_preview()

    def _on_grid_activate(self, iid: str) -> None:
        if self.grid.selection() != (iid,):
            self.grid.selection_set(iid)
            self.grid.focus(iid)
            self._on_select()
        self.on_copy_video()

    def _record_for_iid(self, iid: str) -> dict[str, Any] | None:
        try:
            return self.rows[int(iid)]
        except (IndexError, ValueError):
            return None

    def _sync_selection_images(self) -> None:
        self._painted_selection = set(self.grid.selection())

    def _copy_selected_url(self, _event: tk.Event | None = None) -> str | None:
        urls: list[str] = []
        for iid in self.grid.selection():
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

    def _on_grid_context(self, event: tk.Event) -> None:
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()

    def _on_grid_scroll(self) -> None:
        self._schedule_visible_previews(300)

    def set_sent_filter(self, value: str) -> None:
        if value not in SENT_FILTERS or value == self.sent_filter:
            return
        self.sent_filter = value
        self._refresh_filter_buttons()
        self._render_rows()
        self._update_preview()

    def _refresh_filter_buttons(self) -> None:
        for value, button in self.filter_buttons.items():
            button.configure(
                text=SENT_FILTER_LABELS[value],
                active=value == self.sent_filter,
            )

    def set_date_filter(self, day: date) -> None:
        self.date_filter = day
        selection = self.grid.selection()
        if selection:
            self.grid.selection_remove(*selection)
        self._render_rows()
        self._update_preview()

    def clear_date_filter(self) -> None:
        if self.date_filter is None:
            return
        self.date_filter = None
        self._render_rows()
        self._update_preview()

    def _refresh_date_chip(self) -> None:
        if self.date_filter is None:
            self.date_chip.pack_forget()
            return
        self.date_chip.configure(text=f"{self.date_filter.strftime('%b %d, %Y')}  ✕")
        if not self.date_chip.winfo_manager():
            self.date_chip.pack(
                side="left",
                padx=(0, 10),
                pady=(4, 0),
                before=self.search_frame,
            )

    def toggle_selected_sent(self) -> None:
        codes = self._selected_codes()
        if not codes:
            return
        all_sent = all(code in self.sent for code in codes)
        self._mark_codes_sent(codes, not all_sent)

    def mark_selected_sent(self) -> None:
        self._mark_selected_sent(True)

    def mark_selected_unsent(self) -> None:
        self._mark_selected_sent(False)

    def _selected_codes(self) -> list[str]:
        codes: list[str] = []
        for iid in self.grid.selection():
            record = self._record_for_iid(iid)
            if record is None:
                continue
            code = str(record.get("shortcode") or "")
            if code:
                codes.append(code)
        return codes

    def _mark_selected_sent(self, value: bool) -> None:
        self._mark_codes_sent(self._selected_codes(), value)

    def _mark_codes_sent(self, codes: list[str], value: bool) -> None:
        if not codes:
            return
        for code in codes:
            if value:
                self.sent.add(code)
            else:
                self.sent.discard(code)
        store.save_sent(self.username, self.sent)
        if self.sent_filter != "all":
            self._render_rows()
            self._update_preview()
            self._refresh_calendar_if_open()
            return
        self.grid.redraw()
        self._refresh_filter_buttons()
        self._update_selection_status()
        self._update_action_states()
        self._update_preview()
        self._refresh_calendar_if_open()

    def select_all(self) -> None:
        iids = self.grid.get_children()
        if not iids:
            return
        self.grid.selection_set(*iids)
        self.grid.focus(iids[0])
        self.grid.see(iids[0])
        self._on_select()

    def clear_selection(self) -> None:
        existing = self.grid.selection()
        if existing:
            self.grid.selection_remove(*existing)
        self._on_select()

    def _render_rows(self) -> None:
        selected_codes: set[str] = set()
        focus_code = ""
        for iid in self.grid.selection():
            record = self._record_for_iid(iid)
            if record is None:
                continue
            code = str(record.get("shortcode") or "")
            if not code:
                continue
            selected_codes.add(code)
            if not focus_code:
                focus_code = code

        self._code_to_iid = {}
        self._painted_selection = set()
        query = self.search_var.get().strip().lower()
        displayed: list[str] = []
        for index, record in self._ordered_rows():
            code = str(record.get("shortcode") or "")
            if self.sent_filter == "sent" and code not in self.sent:
                continue
            if self.sent_filter == "unsent" and code in self.sent:
                continue
            if self.date_filter is not None and self._reel_date(record) != self.date_filter:
                continue
            haystack = " ".join(
                str(record.get(key) or "")
                for key in ("url", "posted_at", "shortcode")
            ).lower()
            if query and query not in haystack:
                continue
            iid = str(index)
            displayed.append(iid)
            if code:
                self._code_to_iid[code] = iid
        self.grid.set_items(displayed)
        shown = len(displayed)

        restored: list[str] = []
        focus_iid = ""
        for iid in displayed:
            record = self._record_for_iid(iid)
            if record is None:
                continue
            code = str(record.get("shortcode") or "")
            if code and code in selected_codes:
                restored.append(iid)
                if code == focus_code and not focus_iid:
                    focus_iid = iid
        if restored:
            self.grid.selection_set(*restored)
            target = focus_iid or restored[0]
            self.grid.focus(target)
            self.grid.see(target)
        else:
            existing = self.grid.selection()
            if existing:
                self.grid.selection_remove(*existing)

        self._sync_selection_images()

        if shown == 0:
            if not self.rows:
                message = "No reels yet.\nUse Sync to build the archive."
            elif self.date_filter is not None and not query:
                message = f"No reels on {self.date_filter.strftime('%b %d, %Y')}."
            elif query:
                message = "No reels match your search."
            else:
                message = "No reels match this filter."
            self.empty_label.config(text=message)
            self.empty_label.place(relx=0.5, rely=0.45, anchor="center")
        else:
            self.empty_label.place_forget()

        self._shown_count = shown
        self._query_active = (
            bool(query)
            or self.sent_filter != "all"
            or self.date_filter is not None
        )
        self._refresh_filter_buttons()
        self._refresh_date_chip()
        self._update_selection_status()
        self._update_action_states()
        self._schedule_visible_previews()

    @staticmethod
    def _posted_parts(record: dict[str, Any]) -> tuple[str, str]:
        moment: datetime | None = None
        posted = record.get("posted_at")
        if isinstance(posted, str) and posted.strip():
            try:
                moment = datetime.fromisoformat(posted.strip().replace("Z", "+00:00"))
            except ValueError:
                moment = None
        if moment is None:
            taken = record.get("taken_at")
            if isinstance(taken, int):
                try:
                    moment = datetime.fromtimestamp(taken, timezone.utc)
                except (OverflowError, OSError, ValueError):
                    moment = None
        if moment is None:
            return "Unknown date", ""
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        else:
            moment = moment.astimezone(timezone.utc)
        date_text = moment.strftime("%b %d, %Y").replace(" 0", " ")
        time_text = moment.strftime("%I:%M %p")
        if time_text.startswith("0"):
            time_text = time_text[1:]
        return date_text, time_text

    @staticmethod
    def _format_posted(record: dict[str, Any]) -> str:
        date_text, time_text = App._posted_parts(record)
        if time_text:
            return f"{date_text} · {time_text}"
        return date_text

    def _clear_grid_caches(self) -> None:
        self._grid_base_cache.clear()
        self._grid_photo_cache.clear()

    def _grid_base(self, code: str, size: int) -> Image.Image:
        key = (code, size)
        cached = self._grid_base_cache.get(key)
        if cached is not None:
            return cached
        image: Image.Image | None = None
        try:
            path = thumbs.preview_path(code)
            if path.is_file():
                with Image.open(path) as opened:
                    image = ImageOps.fit(
                        opened.convert("RGB"),
                        (size, size),
                        method=Image.Resampling.LANCZOS,
                        centering=(0.5, 0.35),
                    )
        except Exception:
            image = None
        if image is None:
            image = Image.new("RGB", (size, size), CARD_ALT)
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, size - 1, size - 1), outline=BORDER, width=1)
            draw.text(
                (size / 2, size / 2),
                "No preview",
                fill=FAINT,
                anchor="mm",
            )
        self._grid_base_cache[key] = image
        return image

    def _grid_photo(self, record: dict[str, Any], size: int) -> ImageTk.PhotoImage:
        code = str(record.get("shortcode") or "")
        sent = bool(code) and code in self.sent
        key = (code, size, sent)
        cached = self._grid_photo_cache.get(key)
        if cached is not None:
            return cached
        image = self._grid_base(code, size)
        if sent:
            image = Image.blend(
                image,
                Image.new("RGB", image.size, "#000000"),
                0.55,
            )
        photo = ImageTk.PhotoImage(image)
        self._grid_photo_cache[key] = photo
        return photo

    def _thumb_base(self, code: str) -> Image.Image:
        cache_key = code
        cached = self._thumb_base_cache.get(cache_key)
        if cached is not None:
            return cached
        image: Image.Image | None = None
        try:
            thumbs.ensure_small(code)
            path = thumbs.list_path(code)
            if path.is_file():
                with Image.open(path) as opened:
                    image = opened.convert("RGB").copy()
        except Exception:
            image = None
        if image is None:
            image = Image.new("RGB", thumbs.LIST_SIZE, CARD_ALT)
        self._thumb_base_cache[cache_key] = image
        return image

    def _row_thumb(self, record: dict[str, Any], *, selected: bool) -> ImageTk.PhotoImage:
        code = str(record.get("shortcode") or "")
        sent = bool(code) and code in self.sent
        key = (code, selected, sent)
        cached = self._thumb_state_cache.get(key)
        if cached is not None:
            return cached
        image = self._thumb_base(code).copy()
        draw = ImageDraw.Draw(image)
        width, height = image.size
        if selected:
            draw.rectangle((0, 0, 3, height), fill=ACCENT)
        if sent:
            radius = 4
            cx = width - radius - 3
            cy = height - radius - 3
            draw.ellipse(
                (cx - radius - 1, cy - radius - 1, cx + radius + 1, cy + radius + 1),
                fill=CARD_BG,
            )
            draw.ellipse(
                (cx - radius, cy - radius, cx + radius, cy + radius),
                fill=SENT_FG,
            )
        photo = ImageTk.PhotoImage(image)
        self._thumb_state_cache[key] = photo
        return photo

    def _clear_thumb_cache(self, code: str) -> None:
        self._thumb_base_cache.pop(code, None)
        stale = [key for key in self._thumb_state_cache if key[0] == code]
        for key in stale:
            self._thumb_state_cache.pop(key, None)
        stale_base = [key for key in self._grid_base_cache if key[0] == code]
        for key in stale_base:
            self._grid_base_cache.pop(key, None)
        stale_photos = [key for key in self._grid_photo_cache if key[0] == code]
        for key in stale_photos:
            self._grid_photo_cache.pop(key, None)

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
                    scale = min(
                        self._preview_box[0] / max(1, image.width),
                        self._preview_box[1] / max(1, image.height),
                    )
                    target = (
                        max(1, round(image.width * scale)),
                        max(1, round(image.height * scale)),
                    )
                    if target != image.size:
                        image = image.resize(target, Image.Resampling.LANCZOS)
                    x = (canvas.width - image.width) // 2
                    y = (canvas.height - image.height) // 2
                    canvas.paste(image, (x, y))
                photo = ImageTk.PhotoImage(canvas)
        except Exception:
            photo = self._preview_placeholder
        self._preview_cache[code] = photo
        return photo

    def _on_preview_resize(self, event: tk.Event) -> None:
        wrap = max(160, int(event.width) - 36)
        for label in (self.preview_date, self.preview_note, self.preview_url):
            try:
                if int(float(str(label.cget("wraplength")))) != wrap:
                    label.configure(wraplength=wrap)
            except (TypeError, ValueError, tk.TclError):
                pass
        width = max(120, min(PREVIEW_DISPLAY_MAX[0], event.width - 36))
        height = max(60, min(PREVIEW_DISPLAY_MAX[1], event.height - 322))
        box = (int(width), int(height))
        if abs(box[0] - self._preview_box[0]) < 8 and abs(box[1] - self._preview_box[1]) < 8:
            return
        self._preview_box = box
        self._preview_placeholder = self._placeholder(box)
        self._preview_cache.clear()
        self._update_preview()

    def _update_preview(self) -> None:
        selection = self.grid.selection()
        current_code: str | None = None
        record: dict[str, Any] | None = None
        if selection:
            try:
                record = self.rows[int(selection[0])]
                current_code = str(record.get("shortcode") or "") or None
            except (IndexError, ValueError):
                record = None
        if (
            self._preview_video_target_code is not None
            and self._preview_video_target_code != current_code
        ):
            self._stop_preview_video(delete=True)
        if not selection or record is None:
            self._preview_photo = self._preview_placeholder
            self.preview_image_label.configure(image=self._preview_photo)
            self.preview_date.config(text="No reel selected")
            self.preview_note.config(text="Select a reel to see its cover image.")
            self.preview_url.config(text="")
            self.preview_fetch_button.configure(text="Fetch preview")
            self._update_transport_controls()
            self._update_action_states()
            return

        code = str(record.get("shortcode") or "")
        target = bool(code) and self._preview_video_target_code == code
        video_loading = target and self._preview_video_loading_code == code
        video_active = target and (
            self._preview_video_playing or self._preview_video_paused
        )
        if not video_active:
            self._preview_photo = self._preview_for(record)
            self.preview_image_label.configure(image=self._preview_photo)
        self.preview_date.config(text=self._format_posted(record))
        self.preview_url.config(text=str(record.get("url") or ""))
        has_preview = thumbs.has(code)
        loading = code in self._preview_loading
        if video_loading:
            note = "Loading video preview..."
        elif target and self._preview_video_playing:
            note = "Playing video preview."
        elif len(selection) > 1:
            note = f"{len(selection)} selected; showing the first."
        elif loading:
            note = "Loading cover image..."
        elif has_preview:
            note = "Compressed cover image from Instagram."
        else:
            note = "No cover saved yet. Use Fetch previews."
        if code in self.sent:
            note = f"Sent · {note}"
        self.preview_note.config(text=note)
        if loading:
            button_text = "Loading..."
        elif has_preview:
            button_text = "Preview saved"
        else:
            button_text = "Fetch preview"
        self.preview_fetch_button.configure(text=button_text)
        self._update_transport_controls()
        self._update_action_states()

    # ------------------------------------------------------------ preview player

    def toggle_preview_play(self) -> None:
        if self.busy:
            return
        record = self._selected_record()
        if record is None:
            return
        code = str(record.get("shortcode") or "")
        if not code:
            return
        if self._preview_video_target_code == code:
            if self._preview_video_loading_code == code:
                return
            if self._preview_video_path is not None:
                if self._preview_video_playing:
                    self._pause_preview_video()
                elif self._preview_video_paused:
                    self._resume_preview_video()
                return
        self._start_preview_video_load(record)

    def toggle_preview_sound(self) -> None:
        if not self._preview_audio_available:
            return
        self._preview_video_muted = not self._preview_video_muted
        self._apply_preview_volume_now()
        self._update_transport_controls()

    def _effective_preview_volume(self) -> float:
        if self._preview_video_muted:
            return 0.0
        return max(0.0, min(1.0, self._preview_video_volume))

    def _on_volume_change(self, fraction: float, final: bool) -> None:
        self._preview_video_volume = max(0.0, min(1.0, fraction))
        if final:
            self._apply_preview_volume_now()
            return
        if self._preview_volume_after is not None:
            try:
                self.root.after_cancel(self._preview_volume_after)
            except (tk.TclError, ValueError):
                pass
        self._preview_volume_after = self.root.after(
            120, self._apply_preview_volume_debounced
        )

    def _apply_preview_volume_debounced(self) -> None:
        self._preview_volume_after = None
        self._apply_preview_volume_now()

    def _apply_preview_volume_now(self) -> None:
        if self._preview_volume_after is not None:
            try:
                self.root.after_cancel(self._preview_volume_after)
            except (tk.TclError, ValueError):
                pass
            self._preview_volume_after = None
        audio = self._preview_audio
        if audio is None:
            return
        try:
            audio.set_volume(self._effective_preview_volume())
        except Exception:
            pass

    def _on_scrub_change(self, fraction: float, final: bool) -> None:
        if self._preview_video_path is None or self._preview_video_duration <= 0:
            return
        if not final:
            self._preview_scrubbing = True
            self._update_preview_time_label(fraction)
            return
        self._preview_scrubbing = False
        self._seek_preview(fraction * self._preview_video_duration)

    @staticmethod
    def _format_clock(seconds: float) -> str:
        total = max(0, int(round(seconds)))
        return f"{total // 60}:{total % 60:02d}"

    def _preview_playback_position(self) -> float:
        position = (
            self._preview_video_start
            + self._preview_video_frames_shown / preview_video.FPS
        )
        duration = self._preview_video_duration
        if duration > 0:
            position = min(position, duration)
        return max(0.0, position)

    def _update_preview_time_label(self, fraction: float | None = None) -> None:
        duration = self._preview_video_duration
        if self._preview_video_path is None or duration <= 0:
            self.preview_time_label.config(text="0:00 / 0:00")
            return
        if fraction is None:
            if self._preview_scrubbing:
                fraction = self.preview_scrubber.value()
            else:
                fraction = self._preview_playback_position() / duration
        position = max(0.0, min(1.0, fraction)) * duration
        self.preview_time_label.config(
            text=(
                f"{self._format_clock(position)} / "
                f"{self._format_clock(duration)}"
            )
        )

    def _update_transport_controls(self) -> None:
        try:
            play_button = self.preview_play_button
        except AttributeError:
            return
        target = self._preview_video_target_code
        if self.busy:
            play_button.configure(state="disabled", text="▶ Play")
        elif target is not None and self._preview_video_loading_code == target:
            play_button.configure(state="disabled", text="Loading...")
        elif target is not None and self._preview_video_playing:
            play_button.configure(state="normal", text="Pause")
        elif target is not None and self._preview_video_paused:
            play_button.configure(state="normal", text="▶ Play")
        else:
            state = (
                "normal" if self._selected_record() is not None else "disabled"
            )
            play_button.configure(state=state, text="▶ Play")

        loaded = self._preview_video_path is not None and (
            self._preview_video_playing or self._preview_video_paused
        )
        audio_ok = self._preview_audio_available
        sound_text = "Muted" if self._preview_video_muted else "Sound on"
        if not audio_ok:
            self.preview_sound_button.configure(state="disabled", text="No audio")
        else:
            self.preview_sound_button.configure(
                state="normal" if loaded and not self.busy else "disabled",
                text=sound_text,
            )
        self.preview_volume_slider.set_enabled(audio_ok and loaded and not self.busy)
        self.preview_volume_slider.set_value(self._preview_video_volume)

        scrub_ok = (
            loaded
            and self._preview_video_duration > 0
            and not self.busy
        )
        self.preview_scrubber.set_enabled(scrub_ok)
        if not self._preview_scrubbing:
            if scrub_ok:
                self.preview_scrubber.set_value(
                    self._preview_playback_position()
                    / self._preview_video_duration
                )
            else:
                self.preview_scrubber.set_value(0.0)
        self._update_preview_time_label()

    def _start_preview_video_load(self, record: dict[str, Any]) -> None:
        code = str(record.get("shortcode") or "")
        url = record.get("url")
        if not code or not url:
            return
        self._stop_preview_video(delete=True)
        token = self._preview_video_request
        self._preview_video_target_code = code
        self._preview_video_loading_code = code
        self.post_log(f"Loading preview video: {url}")
        self.preview_note.config(text="Loading video preview...")
        self._update_transport_controls()
        thread = threading.Thread(
            target=self._preview_video_load_worker,
            args=(token, code, str(url)),
            daemon=True,
        )
        thread.start()

    def _preview_video_load_worker(self, token: int, code: str, url: str) -> None:
        try:
            slot = preview_video.new_slot()
        except OSError as exc:
            self.queue.put(("preview_video_failed", (token, code, str(exc))))
            return
        if token != self._preview_video_request:
            shutil.rmtree(slot, ignore_errors=True)
            return
        try:
            cookie = self._cookie_file()
        except Exception:
            cookie = None
        if cookie is not None:
            self.post_log(f"Using saved Instagram cookies for yt-dlp: {cookie}")
        else:
            self.post_log("No saved cookies; trying an anonymous yt-dlp download.")
        try:
            path = downloader.download(url, slot, cookie)
        except Exception as exc:
            shutil.rmtree(slot, ignore_errors=True)
            self.queue.put(("preview_video_failed", (token, code, str(exc))))
            return
        if token != self._preview_video_request:
            shutil.rmtree(slot, ignore_errors=True)
            return
        duration = preview_video.probe_duration(Path(path))
        self.queue.put(
            ("preview_video_ready", (token, code, str(path), str(slot), duration))
        )

    def _on_preview_video_ready(self, value: Any) -> None:
        token, code, path_str, slot_str, duration = value
        slot = Path(str(slot_str))
        if token != self._preview_video_request:
            shutil.rmtree(slot, ignore_errors=True)
            return
        record = self._selected_record()
        if record is None or str(record.get("shortcode") or "") != code:
            shutil.rmtree(slot, ignore_errors=True)
            self._stop_preview_video(delete=True)
            return
        self._preview_video_slot = slot
        self._preview_video_path = Path(str(path_str))
        self._preview_video_code = code
        self._preview_video_loading_code = None
        self._preview_video_duration = max(0.0, float(duration or 0.0))
        self.post_log(f"Preview video ready: {code}")
        if not self._begin_preview_playback(0.0):
            self._stop_preview_video(delete=True)
            self._update_preview()
            self.preview_note.config(text="Could not load video preview.")
            return
        self._update_preview()

    def _on_preview_video_failed(self, value: Any) -> None:
        token, _code, message = value
        if token != self._preview_video_request:
            return
        self._preview_video_loading_code = None
        self._preview_video_target_code = None
        self.post_log(f"Preview video failed: {message}")
        self._update_preview()
        if self._selected_record() is not None:
            self.preview_note.config(text="Could not load video preview.")
        self._update_transport_controls()

    def _on_preview_audio_error(self, message: str) -> None:
        self.post_log(f"Preview audio failed: {message}")

    def _start_preview_audio(self, start: float) -> None:
        self._stop_preview_audio()
        path = self._preview_video_path
        if path is None or not self._preview_audio_available:
            return
        try:
            player = preview_audio.create_player(
                path,
                start=start,
                volume=self._effective_preview_volume(),
                position=self._preview_playback_position,
                on_error=self._on_preview_audio_error,
            )
        except Exception as exc:
            self._preview_audio_available = False
            self.post_log(f"Preview audio failed: {exc}")
            self._update_transport_controls()
            return
        if player is None:
            self._preview_audio_available = False
            self.post_log("Audio preview is not available on this system.")
            self._update_transport_controls()
            return
        self._preview_audio = player
        if self._preview_video_paused:
            try:
                player.pause()
            except Exception:
                pass

    def _stop_preview_audio(self) -> None:
        audio = self._preview_audio
        self._preview_audio = None
        if audio is not None:
            try:
                audio.stop()
            except Exception:
                pass

    def _begin_preview_playback(self, start: float, *, paused: bool = False) -> bool:
        path = self._preview_video_path
        if path is None:
            return False
        self._stop_preview_streams()
        duration = self._preview_video_duration
        if duration > 0:
            start = max(0.0, min(start, duration))
        else:
            start = max(0.0, start)
        try:
            ffmpeg = preview_video.ffmpeg_executable()
        except Exception as exc:
            self.post_log(f"Video preview failed: {exc}")
            return False
        width = max(64, int(self._preview_box[0]))
        height = max(64, int(self._preview_box[1]))
        width -= width % 2
        height -= height % 2
        command = preview_video.frame_command(
            ffmpeg,
            path,
            width,
            height,
            fps=preview_video.FPS,
            background="0x" + CARD_ALT.lstrip("#"),
            start=start,
        )
        frames: queue.Queue[bytes] = queue.Queue(maxsize=2)
        stop = threading.Event()
        eof = threading.Event()
        with self._preview_video_lock:
            self._preview_video_proc = None
        self._preview_video_frames = frames
        self._preview_video_stop = stop
        self._preview_video_eof = eof
        self._preview_video_size = (width, height)
        self._preview_video_start = start
        self._preview_video_frames_shown = 0
        self._preview_video_playing = not paused
        self._preview_video_paused = paused
        thread = threading.Thread(
            target=self._preview_video_decode_worker,
            args=(command, stop, frames, eof, width * height * 3),
            daemon=True,
        )
        self._preview_video_thread = thread
        thread.start()
        self._start_preview_audio(start)
        if not paused:
            self._schedule_video_tick()
        self._update_transport_controls()
        return True

    def _preview_video_decode_worker(
        self,
        command: list[str],
        stop: threading.Event,
        frames: queue.Queue[bytes],
        eof: threading.Event,
        frame_size: int,
    ) -> None:
        try:
            proc = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except OSError:
            eof.set()
            return
        with self._preview_video_lock:
            self._preview_video_proc = proc
        try:
            stream = proc.stdout
            while not stop.is_set():
                data = stream.read(frame_size) if stream is not None else b""
                if not data or len(data) < frame_size:
                    break
                while not stop.is_set():
                    try:
                        frames.put(data, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        finally:
            with self._preview_video_lock:
                if self._preview_video_proc is proc:
                    self._preview_video_proc = None
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            eof.set()

    def _schedule_video_tick(self) -> None:
        if self._preview_video_after is not None:
            return
        if not self._preview_video_playing:
            return
        self._preview_video_after = self.root.after(
            1000 // preview_video.FPS, self._preview_video_tick
        )

    def _preview_video_tick(self) -> None:
        self._preview_video_after = None
        if not self._preview_video_playing or self._preview_video_paused:
            return
        frames = self._preview_video_frames
        width, height = self._preview_video_size
        if frames is not None and width > 0 and height > 0:
            data: bytes | None = None
            try:
                data = frames.get_nowait()
            except queue.Empty:
                data = None
            if data is not None:
                try:
                    image = Image.frombytes("RGB", (width, height), data)
                    photo = ImageTk.PhotoImage(image)
                    self._preview_photo = photo
                    self.preview_image_label.configure(image=photo)
                    self._preview_video_frames_shown += 1
                except Exception:
                    pass
            else:
                eof = self._preview_video_eof
                if eof is not None and eof.is_set():
                    self._seek_preview(0.0)
                    return
        duration = self._preview_video_duration
        if duration > 0:
            if not self._preview_scrubbing:
                position = self._preview_playback_position()
                self.preview_scrubber.set_value(min(1.0, position / duration))
                self._update_preview_time_label()
            if self._preview_playback_position() >= duration - 0.01:
                self._seek_preview(0.0)
                return
        if self._preview_video_playing and not self._preview_video_paused:
            self._preview_video_after = self.root.after(
                1000 // preview_video.FPS, self._preview_video_tick
            )

    def _cancel_video_tick(self) -> None:
        after = self._preview_video_after
        self._preview_video_after = None
        if after is not None:
            try:
                self.root.after_cancel(after)
            except (tk.TclError, ValueError):
                pass

    def _seek_preview(self, seconds: float) -> None:
        if self._preview_video_path is None:
            return
        was_paused = self._preview_video_paused
        self._begin_preview_playback(seconds, paused=was_paused)

    def _pause_preview_video(self) -> None:
        if not self._preview_video_playing:
            return
        self._preview_video_playing = False
        self._preview_video_paused = True
        self._cancel_video_tick()
        audio = self._preview_audio
        if audio is not None:
            try:
                audio.pause()
            except Exception:
                pass
        self._update_preview()

    def _resume_preview_video(self) -> None:
        if not self._preview_video_paused:
            return
        self._preview_video_paused = False
        self._preview_video_playing = True
        audio = self._preview_audio
        if audio is not None:
            try:
                audio.resume()
            except Exception:
                pass
        self._update_transport_controls()
        self.preview_note.config(text="Playing video preview.")
        self._schedule_video_tick()

    def _stop_preview_streams(self) -> None:
        self._cancel_video_tick()
        stop = self._preview_video_stop
        self._preview_video_stop = None
        if stop is not None:
            stop.set()
        with self._preview_video_lock:
            proc = self._preview_video_proc
            self._preview_video_proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._preview_video_thread = None
        self._preview_video_frames = None
        self._preview_video_eof = None
        self._preview_video_size = (0, 0)
        self._preview_video_playing = False
        self._preview_video_paused = False
        self._preview_video_frames_shown = 0
        self._stop_preview_audio()

    def _stop_preview_video(self, *, delete: bool = True) -> None:
        self._preview_video_request += 1
        self._stop_preview_streams()
        if self._preview_volume_after is not None:
            try:
                self.root.after_cancel(self._preview_volume_after)
            except (tk.TclError, ValueError):
                pass
            self._preview_volume_after = None
        self._preview_video_loading_code = None
        self._preview_video_target_code = None
        self._preview_video_code = None
        self._preview_video_path = None
        self._preview_video_duration = 0.0
        self._preview_video_start = 0.0
        self._preview_scrubbing = False
        if delete:
            slot = self._preview_video_slot
            self._preview_video_slot = None
            if slot is not None:
                shutil.rmtree(slot, ignore_errors=True)
        try:
            self.preview_scrubber.set_value(0.0)
            self.preview_scrubber.set_enabled(False)
            self.preview_time_label.config(text="0:00 / 0:00")
        except AttributeError:
            pass

    def _selected_record(self) -> dict[str, Any] | None:
        selection = self.grid.selection()
        if not selection:
            return None
        try:
            return self.rows[int(selection[0])]
        except (IndexError, ValueError):
            return None

    # ------------------------------------------------------------------ calendar

    def toggle_calendar_panel(self) -> None:
        if self._main_view == "downloads":
            self.toggle_downloads_calendar_panel()
            return
        if self.calendar_visible:
            self._calendar_enabled = False
            self.hide_calendar_panel()
        else:
            self._calendar_enabled = True
            self.show_calendar_panel()

    def _calendar_min_root_width(self) -> int:
        return (
            self._sidebar_effective_width()
            + 48
            + self._calendar_required_width()
        )

    def _close_calendar_window(self) -> None:
        window = self.calendar_window
        self.calendar_window = None
        self.window_calendar = None
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except tk.TclError:
                pass

    def show_calendar_panel(self) -> None:
        self._calendar_enabled = True
        if self.calendar_visible:
            self.dock_calendar.populate(self.rows, self.username)
            return
        self._close_calendar_window()
        self._calendar_auto_hidden = False
        self._grow_window_for_calendar()
        self._dock_calendar()
        self._layout_panes(self.list_content.winfo_width())

    def hide_calendar_panel(self) -> None:
        self._calendar_enabled = False
        self._calendar_auto_hidden = False
        if not self.calendar_visible:
            return
        self.calendar_visible = False
        self.calendar_pane.pack_forget()
        self._update_calendar_button_active()
        try:
            self.root.minsize(1040, 680)
        except tk.TclError:
            pass
        restore = self._calendar_restore_width
        self._calendar_restore_width = None
        if restore is not None:
            try:
                current = int(self.root.winfo_width())
                height = int(self.root.winfo_height())
            except tk.TclError:
                current = 0
                height = 760
            if abs(current - self._calendar_open_width) <= 8:
                try:
                    self.root.geometry(f"{restore}x{height}")
                except tk.TclError:
                    pass
        self._layout_panes(self.list_content.winfo_width())

    def _grow_window_for_calendar(self) -> None:
        needed = self._calendar_min_root_width()
        screen = self.root.winfo_screenwidth()
        target = min(needed, max(1040, screen - 20))
        try:
            self.root.minsize(target, 680)
        except tk.TclError:
            pass
        try:
            current = int(self.root.winfo_width())
            height = int(self.root.winfo_height())
        except tk.TclError:
            return
        if height < 200:
            height = 760
        self._calendar_open_width = target
        if current < target:
            self._calendar_restore_width = current
            try:
                self.root.geometry(f"{target}x{height}")
            except tk.TclError:
                pass
        else:
            self._calendar_restore_width = None

    def open_calendar_window(self) -> None:
        if self.calendar_visible:
            self.hide_calendar_panel()
        self._calendar_auto_hidden = False
        window = self.calendar_window
        if window is not None and window.winfo_exists():
            window.lift()
            if self.window_calendar is not None:
                self.window_calendar.populate(self.rows, self.username)
            return
        window = tk.Toplevel(self.root)
        window.title("Sugar Scraper · Calendar")
        window.configure(bg=BG)
        window.geometry("840x760")
        window.minsize(600, 520)
        self.calendar_window = window
        self.window_calendar = CalendarPanel(window, self)
        if sys.platform == "win32":
            _enable_dark_title_bar(window)  # type: ignore[arg-type]
        self.window_calendar.populate(self.rows, self.username)

    def open_calendar(self) -> None:
        window = self.calendar_window
        if window is not None and window.winfo_exists():
            window.lift()
            self._populate_calendar()
            return

        window = tk.Toplevel(self.root)
        window.title("Sugar Scraper · Calendar")
        window.configure(bg=BG)
        window.geometry("840x760")
        window.minsize(600, 520)
        self.calendar_window = window

        header = tk.Frame(window, bg=BG)
        header.pack(fill="x", padx=20, pady=(18, 6))
        top = tk.Frame(header, bg=BG)
        top.pack(fill="x")
        tk.Label(
            top,
            text="Calendar",
            bg=BG,
            fg=TEXT,
            font=(self.font_family, 20, "bold"),
            anchor="w",
        ).pack(side="left")
        controls = tk.Frame(top, bg=BG)
        controls.pack(side="right")
        tk.Label(
            controls,
            text="YEAR",
            bg=BG,
            fg=FAINT,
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

        self.calendar_summary = tk.Label(
            header,
            text="",
            bg=BG,
            fg=MUTED,
            font=(self.font_family, 10),
            anchor="w",
            justify="left",
        )
        self.calendar_summary.pack(fill="x", anchor="w", pady=(6, 0))

        legend = tk.Frame(header, bg=BG)
        legend.pack(fill="x", pady=(8, 0))
        tk.Label(
            legend,
            text="Each dot is a reel:",
            bg=BG,
            fg=FAINT,
            font=(self.font_family, 8),
        ).pack(side="left")
        for dots, label in ((1, "1"), (2, "2"), (3, "3+")):
            tk.Label(
                legend,
                text="●" * dots,
                bg=BG,
                fg=ACCENT,
                font=(self.font_family, 8),
            ).pack(side="left", padx=(8, 2))
            tk.Label(
                legend,
                text=label,
                bg=BG,
                fg=FAINT,
                font=(self.font_family, 8),
            ).pack(side="left")

        body = tk.Frame(window, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(8, 4))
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
        self.calendar_canvas.bind("<Leave>", self._on_calendar_leave)
        self.calendar_canvas.bind("<Button-1>", self._on_calendar_click)
        self.calendar_canvas.bind("<Button-3>", self._on_calendar_copy)
        self.calendar_canvas.bind("<Configure>", self._on_calendar_configure)

        self.calendar_status = tk.Label(
            window,
            text="Click a date to show its reels in the list · right-click to copy its links.",
            bg=BG,
            fg=FAINT,
            font=(self.font_family, 9),
            anchor="w",
        )
        self.calendar_status.pack(fill="x", padx=20, pady=(0, 14))

        self._calendar_months = []
        self._calendar_cells = {}
        self._calendar_hover = None
        self._calendar_layout_after = None
        self._calendar_last_width = 0

        if sys.platform == "win32":
            _enable_dark_title_bar(window)  # type: ignore[arg-type]
        self._populate_calendar()

    def _populate_calendar(self) -> None:
        canvas = getattr(self, "calendar_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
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
            self._calendar_months = []
            canvas.delete("all")
            self.calendar_summary.config(text=f"@{self.username} · no dated reels yet")
            self.calendar_status.config(text="Sync reels to see their post dates.")
            canvas.configure(scrollregion=(0, 0, 0, 0))
            return

        days = sorted(counts)
        first, last = days[0], days[-1]
        years = ["All years"] + [
            str(year) for year in sorted({d.year for d in counts}, reverse=True)
        ]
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
        if not str(self.calendar_status.cget("text")).startswith(
            ("Copied", "Showing", "Cleared")
        ):
            self.calendar_status.config(
                text="Click a date to show its reels in the list · right-click to copy its links."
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
        self._calendar_months = months
        self._layout_calendar()

    def _layout_calendar(self) -> None:
        canvas = getattr(self, "calendar_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        self._calendar_layout_after = None
        self._calendar_hover = None
        canvas.delete("all")
        self._calendar_cells = {}
        months = getattr(self, "_calendar_months", [])
        if not months:
            canvas.configure(scrollregion=(0, 0, 0, 0))
            return
        width = canvas.winfo_width()
        if width <= 1:
            width = 780
        cell = 30
        gap = 4
        pad = 12
        month_w = 7 * (cell + gap) - gap + 24
        month_h = 264
        columns = max(1, min(4, int((width - pad) // (month_w + pad))))
        rows = (len(months) + columns - 1) // columns
        total_w = columns * month_w + (columns + 1) * pad
        total_h = rows * month_h + (rows + 1) * pad
        offset_x = max(0, (width - total_w) // 2)
        canvas.configure(scrollregion=(0, 0, total_w + 2 * offset_x, total_h))
        counts = self._calendar_counts_cache
        for index, month in enumerate(months):
            column = index % columns
            row = index // columns
            ox = offset_x + pad + column * (month_w + pad)
            oy = pad + row * (month_h + pad)
            self._draw_calendar_month(
                canvas, month, counts, ox, oy, cell, gap, month_w, month_h
            )

    def _draw_calendar_month(
        self,
        canvas: tk.Canvas,
        month: date,
        counts: dict[date, int],
        ox: int,
        oy: int,
        cell: int,
        gap: int,
        month_w: int,
        month_h: int,
    ) -> None:
        _draw_round_rect(
            canvas,
            ox,
            oy,
            ox + month_w,
            oy + month_h,
            10,
            fill=CARD_BG,
            outline=BORDER,
            width=1,
        )
        canvas.create_text(
            ox + 12,
            oy + 14,
            text=month.strftime("%B %Y"),
            anchor="w",
            fill=TEXT,
            font=(self.font_family, 11, "bold"),
        )
        month_total = sum(
            count
            for day, count in counts.items()
            if day.year == month.year and day.month == month.month
        )
        if month_total:
            canvas.create_text(
                ox + month_w - 12,
                oy + 14,
                text=f"{month_total} reel(s)",
                anchor="e",
                fill=FAINT,
                font=(self.font_family, 8),
            )
        for index, name in enumerate(CAL_DAYS):
            x = ox + 12 + index * (cell + gap) + cell / 2
            canvas.create_text(
                x,
                oy + 36,
                text=name,
                fill=FAINT,
                font=(self.font_family, 7, "bold"),
            )

        offset = month.weekday()
        days_in_month = monthrange(month.year, month.month)[1]
        today = datetime.now(timezone.utc).date()
        for day_number in range(1, days_in_month + 1):
            slot = offset + day_number - 1
            column = slot % 7
            row = slot // 7
            x = ox + 12 + column * (cell + gap)
            y = oy + 50 + row * (cell + gap)
            current = date(month.year, month.month, day_number)
            count = counts.get(current, 0)
            fill = CAL_FILLS.get(min(count, 4), CAL_FILLS[0])
            tag = f"d:{current.isoformat()}"
            if current == today:
                outline, outline_width = ACCENT, 2
            else:
                outline, outline_width = BORDER, 1
            rect = canvas.create_rectangle(
                x,
                y,
                x + cell,
                y + cell,
                fill=fill,
                outline=outline,
                width=outline_width,
                tags=(tag, f"cell:{current.isoformat()}"),
            )
            self._calendar_cells[current.isoformat()] = rect
            canvas.create_text(
                x + cell / 2,
                y + 11,
                text=str(day_number),
                fill=TEXT if count else FAINT,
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

    def _update_calendar_status(self, day: date) -> None:
        count = self._calendar_counts_cache.get(day, 0)
        if count:
            text = (
                f"{day.strftime('%b %d, %Y')} (UTC) · {count} reel(s) · "
                "click to show in the list · right-click to copy"
            )
        else:
            text = f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
        self.calendar_status.config(text=text)

    def _calendar_highlight(self, day: date | None, hovered: bool) -> None:
        canvas = getattr(self, "calendar_canvas", None)
        if canvas is None or day is None:
            return
        item = self._calendar_cells.get(day.isoformat())
        if not item:
            return
        if hovered:
            canvas.itemconfigure(item, outline=TEXT, width=2)
        elif day == datetime.now(timezone.utc).date():
            canvas.itemconfigure(item, outline=ACCENT, width=2)
        else:
            canvas.itemconfigure(item, outline=BORDER, width=1)

    def _on_calendar_motion(self, event: tk.Event) -> None:
        day = self._calendar_day_at(event)
        previous = getattr(self, "_calendar_hover", None)
        if day == previous:
            return
        if previous is not None:
            self._calendar_highlight(previous, False)
        self._calendar_hover = day
        if day is None:
            self.calendar_status.config(
                text="Click a date to show its reels in the list · right-click to copy its links."
            )
            return
        self._calendar_highlight(day, True)
        self._update_calendar_status(day)

    def _on_calendar_leave(self, _event: tk.Event) -> None:
        previous = getattr(self, "_calendar_hover", None)
        if previous is not None:
            self._calendar_highlight(previous, False)
        self._calendar_hover = None
        self.calendar_status.config(
            text="Click a date to show its reels in the list · right-click to copy its links."
        )

    def _on_calendar_configure(self, event: tk.Event) -> None:
        width = int(event.width)
        if abs(width - getattr(self, "_calendar_last_width", 0)) < 20:
            return
        self._calendar_last_width = width
        after = getattr(self, "_calendar_layout_after", None)
        if after is not None:
            try:
                self.calendar_canvas.after_cancel(after)
            except tk.TclError:
                pass
        self._calendar_layout_after = self.calendar_canvas.after(
            60, self._layout_calendar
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
        if self.date_filter == day:
            self.clear_date_filter()
            self.calendar_status.config(
                text=f"Cleared the date filter for {day.strftime('%b %d, %Y')}."
            )
            self.log_line(f"Cleared date filter ({day.isoformat()}).")
            return
        self.set_date_filter(day)
        self.calendar_status.config(
            text=(
                f"Showing {len(urls)} reel(s) from {day.strftime('%b %d, %Y')} "
                "in the list."
            )
        )
        self.log_line(f"Filtered list to {day.isoformat()} ({len(urls)} reels).")

    def _on_calendar_copy(self, event: tk.Event) -> str | None:
        day = self._calendar_day_at(event)
        if day is None:
            return None
        urls = self._calendar_urls_by_day.get(day, [])
        if not urls:
            self.calendar_status.config(
                text=f"{day.strftime('%b %d, %Y')} (UTC) · no reels"
            )
            return "break"
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(urls))
            self.root.update_idletasks()
        except tk.TclError:
            return "break"
        self.calendar_status.config(
            text=f"Copied {len(urls)} link(s) from {day.strftime('%b %d, %Y')}."
        )
        self.log_line(f"Copied {len(urls)} link(s) from {day.isoformat()}.")
        return "break"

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
        if self.calendar_visible:
            self.dock_calendar.populate(self.rows, self.username)
        window = self.calendar_window
        if (
            window is not None
            and window.winfo_exists()
            and self.window_calendar is not None
        ):
            self.window_calendar.populate(self.rows, self.username)

    def _show_notice(self, text: str, *, error: bool = False) -> None:
        if self._notice_after is not None:
            try:
                self.root.after_cancel(self._notice_after)
            except tk.TclError:
                pass
        self.status_label.configure(text=text, fg=ACCENT if error else SUCCESS)
        self._notice_after = self.root.after(5000, self._clear_notice)

    def _clear_notice(self) -> None:
        self._notice_after = None
        self._update_selection_status()

    def _update_selection_status(self) -> None:
        if self._query_active:
            text = f"{self._shown_count} of {len(self.rows)} reels"
        else:
            text = f"{len(self.rows)} reels"
        sent_count = sum(
            1
            for record in self.rows
            if str(record.get("shortcode") or "") in self.sent
        )
        if sent_count:
            text += f" · {sent_count} sent"
        self.status_label.config(text=f"@{self.username} · {text}", fg=MUTED)
        selected = len(self.grid.selection())
        self.copy_video_button.configure(
            text=f"Copy video ({selected})" if selected else "Copy video"
        )

    def _update_action_states(self) -> None:
        if self.busy:
            return
        selection = self.grid.selection()
        has_selection = bool(selection)
        target_state = "normal" if has_selection else "disabled"
        self.download_button.configure(state=target_state)
        self.copy_video_button.configure(state=target_state)
        self.download_audio_button.configure(state=target_state)
        self.copy_button.configure(state=target_state)
        self.sent_action_button.configure(state=target_state)
        self.list_sent_button.configure(state=target_state)
        self.open_button.configure(state=target_state)
        self._update_transport_controls()
        if has_selection:
            self.selection_label.configure(text=f"{len(selection)} selected", fg=TEXT)
            codes = self._selected_codes()
            all_sent = bool(codes) and all(code in self.sent for code in codes)
            sent_text = "Mark unsent" if all_sent else "Mark sent"
        else:
            self.selection_label.configure(text="Nothing selected", fg=FAINT)
            sent_text = "Mark sent"
        self.sent_action_button.configure(text=sent_text)
        self.list_sent_button.configure(text=sent_text)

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
        for iid in self.grid.visible_iids(limit):
            record = self._record_for_iid(iid)
            if record is not None:
                visible.append(record)
        return visible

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
        self._clear_thumb_cache(code)
        self._preview_cache.pop(code, None)
        self.grid.redraw()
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

    def toggle_log(self) -> None:
        if self.log_body.winfo_manager():
            self.log_body.pack_forget()
            self.log_toggle_button.configure(text="Show")
        else:
            self.log_body.configure(height=self._log_height)
            self.log_body.pack(fill="x")
            self.log.see("end")
            self.log_toggle_button.configure(text="Hide")

    def _draw_log_grip(self, _event: tk.Event | None = None) -> None:
        try:
            width = max(1, self.log_grip.winfo_width())
            self.log_grip.delete("all")
            color = MUTED if self._log_grip_active else BORDER
            self.log_grip.create_line(
                width / 2 - 22,
                5,
                width / 2 + 22,
                5,
                fill=color,
                width=3,
                capstyle="round",
            )
        except tk.TclError:
            pass

    def _log_grip_enter(self, _event: tk.Event) -> None:
        self._log_grip_active = True
        self._draw_log_grip()

    def _log_grip_leave(self, _event: tk.Event) -> None:
        if not self._log_resizing:
            self._log_grip_active = False
            self._draw_log_grip()

    def _start_log_resize(self, event: tk.Event) -> None:
        if not self.log_body.winfo_manager():
            self.log_body.configure(height=self._log_height)
            self.log_body.pack(fill="x")
            self.log_toggle_button.configure(text="Hide")
        self._log_resizing = True
        self._log_grip_active = True
        self._log_drag_start_y = int(getattr(event, "y_root", getattr(event, "y", 0)))
        self._log_drag_start_h = max(
            44, self.log_body.winfo_height() or self._log_height
        )
        try:
            content_h = self.list_content.winfo_height()
        except tk.TclError:
            content_h = 0
        self._log_max_h = self._log_drag_start_h + max(0, content_h - 190)
        self._draw_log_grip()

    def _drag_log_resize(self, event: tk.Event) -> None:
        if not self._log_resizing:
            return
        y = int(getattr(event, "y_root", getattr(event, "y", 0)))
        height = self._log_drag_start_h + (self._log_drag_start_y - y)
        height = max(44, min(self._log_max_h, height))
        if height != self._log_height:
            self._log_height = height
            try:
                self.log_body.configure(height=height)
            except tk.TclError:
                pass

    def _end_log_resize(self, _event: tk.Event) -> None:
        self._log_resizing = False
        self._log_grip_active = False
        self._draw_log_grip()

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self._stop_preview_video(delete=True)
        except Exception:
            pass
        try:
            self._cleanup_clipboard_on_exit()
        finally:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def _cleanup_clipboard_on_exit(self) -> None:
        slot = self._clipboard_slot
        self._clipboard_slot = None
        if slot is None:
            return
        files = [path for path in slot.iterdir() if path.is_file()]
        holds = clipboard.clipboard_holds_any(files) if files else False
        if holds is False:
            shutil.rmtree(slot, ignore_errors=True)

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
                elif kind == "preview_video_ready":
                    self._on_preview_video_ready(value)
                elif kind == "preview_video_failed":
                    self._on_preview_video_failed(value)
                elif kind == "downloads_thumb_ready":
                    self._on_downloads_thumb_ready(str(value))
                elif kind == "compacted":
                    self._compacting = False
                    if value:
                        self.log_line(f"Compacted {int(value)} preview(s).")
                    self.refresh()
                elif kind == "notice":
                    text, error = value
                    self._show_notice(str(text), error=bool(error))
                elif kind == "done":
                    self._set_busy(False)
                elif kind == "quit":
                    self._on_close()
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    # --------------------------------------------------------------- task runner

    def _buttons(self) -> list[PillButton]:
        buttons = [
            self.login_button,
            self.sync_button,
            self.profile_load_button,
            self.refresh_button,
            self.sort_button,
            self.select_all_button,
            self.download_button,
            self.copy_video_button,
            self.download_audio_button,
            self.copy_button,
            self.sent_action_button,
            self.list_sent_button,
            self.fetch_previews_button,
            self.calendar_button,
            self.calendar_rail_button,
            self.preview_fetch_button,
            self.preview_play_button,
            self.preview_sound_button,
            self.open_button,
        ]
        if self.update_button is not None:
            buttons.append(self.update_button)
        buttons.extend(self.filter_buttons.values())
        buttons.append(self.date_chip)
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
        self._update_transport_controls()
        if not busy:
            self._update_action_states()
            self._schedule_visible_previews()
            if getattr(self, "_main_view", "reels") == "downloads":
                self.refresh_downloads_view()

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
        # The shared feed never needs an Instagram login, so pull it first: people
        # without an account (or without a session) still receive new links.
        payload = store.load(username)
        pulled = self._pull_shared(username, payload)
        if pulled:
            payload = store.load(username)

        if not self._has_any_session():
            if pulled:
                self._finish_sync(username, pulled, publish=False)
                self.post_log(
                    "Not logged in, so only the shared feed was synced. "
                    "Click Login to scrape Instagram directly."
                )
            else:
                self.post_log(
                    "Not logged in. Click Login, or log in at instagram.com in Firefox, then retry."
                )
            return

        session = firefox.find_session()
        if session is not None:
            self.post_log(f"Using the Instagram session from Firefox: {session.profile}")

        known = store.shortcodes(payload)
        browser.ensure_dirs()
        self.post_log(f"Looking for new reels from @{username}...")
        reels: list[collect.Reel] = []
        with browser.browser_context(
            headless=False,
            engine="firefox",
            import_firefox=True,
        ) as ctx:
            if not browser.has_session(ctx):
                if pulled:
                    self._finish_sync(username, pulled, publish=False)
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

        self._finish_sync(username, pulled + [reel.to_dict() for reel in reels])

    def _finish_sync(
        self,
        username: str,
        fresh: list[dict[str, Any]],
        *,
        publish: bool = True,
    ) -> None:
        total = self._archive_total(username)
        if total:
            self.post_log(f"Archive for @{username} now has {total} reels.")
        self.queue.put(("refresh", None))
        if fresh and publish:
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
        selection = self.grid.selection()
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

    def _download_targets(self) -> list[dict[str, Any]]:
        chosen = set(self.grid.selection())
        if not chosen:
            return []
        return [
            self.rows[int(iid)]
            for iid in self.grid.get_children()
            if iid in chosen
        ]

    def on_download(self) -> None:
        selected = self._download_targets()
        if not selected:
            messagebox.showinfo(
                "Sugar Scraper",
                "Select one or more rows with Ctrl/Shift first.",
            )
            return
        account = self.username
        self._run(lambda: self._download_records(selected, username=account))

    def on_download_audio(self) -> None:
        selected = self._download_targets()
        if not selected:
            messagebox.showinfo(
                "Sugar Scraper",
                "Select one or more rows with Ctrl/Shift first.",
            )
            return
        account = self.username
        self._run(
            lambda: self._download_records(selected, username=account, audio=True)
        )

    def on_copy_video(self) -> None:
        selected = self._download_targets()
        if not selected:
            messagebox.showinfo(
                "Sugar Scraper",
                "Select one or more rows with Ctrl/Shift first.",
            )
            return
        self._run(lambda: self._copy_video_records(selected))

    def _copy_video_records(self, records: list[dict[str, Any]]) -> None:
        try:
            slot = clipboard.new_slot()
        except OSError as exc:
            self.post_log(f"Copy failed: {exc}")
            self.queue.put(("notice", ("Could not copy video to clipboard.", True)))
            return
        cookie = self._cookie_file()
        if cookie is not None:
            self.post_log(f"Using saved Instagram cookies for yt-dlp: {cookie}")
        else:
            self.post_log("No saved cookies; trying an anonymous yt-dlp download.")

        paths: list[Path] = []
        failures = 0
        for record in records:
            url = record.get("url")
            if not url:
                continue
            self.post_log(f"Downloading video for clipboard: {url}")
            try:
                path = downloader.download(str(url), slot, cookie)
                paths.append(path)
            except downloader.DownloadFailed as exc:
                failures += 1
                self.post_log(f"  failed: {exc}")

        if not paths:
            shutil.rmtree(slot, ignore_errors=True)
            self.post_log("Copy failed: no video was downloaded.")
            self.queue.put(("notice", ("Could not copy video to clipboard.", True)))
            return

        try:
            clipboard.set_files(paths)
        except clipboard.ClipboardError as exc:
            shutil.rmtree(slot, ignore_errors=True)
            self.post_log(f"Copy failed: {exc}")
            self.queue.put(("notice", ("Could not copy video to clipboard.", True)))
            return

        previous = self._clipboard_slot
        self._clipboard_slot = slot
        if previous is not None and previous != slot:
            shutil.rmtree(previous, ignore_errors=True)

        label = "1 video" if len(paths) == 1 else f"{len(paths)} videos"
        extra = f" ({failures} failed)" if failures else ""
        self.post_log(f"Copied {label} to the clipboard. Paste it now.{extra}")
        self.queue.put(("notice", (f"Copied {label} to the clipboard.", False)))

    def on_open_reel(self) -> None:
        selection = self.grid.selection()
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
            self.post_log(f"Using saved Instagram cookies for yt-dlp: {cookie}")
        else:
            self.post_log("No saved cookies; trying an anonymous yt-dlp download.")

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
            except downloader.DownloadFailed as exc:
                failures += 1
                self.post_log(f"  failed: {exc}")

        succeeded = len(records) - failures
        self.post_log(
            f"Done ({kind}). {succeeded} succeeded, {failures} failed. Folder: {out_dir}"
        )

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
