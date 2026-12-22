"""Main GUI application for prefix-file-sort built with CustomTkinter."""

import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    HAS_DND = False

from prefix_file_sort import __version__
from prefix_file_sort.core import (
    INVALID_FOLDER_CHARS_RE,
    FileGrouper,
    format_file_size,
)
from prefix_file_sort.i18n import I18n, get_i18n, set_language
from prefix_file_sort.themes import DARK_THEME, LIGHT_THEME, ThemeManager, get_theme_manager, set_theme

# Settings storage path (primary: user home directory; fallback: application directory)
APP_SETTINGS_FILE = os.path.join(Path.home(), ".prefix_file_sort_settings.json")
APP_SETTINGS_FILE_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".app_settings.json")

_MAX_DISPLAY_LOG_LINES = 5000
_QUEUE_POLL_INTERVAL_MS = 40
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)")
_WIN_DRIVE_URI_RE = re.compile(r"^/[A-Za-z]:/")

_BTN_DISABLED_FG = ("#D1D5DB", "#374151")
_BTN_DISABLED_TEXT = ("#6B7280", "#9CA3AF")

_STATUS_SUCCESS_COLOR = ("#198754", "#4CAF50")
_STATUS_WARN_COLOR = ("#D97706", "#FFB300")
_STATUS_ERROR_COLOR = ("#DC3545", "#EF5350")
_STATUS_DEFAULT_COLOR = ("#1A1A1A", "#E0E0E0")

SORT_MODES = [
    ("name", "sort_name"),
    ("natural", "sort_natural"),
    ("mtime_newest", "sort_mtime_newest"),
    ("mtime_oldest", "sort_mtime_oldest"),
    ("size_largest", "sort_size_largest"),
    ("size_smallest", "sort_size_smallest"),
]

CONFLICT_POLICIES = [
    ("Skip", "conflict_skip"),
    ("Overwrite", "conflict_overwrite"),
    ("Auto-Rename", "conflict_auto_rename"),
]

THEME_OPTIONS = [
    ("light", "theme_light"),
    ("dark", "theme_dark"),
    ("system", "theme_system"),
]


def _monospace_font_family() -> str:
    if sys.platform == "win32":
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


def parse_drop_path(raw_data: str, splitlist_func: Optional[Callable[[str], Tuple[str, ...]]] = None) -> str:
    """Parse a drag-and-drop payload (Tcl braced paths or ``file://`` URIs) into a local path."""
    candidate = ""
    if splitlist_func is not None:
        try:
            items = splitlist_func(raw_data)
            if items:
                candidate = items[0]
        except Exception:
            candidate = ""
    if not candidate:
        candidate = raw_data.strip().strip("{}").strip()

    if candidate.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(candidate)
        path_part = urllib.parse.unquote(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path_part = f"//{parsed.netloc}{path_part}"
        elif _WIN_DRIVE_URI_RE.match(path_part):
            path_part = path_part[1:]
        candidate = path_part

    return candidate


def load_settings() -> Dict[str, Any]:
    """Load application settings from file."""
    for settings_path in (APP_SETTINGS_FILE, APP_SETTINGS_FILE_LOCAL):
        try:
            if os.path.exists(settings_path):
                with open(settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
        except Exception:
            continue
    return {"theme": "dark", "language": "en"}


def save_settings(settings: Dict[str, Any]) -> None:
    """Atomically save application settings to file."""
    for settings_path in (APP_SETTINGS_FILE, APP_SETTINGS_FILE_LOCAL):
        parent = os.path.dirname(os.path.abspath(settings_path))
        tmp_path = os.path.join(parent, f".prefix_file_sort_settings.{uuid.uuid4().hex[:6]}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, settings_path)
            return
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            continue


def _resolve_icon_path() -> Optional[str]:
    search_dirs: List[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(meipass)
    module_dir = os.path.dirname(os.path.abspath(__file__))
    search_dirs.append(module_dir)
    search_dirs.append(os.path.dirname(os.path.dirname(module_dir)))

    for base_dir in search_dirs:
        for icon_name in ("app.ico", "icon.ico", "prefix_file_sort.ico"):
            icon_path = os.path.join(base_dir, icon_name)
            if os.path.exists(icon_path):
                return icon_path
    return None


if HAS_DND:
    class CTkWithDnD(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.TkdndVersion = TkinterDnD._require(self)
else:
    class CTkWithDnD(ctk.CTk):
        pass


class SettingsDialog:
    """Settings dialog for theme and language selection with instant UI update."""

    def __init__(self, parent, i18n: I18n, theme_mgr: ThemeManager, app):
        self.i18n = i18n
        self.theme_mgr = theme_mgr
        self.app = app
        self.settings = app.settings

        self.dialog = ctk.CTkToplevel(parent)
        self.dialog.title(i18n("settings_title"))
        self.dialog.geometry("440x320")
        self.dialog.resizable(False, False)
        self.dialog.bind("<Escape>", lambda _e: self.dialog.destroy())

        # Do NOT call self.dialog.grab_set() as modal grabs during live theme/language switching cause event loop deadlocks on Windows.
        self.dialog.after(100, self._safe_focus)

        self.dialog.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.dialog.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.dialog.winfo_height()) // 2
        self.dialog.geometry(f"+{x}+{y}")

        self._create_widgets()

    def _safe_focus(self):
        try:
            if self.dialog.winfo_exists():
                self.dialog.focus_force()
        except Exception:
            pass

    def _theme_display_for_code(self, code: str) -> str:
        for c, key in THEME_OPTIONS:
            if c == code:
                return self.i18n(key)
        return self.i18n("theme_dark")

    def _theme_code_for_display(self, display: str) -> str:
        for code, key in THEME_OPTIONS:
            if self.i18n(key) == display:
                return code
        return "dark"

    def _create_widgets(self):
        i18n = self.i18n

        self.main_frame = ctk.CTkFrame(self.dialog, corner_radius=10)
        self.main_frame.pack(fill="both", expand=True, padx=15, pady=15)

        self.lbl_title = ctk.CTkLabel(
            self.main_frame,
            text=i18n("settings_title"),
            font=ctk.CTkFont(size=18, weight="bold"),
        )
        self.lbl_title.pack(anchor="w", padx=15, pady=(15, 10))

        # Language Selection
        self.lbl_lang = ctk.CTkLabel(self.main_frame, text=i18n("language"), font=ctk.CTkFont(size=13))
        self.lbl_lang.pack(anchor="w", padx=15, pady=(5, 2))

        current_lang = "English" if i18n.language == "en" else "中文"
        self.seg_lang = ctk.CTkSegmentedButton(
            self.main_frame,
            values=["English", "中文"],
            command=self._on_lang_change,
        )
        self.seg_lang.set(current_lang)
        self.seg_lang.pack(fill="x", padx=15, pady=(0, 15))

        # Theme Selection
        self.lbl_theme = ctk.CTkLabel(self.main_frame, text=i18n("theme"), font=ctk.CTkFont(size=13))
        self.lbl_theme.pack(anchor="w", padx=15, pady=(5, 2))

        current_theme_code = self.settings.get("theme", "dark").lower()
        if current_theme_code not in ("light", "dark", "system"):
            current_theme_code = "dark"
        theme_values = [i18n(k) for _, k in THEME_OPTIONS]
        self.seg_theme = ctk.CTkSegmentedButton(
            self.main_frame,
            values=theme_values,
            command=self._on_theme_change,
        )
        self.seg_theme.set(self._theme_display_for_code(current_theme_code))
        self.seg_theme.pack(fill="x", padx=15, pady=(0, 12))

        # Close Button & Version Footer
        footer = ctk.CTkFrame(self.main_frame, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=15, pady=(0, 12))

        self.lbl_version = ctk.CTkLabel(
            footer,
            text=f"v{__version__}",
            font=ctk.CTkFont(size=11),
            text_color=("#6B7280", "#9CA3AF"),
        )
        self.lbl_version.pack(side="left", anchor="s")

        self.btn_close = ctk.CTkButton(footer, text=i18n("close"), command=self.dialog.destroy, width=100)
        self.btn_close.pack(side="right")

    def _on_lang_change(self, value: str):
        lang_code = "en" if value == "English" else "zh"
        self.i18n.language = lang_code
        self.settings["language"] = lang_code
        save_settings(self.settings)
        set_language(lang_code)

        # Asynchronously update UI labels to prevent event loop deadlock
        self.dialog.after(10, self._apply_lang_update)

    def _apply_lang_update(self):
        try:
            if self.dialog.winfo_exists():
                self.dialog.title(self.i18n("settings_title"))
                self.lbl_title.configure(text=self.i18n("settings_title"))
                self.lbl_lang.configure(text=self.i18n("language"))
                self.lbl_theme.configure(text=self.i18n("theme"))
                self.btn_close.configure(text=self.i18n("close"))
                current_theme_code = self.settings.get("theme", "dark").lower()
                if current_theme_code not in ("light", "dark", "system"):
                    current_theme_code = "dark"
                self.seg_theme.configure(values=[self.i18n(k) for _, k in THEME_OPTIONS])
                self.seg_theme.set(self._theme_display_for_code(current_theme_code))
        except Exception:
            pass
        self.app.update_ui_language()

    def _on_theme_change(self, value: str):
        theme_code = self._theme_code_for_display(value)
        self.settings["theme"] = theme_code
        save_settings(self.settings)
        resolved = theme_code if theme_code in ("light", "dark") else "dark"
        self.theme_mgr.set_theme(resolved)
        # Asynchronously schedule theme switch on next event loop tick
        self.dialog.after(10, lambda tc=theme_code: self.app.apply_appearance_mode(tc))


class FileGrouperApp:
    """Main application GUI using CustomTkinter."""

    def __init__(self, master: CTkWithDnD, initial_folder: Optional[str] = None):
        self.master = master
        self.settings = load_settings()
        self.i18n = get_i18n()
        self.theme_mgr = get_theme_manager()
        self._settings_dlg: Optional[SettingsDialog] = None
        self._initial_folder = initial_folder

        lang = self.settings.get("language", "en")
        if lang not in ("en", "zh"):
            lang = "en"
        self.i18n.language = lang
        self._last_example_text = self.i18n("custom_folder_example")

        initial_theme = self.settings.get("theme", "dark")
        if initial_theme not in ("light", "dark", "system"):
            initial_theme = "dark"
        ctk.set_appearance_mode(initial_theme)
        set_theme(initial_theme if initial_theme in ("light", "dark") else "dark")

        self.source_path: Optional[Path] = None
        self.grouper: Optional[FileGrouper] = None

        self._conflict_policy_code = self.settings.get("conflict_policy", "Skip")
        if self._conflict_policy_code not in ("Skip", "Overwrite", "Auto-Rename"):
            self._conflict_policy_code = "Skip"

        self._sort_mode_code = self.settings.get("sort_mode", "name")
        if self._sort_mode_code not in {c for c, _ in SORT_MODES}:
            self._sort_mode_code = "name"

        self._is_busy = False
        self._can_execute = False
        self._closing = False
        self._poll_after_id: Optional[str] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._ui_queue: "queue.Queue[tuple]" = queue.Queue()
        self._log_lines: List[str] = []
        self._displayed_log_lines = 0

        self._status_key = "status_ready"
        self._status_kwargs: Dict[str, Any] = {}
        self._status_color: Any = _STATUS_DEFAULT_COLOR

        self.master.title(self.i18n("app_title"))
        self.master.geometry(self._initial_geometry())
        self.master.minsize(820, 660)
        self.master.protocol("WM_DELETE_WINDOW", self._on_close)

        self.create_widgets()
        self._bind_shortcuts()
        self._restore_saved_inputs()
        self._apply_log_theme()
        self.update_ui_language()
        self._on_numbering_toggle()
        self._refresh_button_states()
        self._poll_ui_queue()

    def _initial_geometry(self) -> str:
        saved = str(self.settings.get("window_geometry", ""))
        match = _GEOMETRY_RE.match(saved)
        if match:
            width = max(820, int(match.group(1)))
            height = max(660, int(match.group(2)))
            return f"{width}x{height}"
        return "980x760"

    def _bind_shortcuts(self) -> None:
        self.master.bind("<Control-o>", self._shortcut_browse)
        self.master.bind("<Control-O>", self._shortcut_browse)
        self.master.bind("<F5>", self._shortcut_preview)
        self.master.bind("<Control-p>", self._shortcut_preview)
        self.master.bind("<Control-P>", self._shortcut_preview)
        self.master.bind("<Control-comma>", lambda _e: self.open_settings())

    def _shortcut_browse(self, _event=None) -> None:
        if not self._is_busy:
            self.browse_folder()

    def _shortcut_preview(self, _event=None) -> None:
        if not self._is_busy:
            self.preview_groups()

    def create_widgets(self):
        i18n = self.i18n
        mono_font = _monospace_font_family()

        # Main container
        self.container = ctk.CTkFrame(self.master, corner_radius=0, fg_color="transparent")
        self.container.pack(fill="both", expand=True, padx=20, pady=15)

        # ----------------------------------------------------
        # Header Bar
        # ----------------------------------------------------
        header_frame = ctk.CTkFrame(self.container, fg_color="transparent")
        header_frame.pack(fill="x", pady=(0, 10))

        title_frame = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_frame.pack(side="left")

        self.lbl_app_title = ctk.CTkLabel(
            title_frame,
            text=i18n("app_title"),
            font=ctk.CTkFont(size=22, weight="bold"),
        )
        self.lbl_app_title.pack(anchor="w")

        # High-contrast Settings button in both Light & Dark modes
        self.btn_settings = ctk.CTkButton(
            header_frame,
            text="⚙ " + i18n("settings"),
            command=self.open_settings,
            width=110,
            fg_color=("#3B82F6", "#1F6AA5"),
            hover_color=("#2563EB", "#144E75"),
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.btn_settings.pack(side="right", anchor="ne")

        # ----------------------------------------------------
        # Source Folder Card
        # ----------------------------------------------------
        card_source = ctk.CTkFrame(self.container, corner_radius=10)
        card_source.pack(fill="x", pady=6)

        self.lbl_source = ctk.CTkLabel(
            card_source,
            text=i18n("source_folder"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.lbl_source.pack(anchor="w", padx=15, pady=(10, 4))

        src_input_frame = ctk.CTkFrame(card_source, fg_color="transparent")
        src_input_frame.pack(fill="x", padx=15, pady=(0, 12))

        self.entry_source = ctk.CTkEntry(
            src_input_frame,
            placeholder_text=i18n("drag_drop_hint"),
            font=ctk.CTkFont(size=12),
        )
        self.entry_source.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.entry_source.bind("<Return>", lambda _e: self._load_from_entry())

        self.btn_open_folder = ctk.CTkButton(
            src_input_frame,
            text=i18n("open_folder"),
            command=self.open_source_folder,
            width=105,
            fg_color=("#E5E7EB", "#3F3F46"),
            hover_color=("#D1D5DB", "#52525B"),
            text_color=("#1F2937", "#F3F4F6"),
            text_color_disabled=_BTN_DISABLED_TEXT,
            state="disabled",
        )
        self.btn_open_folder.pack(side="right", padx=(8, 0))

        self.btn_browse = ctk.CTkButton(
            src_input_frame,
            text=i18n("browse"),
            command=self.browse_folder,
            width=105,
            fg_color=("#3B82F6", "#1F6AA5"),
            hover_color=("#2563EB", "#144E75"),
            text_color="#FFFFFF",
            text_color_disabled=_BTN_DISABLED_TEXT,
        )
        self.btn_browse.pack(side="right")

        # Drag and Drop binding
        if HAS_DND:
            try:
                self.master.drop_target_register(DND_FILES)
                self.master.dnd_bind("<<Drop>>", self.on_drop)
            except Exception:
                pass

        # ----------------------------------------------------
        # Options & Robustness Card
        # ----------------------------------------------------
        card_options = ctk.CTkFrame(self.container, corner_radius=10)
        card_options.pack(fill="x", pady=6)

        opt_grid = ctk.CTkFrame(card_options, fg_color="transparent")
        opt_grid.pack(fill="x", padx=15, pady=12)
        opt_grid.columnconfigure(0, weight=1)
        opt_grid.columnconfigure(1, weight=1)

        # Left Column: Suffix, Delimiter & Extension Filter
        col_left = ctk.CTkFrame(opt_grid, fg_color="transparent")
        col_left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        suffix_delim_row = ctk.CTkFrame(col_left, fg_color="transparent")
        suffix_delim_row.pack(fill="x", pady=(0, 8))
        suffix_delim_row.columnconfigure(0, weight=1)
        suffix_delim_row.columnconfigure(1, weight=0)

        self.lbl_suffix = ctk.CTkLabel(
            suffix_delim_row,
            text=i18n("default_suffix"),
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_suffix.grid(row=0, column=0, sticky="w", pady=(0, 2))

        self.lbl_delimiter = ctk.CTkLabel(
            suffix_delim_row,
            text=i18n("delimiter"),
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_delimiter.grid(row=0, column=1, sticky="w", padx=(10, 0), pady=(0, 2))

        self.entry_suffix = ctk.CTkEntry(suffix_delim_row, font=ctk.CTkFont(size=12))
        self.entry_suffix.insert(0, " - series")
        self.entry_suffix.grid(row=1, column=0, sticky="ew")

        self.entry_delimiter = ctk.CTkEntry(
            suffix_delim_row,
            width=75,
            placeholder_text=i18n("delimiter_hint"),
            font=ctk.CTkFont(size=12),
        )
        self.entry_delimiter.insert(0, "-")
        self.entry_delimiter.grid(row=1, column=1, sticky="ew", padx=(10, 0))

        self.lbl_filter = ctk.CTkLabel(
            col_left,
            text=i18n("file_filter"),
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.lbl_filter.pack(anchor="w", pady=(0, 2))
        self.entry_filter = ctk.CTkEntry(
            col_left,
            placeholder_text=i18n("file_filter_hint"),
            font=ctk.CTkFont(size=12),
        )
        self.entry_filter.pack(fill="x")

        # Right Column: Robustness Settings
        col_right = ctk.CTkFrame(opt_grid, corner_radius=8)
        col_right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        self.lbl_robustness = ctk.CTkLabel(
            col_right,
            text=i18n("robustness_settings"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.lbl_robustness.pack(anchor="w", padx=12, pady=(8, 6))

        robust_inner = ctk.CTkFrame(col_right, fg_color="transparent")
        robust_inner.pack(fill="x", padx=12, pady=(0, 8))

        self.lbl_conflict = ctk.CTkLabel(robust_inner, text=i18n("conflict_policy"), font=ctk.CTkFont(size=12))
        self.lbl_conflict.grid(row=0, column=0, sticky="w", pady=4)
        self.opt_conflict = ctk.CTkOptionMenu(
            robust_inner,
            values=[i18n(k) for _, k in CONFLICT_POLICIES],
            command=self._on_conflict_selected,
            width=150,
        )
        self.opt_conflict.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=4)

        self.chk_case = ctk.CTkCheckBox(robust_inner, text=i18n("case_sensitive"), font=ctk.CTkFont(size=12))
        self.chk_case.select()
        self.chk_case.grid(row=1, column=0, columnspan=2, sticky="w", pady=4)

        self.lbl_sort = ctk.CTkLabel(robust_inner, text=i18n("sort_by"), font=ctk.CTkFont(size=12))
        self.lbl_sort.grid(row=2, column=0, sticky="w", pady=4)
        self.opt_sort = ctk.CTkOptionMenu(
            robust_inner,
            values=[i18n(k) for _, k in SORT_MODES],
            command=self._on_sort_selected,
            width=150,
        )
        self.opt_sort.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=4)

        # ----------------------------------------------------
        # Numbered Custom Mode Card
        # ----------------------------------------------------
        card_numbered = ctk.CTkFrame(self.container, corner_radius=10)
        card_numbered.pack(fill="x", pady=6)

        num_inner = ctk.CTkFrame(card_numbered, fg_color="transparent")
        num_inner.pack(fill="x", padx=15, pady=10)

        self.chk_numbering = ctk.CTkCheckBox(
            num_inner,
            text=i18n("enable_numbered_mode"),
            command=self._on_numbering_toggle,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.chk_numbering.pack(anchor="w", pady=(0, 4))

        self.lbl_custom = ctk.CTkLabel(num_inner, text=i18n("custom_folder_names"), font=ctk.CTkFont(size=12))
        self.lbl_custom.pack(anchor="w")

        self.lbl_custom_hint = ctk.CTkLabel(
            num_inner,
            text=i18n("custom_folder_hint"),
            font=ctk.CTkFont(size=11),
            text_color=("#666666", "#A0A0A0"),
        )
        self.lbl_custom_hint.pack(anchor="w", pady=(0, 4))

        self.txt_custom = ctk.CTkTextbox(num_inner, height=76, font=ctk.CTkFont(family=mono_font, size=12))
        self.txt_custom.pack(fill="x", pady=2)
        self.txt_custom.insert("1.0", i18n("custom_folder_example"))

        # ----------------------------------------------------
        # Action Buttons
        # ----------------------------------------------------
        btn_bar = ctk.CTkFrame(self.container, fg_color="transparent")
        btn_bar.pack(fill="x", pady=8)

        self.btn_preview = ctk.CTkButton(
            btn_bar,
            text=i18n("preview"),
            command=self.preview_groups,
            fg_color="#28a745",
            hover_color="#218838",
            text_color="#FFFFFF",
            text_color_disabled=_BTN_DISABLED_TEXT,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.btn_preview.pack(side="left", expand=True, fill="x", padx=(0, 6))

        self.btn_execute = ctk.CTkButton(
            btn_bar,
            text=i18n("execute"),
            command=self.execute_move,
            fg_color=_BTN_DISABLED_FG,
            hover_color="#c82333",
            text_color="#FFFFFF",
            text_color_disabled=_BTN_DISABLED_TEXT,
            state="disabled",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.btn_execute.pack(side="left", expand=True, fill="x", padx=6)

        self.btn_undo = ctk.CTkButton(
            btn_bar,
            text=i18n("undo"),
            command=self.undo_last_move,
            fg_color=_BTN_DISABLED_FG,
            hover_color="#e0a800",
            text_color="#1a1a1a",
            text_color_disabled=_BTN_DISABLED_TEXT,
            state="disabled",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.btn_undo.pack(side="left", expand=True, fill="x", padx=6)

        self.btn_export = ctk.CTkButton(
            btn_bar,
            text=i18n("export_log"),
            command=self.export_log,
            fg_color="#17a2b8",
            hover_color="#138496",
            text_color="#FFFFFF",
            text_color_disabled=_BTN_DISABLED_TEXT,
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.btn_export.pack(side="left", expand=True, fill="x", padx=(6, 0))

        # ----------------------------------------------------
        # Progress Card
        # ----------------------------------------------------
        card_progress = ctk.CTkFrame(self.container, corner_radius=10)
        card_progress.pack(fill="x", pady=6)

        prog_inner = ctk.CTkFrame(card_progress, fg_color="transparent")
        prog_inner.pack(fill="x", padx=15, pady=8)

        prog_header = ctk.CTkFrame(prog_inner, fg_color="transparent")
        prog_header.pack(fill="x", pady=(0, 4))

        self.lbl_progress = ctk.CTkLabel(prog_header, text=i18n("progress_ready"), font=ctk.CTkFont(size=12))
        self.lbl_progress.pack(side="left")

        self.btn_cancel = ctk.CTkButton(
            prog_header,
            text=i18n("cancel"),
            command=self.request_cancel,
            width=84,
            height=24,
            fg_color=_BTN_DISABLED_FG,
            hover_color="#c82333",
            text_color="#FFFFFF",
            text_color_disabled=_BTN_DISABLED_TEXT,
            state="disabled",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.btn_cancel.pack(side="right")

        self.progress_bar = ctk.CTkProgressBar(prog_inner)
        self.progress_bar.set(0.0)
        self.progress_bar.pack(fill="x")

        # ----------------------------------------------------
        # Activity Log Card
        # ----------------------------------------------------
        card_log = ctk.CTkFrame(self.container, corner_radius=10)
        card_log.pack(fill="both", expand=True, pady=6)

        log_inner = ctk.CTkFrame(card_log, fg_color="transparent")
        log_inner.pack(fill="both", expand=True, padx=15, pady=10)

        log_header = ctk.CTkFrame(log_inner, fg_color="transparent")
        log_header.pack(fill="x", pady=(0, 4))

        self.lbl_activity = ctk.CTkLabel(
            log_header,
            text=i18n("activity_log"),
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        self.lbl_activity.pack(side="left")

        self.btn_clear_log = ctk.CTkButton(
            log_header,
            text=i18n("clear_log"),
            command=self.clear_log,
            width=70,
            height=24,
            fg_color=("#E0E0E0", "#3C3C3C"),
            hover_color=("#CCCCCC", "#4E4E4E"),
            text_color=("#1A1A1A", "#E0E0E0"),
            text_color_disabled=_BTN_DISABLED_TEXT,
            font=ctk.CTkFont(size=11),
        )
        self.btn_clear_log.pack(side="right")

        self.txt_log = ctk.CTkTextbox(
            log_inner,
            font=ctk.CTkFont(family=mono_font, size=12),
            state="disabled",
        )
        self.txt_log.pack(fill="both", expand=True)

        # ----------------------------------------------------
        # Status Bar
        # ----------------------------------------------------
        self.lbl_status = ctk.CTkLabel(
            self.container,
            text=i18n("status_ready"),
            font=ctk.CTkFont(size=12),
            text_color=_STATUS_DEFAULT_COLOR,
            anchor="w",
        )
        self.lbl_status.pack(fill="x", pady=(4, 0))

    def _on_numbering_toggle(self) -> None:
        enabled = bool(self.chk_numbering.get())
        try:
            if enabled:
                self.txt_custom.configure(state="normal", text_color=("#1A1A1A", "#E0E0E0"))
            else:
                self.txt_custom.configure(state="disabled", text_color=("#6B7280", "#8A8A8A"))
        except Exception:
            pass

    def _set_custom_text(self, value: str) -> None:
        was_disabled = not bool(self.chk_numbering.get())
        self.txt_custom.configure(state="normal")
        self.txt_custom.delete("1.0", "end")
        self.txt_custom.insert("1.0", value)
        if was_disabled:
            self._on_numbering_toggle()

    def _restore_saved_inputs(self):
        if "default_suffix" in self.settings:
            self.entry_suffix.delete(0, "end")
            self.entry_suffix.insert(0, str(self.settings["default_suffix"]))

        if self.settings.get("delimiter"):
            self.entry_delimiter.delete(0, "end")
            self.entry_delimiter.insert(0, str(self.settings["delimiter"]))

        if self.settings.get("file_filter"):
            self.entry_filter.delete(0, "end")
            self.entry_filter.insert(0, str(self.settings["file_filter"]))

        if "case_sensitive" in self.settings:
            if self.settings["case_sensitive"]:
                self.chk_case.select()
            else:
                self.chk_case.deselect()

        saved_custom = self.settings.get("custom_names")
        if isinstance(saved_custom, list) and saved_custom:
            self._set_custom_text("\n".join(str(line) for line in saved_custom))

        if self.settings.get("use_numbering"):
            self.chk_numbering.select()
        else:
            self.chk_numbering.deselect()

        if self._initial_folder and os.path.isdir(self._initial_folder):
            self.load_folder(self._initial_folder, silent=True)
        else:
            last_folder = self.settings.get("last_folder", "")
            if last_folder and os.path.isdir(last_folder):
                self.load_folder(last_folder, silent=True)

    def _collect_preferences(self) -> None:
        self.settings["default_suffix"] = self.entry_suffix.get().rstrip()
        self.settings["delimiter"] = self.entry_delimiter.get() or "-"
        self.settings["file_filter"] = self.entry_filter.get().strip()
        self.settings["conflict_policy"] = self._conflict_policy_code
        self.settings["sort_mode"] = self._sort_mode_code
        self.settings["case_sensitive"] = bool(self.chk_case.get())
        self.settings["use_numbering"] = bool(self.chk_numbering.get())

        raw_custom = self.txt_custom.get("1.0", "end").strip()
        if raw_custom:
            custom_lines = [line.rstrip("\r\n") for line in raw_custom.splitlines() if line.strip()]
            self.settings["custom_names"] = custom_lines

        try:
            geom = self.master.geometry()
            match = _GEOMETRY_RE.match(geom)
            if match:
                self.settings["window_geometry"] = f"{match.group(1)}x{match.group(2)}"
        except Exception:
            pass

        if self.source_path:
            self.settings["last_folder"] = str(self.source_path)

    def _save_preferences(self) -> None:
        self._collect_preferences()
        save_settings(self.settings)

    def _on_close(self) -> None:
        if self._is_busy:
            if not messagebox.askyesno(
                self.i18n("confirm_close_busy_title"),
                self.i18n("confirm_close_busy"),
            ):
                return
            self._closing = True
            self.request_cancel()
            self._finish_close_when_idle()
            return
        self._destroy_cleanly()

    def _finish_close_when_idle(self) -> None:
        if not self._is_busy and (self._worker_thread is None or not self._worker_thread.is_alive()):
            self._destroy_cleanly()
            return
        try:
            self.master.after(50, self._finish_close_when_idle)
        except Exception:
            self._destroy_cleanly()

    def _destroy_cleanly(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.master.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        try:
            self._save_preferences()
        except Exception:
            pass
        try:
            self.master.destroy()
        except Exception:
            pass

    def apply_appearance_mode(self, theme_code: str) -> None:
        ctk.set_appearance_mode(theme_code)
        resolved = theme_code if theme_code in ("light", "dark") else "dark"
        self.theme_mgr.set_theme(resolved)
        self.master.after(20, self._apply_log_theme)

    def _apply_log_theme(self) -> None:
        try:
            mode = ctk.get_appearance_mode().lower()
            theme = LIGHT_THEME if mode == "light" else DARK_THEME
            self.theme_mgr.set_theme(theme.name)
            inner_textbox = getattr(self.txt_log, "_textbox", None)
            if inner_textbox is not None:
                inner_textbox.tag_config("INFO", foreground=theme.get("log_info"))
                inner_textbox.tag_config("SUCCESS", foreground=theme.get("log_success"))
                inner_textbox.tag_config("WARN", foreground=theme.get("log_warning"))
                inner_textbox.tag_config("ERROR", foreground=theme.get("log_error"))
        except Exception:
            pass

    def _set_status(self, key: str, color: Any = None, **kwargs) -> None:
        self._status_key = key
        self._status_kwargs = kwargs
        self._status_color = color if color is not None else _STATUS_DEFAULT_COLOR
        self.lbl_status.configure(
            text=self.i18n(key, **kwargs),
            text_color=self._status_color,
        )

    def update_ui_language(self):
        """Instantly update all UI labels, placeholders, and options when language changes."""
        i18n = self.i18n

        self.master.title(i18n("app_title"))
        self.lbl_app_title.configure(text=i18n("app_title"))
        self.btn_settings.configure(text="⚙ " + i18n("settings"))

        self.lbl_source.configure(text=i18n("source_folder"))
        self.entry_source.configure(placeholder_text=i18n("drag_drop_hint"))
        self.btn_browse.configure(text=i18n("browse"))
        self.btn_open_folder.configure(text=i18n("open_folder"))

        self.lbl_suffix.configure(text=i18n("default_suffix"))
        self.lbl_delimiter.configure(text=i18n("delimiter"))
        self.entry_delimiter.configure(placeholder_text=i18n("delimiter_hint"))
        self.lbl_filter.configure(text=i18n("file_filter"))
        self.entry_filter.configure(placeholder_text=i18n("file_filter_hint"))

        self.lbl_robustness.configure(text=i18n("robustness_settings"))
        self.lbl_conflict.configure(text=i18n("conflict_policy"))
        self.chk_case.configure(text=i18n("case_sensitive"))
        self.lbl_sort.configure(text=i18n("sort_by"))

        # Update options menus
        conflict_vals = [i18n(k) for _, k in CONFLICT_POLICIES]
        self.opt_conflict.configure(values=conflict_vals)
        self.opt_conflict.set(i18n(self._key_for_policy(self._conflict_policy_code)))

        sort_vals = [i18n(k) for _, k in SORT_MODES]
        self.opt_sort.configure(values=sort_vals)
        self.opt_sort.set(i18n(self._key_for_sort(self._sort_mode_code)))

        self.chk_numbering.configure(text=i18n("enable_numbered_mode"))
        self.lbl_custom.configure(text=i18n("custom_folder_names"))
        self.lbl_custom_hint.configure(text=i18n("custom_folder_hint"))

        current_custom = self.txt_custom.get("1.0", "end").strip()
        new_example = i18n("custom_folder_example")
        if current_custom == self._last_example_text.strip():
            self._set_custom_text(new_example)
        self._last_example_text = new_example

        self.btn_preview.configure(text=i18n("preview"))
        self.btn_execute.configure(text=i18n("execute"))
        self.btn_undo.configure(text=i18n("undo"))
        self.btn_export.configure(text=i18n("export_log"))
        self.btn_clear_log.configure(text=i18n("clear_log"))
        self.btn_cancel.configure(
            text=i18n("cancelling") if (self._is_busy and self._cancel_event.is_set()) else i18n("cancel")
        )

        if not self._is_busy:
            self.lbl_progress.configure(text=i18n("progress_ready"))
        self.lbl_activity.configure(text=i18n("activity_log"))
        self._set_status(self._status_key, self._status_color, **self._status_kwargs)

    def open_settings(self):
        if self._settings_dlg and hasattr(self._settings_dlg, "dialog") and self._settings_dlg.dialog.winfo_exists():
            self._settings_dlg.dialog.focus()
            return
        self._settings_dlg = SettingsDialog(self.master, self.i18n, self.theme_mgr, self)

    def open_source_folder(self) -> None:
        if not self.source_path or not self.source_path.is_dir():
            return
        try:
            target = str(self.source_path)
            if sys.platform == "win32":
                os.startfile(target)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
        except Exception as e:
            messagebox.showerror(self.i18n("error_title"), self.i18n("open_folder_error", error=e))

    def request_cancel(self) -> None:
        if not self._is_busy:
            return
        self._cancel_event.set()
        try:
            self.btn_cancel.configure(
                state="disabled",
                fg_color=_BTN_DISABLED_FG,
                text=self.i18n("cancelling"),
            )
        except Exception:
            pass

    def clear_log(self):
        self._log_lines.clear()
        self._displayed_log_lines = 0
        try:
            self.txt_log.configure(state="normal")
            self.txt_log.delete("1.0", "end")
            self.txt_log.configure(state="disabled")
        except Exception:
            pass

    def _append_log_entries(self, entries: List[Tuple[str, str]]) -> None:
        if not entries:
            return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted = [(level, f"[{timestamp}] [{level}] {message}\n") for level, message in entries]
        self._log_lines.extend(line for _, line in formatted)

        try:
            self.txt_log.configure(state="normal")
            inner_textbox = getattr(self.txt_log, "_textbox", None)

            new_count = sum(line.count("\n") for _, line in formatted)
            if self._displayed_log_lines + new_count > _MAX_DISPLAY_LOG_LINES:
                excess = (self._displayed_log_lines + new_count) - _MAX_DISPLAY_LOG_LINES
                trim_lines = min(self._displayed_log_lines, excess)
                if trim_lines > 0:
                    self.txt_log.delete("1.0", f"{trim_lines + 1}.0")
                    self._displayed_log_lines -= trim_lines

            if inner_textbox is not None:
                for level, line in formatted:
                    if level in ("INFO", "SUCCESS", "WARN", "ERROR"):
                        inner_textbox.insert("end", line, (level,))
                    else:
                        inner_textbox.insert("end", line)
            else:
                self.txt_log.insert("end", "".join(line for _, line in formatted))

            self._displayed_log_lines += new_count
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        except Exception:
            for _, line in formatted:
                print(line, end="")

    def log(self, message: str, level: str = "INFO"):
        self._append_log_entries([(level, message)])

    def log_safe(self, message: str, level: str = "INFO"):
        self._ui_queue.put(("log", level, message))

    def update_progress_safe(self, current: int, total: int, filename: str = ""):
        self._ui_queue.put(("progress", current, total, filename))

    def _poll_ui_queue(self) -> None:
        log_batch: List[Tuple[str, str]] = []
        latest_progress: Optional[Tuple[int, int, str]] = None
        events: List[tuple] = []

        while True:
            try:
                item = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "log":
                log_batch.append((item[1], item[2]))
            elif kind == "progress":
                latest_progress = (item[1], item[2], item[3])
            else:
                events.append(item)

        if log_batch:
            self._append_log_entries(log_batch)
        if latest_progress is not None:
            self.update_progress(*latest_progress)

        for event in events:
            kind = event[0]
            if kind == "preview_done":
                self._on_preview_complete(*event[1:])
            elif kind == "execute_done":
                self._on_execute_complete(*event[1:])
            elif kind == "undo_done":
                self._on_undo_complete(*event[1:])
            elif kind == "worker_error":
                self._on_worker_error()

        try:
            self._poll_after_id = self.master.after(_QUEUE_POLL_INTERVAL_MS, self._poll_ui_queue)
        except Exception:
            self._poll_after_id = None

    def update_progress(self, current: int, total: int, filename: str = ""):
        if total > 0:
            ratio = min(1.0, max(0.0, current / total))
            self.progress_bar.set(ratio)
            percent = int(ratio * 100)
            if filename:
                display_name = filename if len(filename) < 40 else filename[:37] + "..."
                text = self.i18n("progress_file", current=current, total=total, percent=percent, filename=display_name)
            else:
                text = self.i18n("progress", current=current, total=total, percent=percent)
            self.lbl_progress.configure(text=text)

    def reset_progress(self):
        try:
            self.progress_bar.set(0.0)
            self.lbl_progress.configure(text=self.i18n("progress_ready"))
        except Exception:
            pass

    @staticmethod
    def _set_button_style(
        button: ctk.CTkButton,
        enabled: bool,
        active_fg: Any,
        active_text: Any = "#FFFFFF",
    ) -> None:
        if enabled:
            button.configure(state="normal", fg_color=active_fg, text_color=active_text)
        else:
            button.configure(state="disabled", fg_color=_BTN_DISABLED_FG, text_color_disabled=_BTN_DISABLED_TEXT)

    def _refresh_button_states(self):
        try:
            has_source = bool(self.source_path and self.source_path.is_dir())
            if self._is_busy:
                self._set_button_style(self.btn_browse, False, ("#3B82F6", "#1F6AA5"))
                self._set_button_style(self.btn_open_folder, False, ("#E5E7EB", "#3F3F46"), ("#1F2937", "#F3F4F6"))
                self._set_button_style(self.btn_preview, False, "#28a745")
                self._set_button_style(self.btn_export, False, "#17a2b8")
                self._set_button_style(self.btn_execute, False, "#dc3545")
                self._set_button_style(self.btn_undo, False, "#ffc107", "#1a1a1a")
                self._set_button_style(self.btn_clear_log, False, ("#E0E0E0", "#3C3C3C"), ("#1A1A1A", "#E0E0E0"))
                cancel_enabled = not self._cancel_event.is_set()
                self._set_button_style(self.btn_cancel, cancel_enabled, "#dc3545")
                self.btn_cancel.configure(
                    text=self.i18n("cancelling") if self._cancel_event.is_set() else self.i18n("cancel")
                )
            else:
                self._set_button_style(self.btn_browse, True, ("#3B82F6", "#1F6AA5"))
                self._set_button_style(
                    self.btn_open_folder,
                    has_source,
                    ("#E5E7EB", "#3F3F46"),
                    ("#1F2937", "#F3F4F6"),
                )
                self._set_button_style(self.btn_preview, True, "#28a745")
                self._set_button_style(self.btn_export, True, "#17a2b8")
                self._set_button_style(self.btn_clear_log, True, ("#E0E0E0", "#3C3C3C"), ("#1A1A1A", "#E0E0E0"))
                self._set_button_style(self.btn_execute, self._can_execute, "#dc3545")
                can_undo = bool(self.grouper and self.grouper.has_undo_history())
                self._set_button_style(self.btn_undo, can_undo, "#ffc107", "#1a1a1a")
                self._set_button_style(self.btn_cancel, False, "#dc3545")
                self.btn_cancel.configure(text=self.i18n("cancel"))
        except Exception:
            pass

    def export_log(self):
        if not self.source_path:
            messagebox.showwarning(self.i18n("no_folder_title"), self.i18n("no_folder_export"))
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"audit_log_{ts}.txt"
        selected = filedialog.asksaveasfilename(
            title=self.i18n("export_dialog_title"),
            initialdir=str(self.source_path),
            initialfile=default_name,
            defaultextension=".txt",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not selected:
            return
        try:
            content = "".join(self._log_lines)
            with open(selected, "w", encoding="utf-8") as f:
                f.write(content)
            messagebox.showinfo(
                self.i18n("export_success_title"),
                self.i18n("export_success_msg", path=selected),
            )
        except Exception as e:
            messagebox.showerror(self.i18n("export_failed_title"), str(e))

    def on_drop(self, event):
        try:
            candidate = parse_drop_path(event.data, splitlist_func=self.master.tk.splitlist)
            if candidate and os.path.isdir(candidate):
                self.load_folder(candidate)
            else:
                messagebox.showwarning(self.i18n("invalid_drop_title"), self.i18n("invalid_drop_msg"))
        except Exception as e:
            messagebox.showerror(self.i18n("drop_error_title"), self.i18n("drop_error_msg", error=e))

    def browse_folder(self):
        folder = filedialog.askdirectory(title=self.i18n("select_source_folder"))
        if folder:
            self.load_folder(folder)

    def _load_from_entry(self) -> bool:
        entered = self.entry_source.get().strip()
        if not entered:
            return False
        return self.load_folder(entered)

    def load_folder(self, folder_path: str, silent: bool = False) -> bool:
        try:
            path = Path(folder_path).resolve()
            if not path.exists() or not path.is_dir():
                if not silent:
                    messagebox.showerror(self.i18n("error_title"), self.i18n("error_folder_not_exist"))
                return False
            self.source_path = path
            self.entry_source.delete(0, "end")
            self.entry_source.insert(0, str(self.source_path))
            self.grouper = FileGrouper(self.source_path)

            self.clear_log()
            self.reset_progress()
            self._can_execute = False
            self._refresh_button_states()

            self.log(self.i18n("info_folder_loaded", name=self.source_path.name), "INFO")
            self._set_status("status_loaded", color=_STATUS_SUCCESS_COLOR, name=self.source_path.name)
            self._save_preferences()
            return True
        except Exception as e:
            if not silent:
                messagebox.showerror(self.i18n("error_load_failed"), str(e))
            return False

    def get_custom_names(self) -> Optional[List[str]]:
        text = self.txt_custom.get("1.0", "end")
        names: List[str] = []
        for raw_line in text.splitlines():
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue
            check_value = line.split("=", 1)[1].strip() if "=" in line else line.strip()
            if check_value and INVALID_FOLDER_CHARS_RE.search(check_value):
                messagebox.showwarning(
                    self.i18n("warn_invalid_name"),
                    self.i18n("warn_invalid_chars", name=check_value),
                )
                return None
            names.append(line)
        return names

    def _get_validated_inputs(self) -> Optional[Dict[str, Any]]:
        entered = self.entry_source.get().strip()
        if entered and (self.source_path is None or Path(entered).resolve() != self.source_path):
            if not self.load_folder(entered):
                return None

        if not self.source_path or not self.grouper:
            messagebox.showerror(self.i18n("error_title"), self.i18n("error_select_folder"))
            return None

        suffix = self.entry_suffix.get().rstrip()
        use_numbering = bool(self.chk_numbering.get())

        if not suffix.strip() and not use_numbering:
            messagebox.showerror(self.i18n("error_title"), self.i18n("error_suffix_required"))
            return None

        if suffix and INVALID_FOLDER_CHARS_RE.search(suffix):
            messagebox.showwarning(self.i18n("warn_invalid_name"), self.i18n("warn_invalid_suffix"))
            return None

        custom_names: List[str] = []
        if use_numbering:
            validated_names = self.get_custom_names()
            if validated_names is None:
                return None
            custom_names = validated_names

        delimiter = self.entry_delimiter.get()
        if not delimiter:
            delimiter = "-"
            self.entry_delimiter.delete(0, "end")
            self.entry_delimiter.insert(0, delimiter)

        return {
            "filter_text": self.entry_filter.get().strip(),
            "suffix": suffix,
            "delimiter": delimiter,
            "use_numbering": use_numbering,
            "custom_names": custom_names,
            "case_sensitive": bool(self.chk_case.get()),
            "conflict_policy": self._conflict_policy_code,
            "sort_mode": self._sort_mode_code,
        }

    @staticmethod
    def _key_for_policy(code: str) -> str:
        for c, key in CONFLICT_POLICIES:
            if c == code:
                return key
        return "conflict_skip"

    @staticmethod
    def _key_for_sort(code: str) -> str:
        for c, key in SORT_MODES:
            if c == code:
                return key
        return "sort_name"

    def _on_conflict_selected(self, display: str) -> None:
        for code, key in CONFLICT_POLICIES:
            if self.i18n(key) == display:
                self._conflict_policy_code = code
                self._save_preferences()
                return
        self._conflict_policy_code = "Skip"

    def _on_sort_selected(self, display: str) -> None:
        for code, key in SORT_MODES:
            if self.i18n(key) == display:
                self._sort_mode_code = code
                self._save_preferences()
                return
        self._sort_mode_code = "name"

    def preview_groups(self):
        params = self._get_validated_inputs()
        if params is None or not self.grouper:
            return

        self._save_preferences()
        self.clear_log()
        self.log(self.i18n("info_preview_start"), "INFO")
        self.reset_progress()

        self._is_busy = True
        self._cancel_event.clear()
        self._refresh_button_states()

        self._worker_thread = threading.Thread(
            target=self._preview_thread,
            args=(self.grouper, params),
            daemon=True,
        )
        self._worker_thread.start()

    def _preview_thread(self, grouper: FileGrouper, params: Dict[str, Any]):
        try:
            groups = grouper.preview_groups(
                params["filter_text"],
                params["suffix"],
                params["use_numbering"],
                params["custom_names"],
                params["case_sensitive"],
                params["sort_mode"],
                delimiter=params["delimiter"],
            )
            conflicts = grouper.count_conflicts(groups)
            total_size = FileGrouper.calculate_total_size(groups)
            self._ui_queue.put(("preview_done", groups, conflicts, total_size, params["conflict_policy"]))
        except Exception as e:
            self.log_safe(self.i18n("error_critical", error=e), "ERROR")
            self._ui_queue.put(("worker_error",))

    def _on_preview_complete(
        self,
        groups: Dict[str, List[Path]],
        conflicts: int,
        total_size: int,
        conflict_policy: str,
    ):
        total_files = sum(len(files) for files in groups.values())
        entries: List[Tuple[str, str]] = [
            (
                "SUCCESS",
                self.i18n(
                    "success_found_with_size",
                    groups=len(groups),
                    files=total_files,
                    size=format_file_size(total_size),
                ),
            )
        ]

        if conflicts > 0:
            policy_label = self.i18n(self._key_for_policy(conflict_policy))
            entries.append(("WARN", self.i18n("warn_preview_conflicts", count=conflicts, policy=policy_label)))

        for folder_name, files in groups.items():
            entries.append(("INFO", "\n→ " + self.i18n("target_folder", name=folder_name, count=len(files))))
            for f in files[:6]:
                entries.append(("INFO", self.i18n("file_entry", name=f.name)))
            if len(files) > 6:
                entries.append(("WARN", self.i18n("more_files", count=len(files) - 6)))

        entries.append(("INFO", self.i18n("info_preview_complete")))
        self._append_log_entries(entries)

        self._can_execute = total_files > 0
        self._is_busy = False
        self._refresh_button_states()
        self.reset_progress()

    def execute_move(self):
        params = self._get_validated_inputs()
        if params is None or not self.grouper:
            return

        groups = self.grouper.preview_groups(
            params["filter_text"],
            params["suffix"],
            params["use_numbering"],
            params["custom_names"],
            params["case_sensitive"],
            params["sort_mode"],
            delimiter=params["delimiter"],
        )
        total_files = sum(len(files) for files in groups.values())
        if total_files == 0:
            messagebox.showinfo(self.i18n("result_nothing"), self.i18n("result_nothing_desc"))
            return

        msg = self.i18n("confirm_move", files=total_files, groups=len(groups))
        if not messagebox.askyesno(self.i18n("confirm_move_title"), msg):
            return

        self._save_preferences()
        self._is_busy = True
        self._cancel_event.clear()
        self._refresh_button_states()
        self.log(self.i18n("info_move_start"), "INFO")
        self.reset_progress()

        self._worker_thread = threading.Thread(
            target=self._execute_move_thread,
            args=(self.grouper, params, groups),
            daemon=True,
        )
        self._worker_thread.start()

    def _execute_move_thread(
        self,
        grouper: FileGrouper,
        params: Dict[str, Any],
        groups: Dict[str, List[Path]],
    ):
        try:
            moved, skipped, renamed, errors = grouper.execute_move(
                params["filter_text"],
                params["suffix"],
                params["use_numbering"],
                params["custom_names"],
                params["case_sensitive"],
                params["conflict_policy"],
                sort_mode=params["sort_mode"],
                progress_callback=self.update_progress_safe,
                log_callback=self.log_safe,
                delimiter=params["delimiter"],
                translate_func=self.i18n,
                cancel_event=self._cancel_event,
                groups=groups,
            )
            cancelled = self._cancel_event.is_set()
            self._ui_queue.put(("execute_done", moved, skipped, renamed, errors, cancelled))
        except Exception as e:
            self.log_safe(self.i18n("error_critical", error=e), "ERROR")
            self._ui_queue.put(("worker_error",))

    def _on_worker_error(self):
        self._is_busy = False
        self._refresh_button_states()
        self.reset_progress()

    def _on_execute_complete(self, moved: int, skipped: int, renamed: int, errors: int, cancelled: bool):
        self.log(
            self.i18n("success_summary", moved=moved, renamed=renamed, skipped=skipped, errors=errors),
            "SUCCESS" if (errors == 0 and not cancelled) else "WARN",
        )
        self.log(self.i18n("info_move_complete"), "INFO")

        if cancelled:
            self._set_status("status_cancelled", color=_STATUS_WARN_COLOR, moved=moved, renamed=renamed)
        elif errors > 0:
            self._set_status("status_move_complete", color=_STATUS_ERROR_COLOR, moved=moved, renamed=renamed)
        else:
            self._set_status("status_move_complete", color=_STATUS_SUCCESS_COLOR, moved=moved, renamed=renamed)

        self._is_busy = False
        self._can_execute = False
        self._refresh_button_states()
        self.reset_progress()

        if self._closing:
            return

        parts: List[str] = []
        if cancelled:
            parts.append(self.i18n("result_cancelled"))
        parts.append(self.i18n("result_success", count=moved))
        if skipped > 0:
            parts.append(self.i18n("result_skipped", count=skipped))
        if errors > 0:
            parts.append(self.i18n("result_errors", count=errors))
        messagebox.showinfo(self.i18n("result_complete"), "\n".join(parts))

    def undo_last_move(self):
        if not self.grouper:
            return
        batches, last_files = self.grouper.get_undo_summary()
        if batches == 0:
            self._refresh_button_states()
            return
        msg = self.i18n("confirm_undo_detail", files=last_files, batches=batches)
        if not messagebox.askyesno(self.i18n("confirm_undo_title"), msg):
            return

        self._is_busy = True
        self._cancel_event.clear()
        self._refresh_button_states()
        self.log(self.i18n("info_undo_start"), "INFO")
        self.reset_progress()

        self._worker_thread = threading.Thread(
            target=self._undo_thread,
            args=(self.grouper,),
            daemon=True,
        )
        self._worker_thread.start()

    def _undo_thread(self, grouper: FileGrouper):
        try:
            undone, remaining_logs = grouper.undo_last_move(
                progress_callback=self.update_progress_safe,
                log_callback=self.log_safe,
                translate_func=self.i18n,
                cancel_event=self._cancel_event,
            )
            cancelled = self._cancel_event.is_set()
            self._ui_queue.put(("undo_done", undone, remaining_logs, cancelled))
        except Exception as e:
            self.log_safe(self.i18n("error_critical_undo", error=e), "ERROR")
            self._ui_queue.put(("worker_error",))

    def _on_undo_complete(self, undone: int, remaining_logs: int, cancelled: bool):
        self.log(
            self.i18n("success_undo_summary", count=undone, remaining=remaining_logs),
            "SUCCESS" if (undone > 0 and not cancelled) else "WARN",
        )
        self.log(self.i18n("info_undo_complete"), "INFO")

        if cancelled:
            self._set_status("status_undo_cancelled", color=_STATUS_WARN_COLOR, count=undone)
        elif undone == 0:
            self._set_status("status_undo_complete", color=_STATUS_WARN_COLOR, count=undone)
        else:
            self._set_status("status_undo_complete", color=_STATUS_SUCCESS_COLOR, count=undone)

        self._is_busy = False
        self._refresh_button_states()
        self.reset_progress()

        if self._closing:
            return

        if cancelled:
            messagebox.showinfo(
                self.i18n("result_complete"),
                f"{self.i18n('result_cancelled')}\n{self.i18n('result_undo_desc', count=undone)}",
            )
        elif undone == 0:
            messagebox.showwarning(self.i18n("result_complete"), self.i18n("result_undo_none"))
        else:
            messagebox.showinfo(self.i18n("result_undo_success"), self.i18n("result_undo_desc", count=undone))


def main(initial_folder: Optional[str] = None) -> None:
    """Entry point for the GUI application."""
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    if not HAS_DND:
        print(get_i18n()("dnd_not_available"))

    app_root = CTkWithDnD()

    icon_path = _resolve_icon_path()
    if icon_path:
        try:
            app_root.iconbitmap(icon_path)
        except Exception:
            pass

    FileGrouperApp(app_root, initial_folder=initial_folder)
    app_root.mainloop()


if __name__ == "__main__":
    main()
