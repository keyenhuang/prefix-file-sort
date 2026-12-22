"""Core business logic for prefix-file-sort.

This module is intentionally free of any GUI (tkinter) dependencies so that the
file-grouping logic can be unit-tested and executed in headless environments
such as CI runners without a display server.

The :class:`FileGrouper` class encapsulates prefix detection, grouping,
conflict-aware moving, and undo functionality.
"""
import errno
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple, Union


INVALID_FOLDER_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_INVALID_FOLDER_CHARS_RE = INVALID_FOLDER_CHARS_RE
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

SORT_MODE_CODES: Tuple[str, ...] = (
    "name",
    "natural",
    "mtime_newest",
    "mtime_oldest",
    "size_largest",
    "size_smallest",
)
CONFLICT_POLICY_CODES: Tuple[str, ...] = ("Skip", "Overwrite", "Auto-Rename")

_DEFAULT_MESSAGES: Dict[str, str] = {
    "warn_source_missing": "Source file missing (skipped): {name}",
    "warn_skipped": "Skipped (Conflict): {name}",
    "warn_overwrite": "Overwriting: {name}",
    "warn_file_missing": "File missing for undo: {name}",
    "warn_undo_conflict": "Skipped undo (destination already exists): {name}",
    "warn_undo_outside_source": "Skipped undo (path outside source folder): {name}",
    "warn_undo_malformed": "Skipped malformed undo log entry.",
    "warn_operation_cancelled": "Operation cancelled by user.",
    "warn_cleanup_failed": "Cleanup failed for {name}: {error}",
    "warn_cleaned_folder": "Cleaned up empty folder: {name}",
    "error_create_folder": "Failed to create folder {name}: {error}",
    "error_overwrite": "Failed to overwrite {name}: {error}",
    "error_move": "Move error for {name}: {error}",
    "error_dst_is_dir": "Destination is an existing folder (skipped): {name}",
    "error_rollback": "CRITICAL: Log save failed and rollback failed for {name}: {error1} / {error2}",
    "error_undo": "Undo error for {name}: {error}",
    "error_log_save": "Failed to update log after undo: {error}",
    "error_log_save_move": "Move rolled back due to log save failure for {name}: {error}",
    "info_auto_renamed": "Auto-Renamed to: {name}",
}


def format_file_size(num_bytes: int) -> str:
    """Format a byte count into a human-readable size string."""
    size = max(0, int(num_bytes))
    if size < 1024:
        return f"{size} B"
    val = size / 1024.0
    if val < 1024:
        return f"{val:.1f} KB"
    for unit in ("MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024 or unit == "TB":
            return f"{val:.2f} {unit}"
    return f"{val:.2f} TB"


def _default_translate(key: str, **kwargs) -> str:
    template = _DEFAULT_MESSAGES.get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, ValueError):
            return template
    return template


class FileGrouper:
    """Core business logic for file grouping."""

    LOG_FILENAME = "move_log.json"

    def __init__(self, source_path: Union[str, Path]):
        self.source_path = Path(source_path)
        self.log_path = self.source_path / self.LOG_FILENAME

    @staticmethod
    def get_allowed_extensions(filter_text: str) -> Optional[List[str]]:
        if not filter_text:
            return None
        tokens = re.split(r"[,;，、]+", filter_text)
        cleaned: List[str] = []
        seen: Set[str] = set()
        for raw in tokens:
            token = raw.strip().lstrip("*").strip().lower()
            if not token or token == ".":
                continue
            if not token.startswith("."):
                token = "." + token
            if token not in seen:
                seen.add(token)
                cleaned.append(token)
        return cleaned if cleaned else None

    @staticmethod
    def sanitize_folder_name(name: str) -> str:
        """Sanitize a folder name so it cannot escape source_path or fail OS rules."""
        cleaned = INVALID_FOLDER_CHARS_RE.sub("_", name).strip().rstrip(".")
        if cleaned in ("", ".", ".."):
            return "_group"
        stem = cleaned.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            cleaned = f"_{cleaned}"
        return cleaned

    def _scan_filtered_entries(self, filter_text: str, delimiter: str = "-") -> List[Tuple[Path, os.DirEntry]]:
        allowed_list = self.get_allowed_extensions(filter_text)
        allowed: Optional[Set[str]] = set(allowed_list) if allowed_list is not None else None
        sep = delimiter if delimiter else "-"
        log_dot_prefix = f".{self.LOG_FILENAME}"
        entries: List[Tuple[Path, os.DirEntry]] = []
        try:
            with os.scandir(self.source_path) as it:
                for entry in it:
                    name = entry.name
                    if name == self.LOG_FILENAME or name.startswith(log_dot_prefix) or sep not in name:
                        continue
                    try:
                        if not entry.is_file():
                            continue
                    except OSError:
                        continue
                    path = Path(entry.path)
                    if allowed is None or path.suffix.lower() in allowed:
                        entries.append((path, entry))
        except OSError:
            return []
        entries.sort(key=lambda item: item[0].name.lower())
        return entries

    def get_filtered_files(self, filter_text: str, delimiter: str = "-") -> List[Path]:
        return [path for path, _ in self._scan_filtered_entries(filter_text, delimiter=delimiter)]

    @staticmethod
    def _natural_key(value: str) -> List:
        """Sort key that orders embedded numbers numerically (natural sort)."""
        return [
            int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", value)
        ]

    @staticmethod
    def _safe_stat(path: Path) -> Optional[os.stat_result]:
        try:
            return path.stat()
        except OSError:
            return None

    @staticmethod
    def _safe_entry_stat(entry_or_path: Union[os.DirEntry, Path]) -> Optional[os.stat_result]:
        try:
            return entry_or_path.stat()
        except OSError:
            return None

    def _sort_group_keys(self, temp_groups: Dict[str, Dict], sort_mode: str) -> List[str]:
        """Return group keys ordered according to ``sort_mode``.

        Modes:
          - ``name``           : case-insensitive alphabetical (default)
          - ``natural``        : natural sort (``2`` before ``10``)
          - ``mtime_newest``   : group with the newest file first
          - ``mtime_oldest``   : group with the oldest file first
          - ``size_largest``   : group with the largest total size first
          - ``size_smallest``  : group with the smallest total size first
        """
        keys = list(temp_groups.keys())
        if sort_mode == "natural":
            return sorted(keys, key=lambda k: (self._natural_key(k), k))
        if sort_mode == "mtime_newest":
            ordered_keys = sorted(keys, key=lambda k: (k.lower(), k))
            mtimes_by_key: Dict[str, float] = {}
            for k in ordered_keys:
                items = temp_groups[k].get("entries") or temp_groups[k]["files"]
                mtimes = [
                    st.st_mtime
                    for item in items
                    for st in (self._safe_entry_stat(item),)
                    if st is not None
                ]
                mtimes_by_key[k] = max(mtimes) if mtimes else 0.0
            return sorted(ordered_keys, key=lambda k: mtimes_by_key[k], reverse=True)
        if sort_mode == "mtime_oldest":
            def oldest_mtime_key(k: str) -> Tuple[float, str, str]:
                items = temp_groups[k].get("entries") or temp_groups[k]["files"]
                mtimes = [
                    st.st_mtime
                    for item in items
                    for st in (self._safe_entry_stat(item),)
                    if st is not None
                ]
                return (min(mtimes) if mtimes else float("inf"), k.lower(), k)

            return sorted(keys, key=oldest_mtime_key)
        if sort_mode == "size_largest":
            ordered_keys = sorted(keys, key=lambda k: (k.lower(), k))
            sizes_by_key: Dict[str, int] = {}
            for k in ordered_keys:
                items = temp_groups[k].get("entries") or temp_groups[k]["files"]
                sizes_by_key[k] = sum(
                    st.st_size
                    for item in items
                    for st in (self._safe_entry_stat(item),)
                    if st is not None
                )
            return sorted(ordered_keys, key=lambda k: sizes_by_key[k], reverse=True)
        if sort_mode == "size_smallest":
            def smallest_size_key(k: str) -> Tuple[int, str, str]:
                items = temp_groups[k].get("entries") or temp_groups[k]["files"]
                total_size = sum(
                    st.st_size
                    for item in items
                    for st in (self._safe_entry_stat(item),)
                    if st is not None
                )
                return (total_size, k.lower(), k)

            return sorted(keys, key=smallest_size_key)
        return sorted(keys, key=lambda k: (k.lower(), k))

    @staticmethod
    def _format_custom_folder_name(target_idx: int, cname: str) -> str:
        """Format a numbered custom folder name while preserving pre-spaced entries."""
        if cname.startswith(" "):
            return f"{target_idx:02d}{cname}"
        if cname.startswith("-"):
            return f"{target_idx:02d} {cname}"
        return f"{target_idx:02d} - {cname}"

    @staticmethod
    def _parse_custom_names(
        custom_names: List[str],
        case_sensitive: bool,
    ) -> Tuple[Dict[str, str], Dict[int, str], List[str]]:
        """Split custom names into explicit ``prefix=Name`` maps and positional names."""
        explicit_by_str: Dict[str, str] = {}
        explicit_by_int: Dict[int, str] = {}
        positional_names: List[str] = []

        for raw in custom_names:
            if not raw or not raw.strip():
                continue
            if "=" in raw:
                left, right = raw.split("=", 1)
                k_str = left.strip()
                val = right.strip()
                if not k_str or not val:
                    continue
                lookup_key = k_str if case_sensitive else k_str.lower()
                explicit_by_str[lookup_key] = val
                try:
                    parsed = int(k_str)
                    if 0 <= parsed <= 9999:
                        explicit_by_int[parsed] = val
                except (ValueError, OverflowError):
                    pass
            else:
                positional_names.append(raw)

        return explicit_by_str, explicit_by_int, positional_names

    def preview_groups(
        self,
        filter_text: str,
        suffix: str,
        use_numbering: bool,
        custom_names: List[str],
        case_sensitive: bool,
        sort_mode: str = "name",
        delimiter: str = "-",
    ) -> Dict[str, List[Path]]:
        sep = delimiter if delimiter else "-"
        scanned = self._scan_filtered_entries(filter_text, delimiter=sep)
        temp_groups: Dict[str, Dict] = {}

        for item, entry in scanned:
            prefix = item.name.split(sep, 1)[0].strip()
            if not prefix:
                continue
            group_key = prefix if case_sensitive else prefix.lower()
            if group_key not in temp_groups:
                temp_groups[group_key] = {"display_prefix": prefix, "files": [], "entries": []}
            temp_groups[group_key]["files"].append(item)
            temp_groups[group_key]["entries"].append(entry)

        sorted_keys = self._sort_group_keys(temp_groups, sort_mode)
        final_groups: Dict[str, List[Path]] = {}
        explicit_by_str, explicit_by_int, positional_names = (
            self._parse_custom_names(custom_names, case_sensitive)
            if use_numbering and custom_names
            else ({}, {}, [])
        )

        for i, key in enumerate(sorted_keys):
            display_prefix = temp_groups[key]["display_prefix"]

            if use_numbering:
                parsed_int: Optional[int] = None
                try:
                    candidate = int(display_prefix)
                    if 0 <= candidate <= 9999:
                        parsed_int = candidate
                except (ValueError, OverflowError):
                    parsed_int = None

                target_idx = parsed_int if parsed_int is not None else i
                str_key = display_prefix if case_sensitive else display_prefix.lower()

                if str_key in explicit_by_str:
                    folder_name = self._format_custom_folder_name(target_idx, explicit_by_str[str_key])
                elif parsed_int is not None and parsed_int in explicit_by_int:
                    folder_name = self._format_custom_folder_name(target_idx, explicit_by_int[parsed_int])
                elif positional_names and 0 <= target_idx < len(positional_names):
                    folder_name = self._format_custom_folder_name(target_idx, positional_names[target_idx])
                else:
                    folder_name = f"{target_idx:02d} - {display_prefix}{suffix}"
            else:
                folder_name = f"{display_prefix}{suffix}"

            folder_name = self.sanitize_folder_name(folder_name)

            base_folder_name = folder_name
            counter = 1
            while folder_name in final_groups:
                folder_name = f"{base_folder_name}_{counter}"
                counter += 1

            final_groups[folder_name] = temp_groups[key]["files"]

        return final_groups

    def count_conflicts(self, groups: Dict[str, List[Path]]) -> int:
        """Count how many files in ``groups`` already exist in their target folder."""
        conflicts = 0
        for folder_name, file_list in groups.items():
            target_folder = self.source_path / folder_name
            for file_path in file_list:
                if os.path.lexists(target_folder / file_path.name):
                    conflicts += 1
        return conflicts

    @staticmethod
    def calculate_total_size(groups: Dict[str, List[Path]]) -> int:
        """Calculate total byte size of all accessible files in ``groups``."""
        total = 0
        for file_list in groups.values():
            for file_path in file_list:
                st = FileGrouper._safe_stat(file_path)
                if st is not None:
                    total += st.st_size
        return total

    def _get_unique_path(self, target_folder: Path, original_name: str) -> Path:
        base, ext = os.path.splitext(original_name)
        counter = 1
        new_path = target_folder / original_name
        while os.path.lexists(new_path):
            new_path = target_folder / f"{base} ({counter}){ext}"
            counter += 1
        return new_path

    def _move_with_overwrite(self, src_path: Path, dst_path: Path) -> None:
        """Atomically overwrite ``dst_path`` with ``src_path`` when possible."""
        try:
            os.replace(str(src_path), str(dst_path))
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            # Cross-device fallback: back up destination before moving
            backup_path = dst_path.with_name(f".{dst_path.name}.{uuid.uuid4().hex[:6]}.bak")
            shutil.move(str(dst_path), str(backup_path))
            try:
                shutil.move(str(src_path), str(dst_path))
            except Exception:
                try:
                    shutil.move(str(backup_path), str(dst_path))
                except Exception:
                    pass
                raise
            try:
                backup_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _flush_log_batch(
        self,
        existing_log: List[dict],
        pending_batch: List[Tuple[dict, Path, Path, bool]],
        translate_func: Callable[..., str],
        log_callback,
    ) -> Tuple[int, int, int]:
        """Persist ``existing_log`` and roll back ``pending_batch`` if saving fails.

        Returns ``(committed_moved, committed_renamed, error_count)``.
        """
        if not pending_batch:
            return 0, 0, 0

        try:
            self._save_log(existing_log)
            moved = len(pending_batch)
            renamed = sum(1 for _, _, _, was_renamed in pending_batch if was_renamed)
            pending_batch.clear()
            return moved, renamed, 0
        except Exception as e:
            errors = 0
            for _entry, original_path, dst_path, _ in reversed(pending_batch):
                existing_log.pop()
                try:
                    shutil.move(str(dst_path), str(original_path))
                    errors += 1
                    if log_callback:
                        log_callback(
                            translate_func("error_log_save_move", name=dst_path.name, error=e),
                            "ERROR",
                        )
                except Exception as e2:
                    errors += 1
                    if log_callback:
                        log_callback(
                            translate_func("error_rollback", name=dst_path.name, error1=e, error2=e2),
                            "ERROR",
                        )
            pending_batch.clear()
            return 0, 0, errors

    def execute_move(
        self,
        filter_text: str,
        suffix: str,
        use_numbering: bool,
        custom_names: List[str],
        case_sensitive: bool,
        conflict_policy: str,
        sort_mode: str = "name",
        progress_callback=None,
        log_callback=None,
        delimiter: str = "-",
        translate_func: Optional[Callable[..., str]] = None,
        log_flush_interval: int = 25,
        cancel_event: Optional[threading.Event] = None,
        groups: Optional[Dict[str, List[Path]]] = None,
    ) -> Tuple[int, int, int, int]:
        t = translate_func or _default_translate
        flush_interval = max(1, log_flush_interval)

        if groups is None:
            groups = self.preview_groups(
                filter_text,
                suffix,
                use_numbering,
                custom_names,
                case_sensitive,
                sort_mode,
                delimiter=delimiter,
            )
        if not groups:
            return 0, 0, 0, 0

        existing_log = self._load_log()
        batch_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"

        moved_count = 0
        skipped_count = 0
        renamed_count = 0
        error_count = 0
        total = sum(len(files) for files in groups.values())
        current = 0
        pending_batch: List[Tuple[dict, Path, Path, bool]] = []
        cancelled = False

        for folder_name, file_list in groups.items():
            if cancel_event is not None and cancel_event.is_set():
                if not cancelled and log_callback:
                    log_callback(t("warn_operation_cancelled"), "WARN")
                cancelled = True
                break

            target_folder = self.source_path / folder_name
            try:
                target_folder.mkdir(exist_ok=True)
            except Exception as e:
                if log_callback:
                    log_callback(t("error_create_folder", name=target_folder, error=e), "ERROR")
                error_count += len(file_list)
                current += len(file_list)
                if progress_callback:
                    progress_callback(current, total, folder_name)
                continue

            for file_path in file_list:
                if cancel_event is not None and cancel_event.is_set():
                    if not cancelled and log_callback:
                        log_callback(t("warn_operation_cancelled"), "WARN")
                    cancelled = True
                    break

                current += 1
                if progress_callback:
                    progress_callback(current, total, file_path.name)

                if not os.path.lexists(file_path):
                    if log_callback:
                        log_callback(t("warn_source_missing", name=file_path.name), "WARN")
                    skipped_count += 1
                    continue

                dst_path = target_folder / file_path.name
                was_renamed = False
                overwrote = False

                if os.path.lexists(dst_path):
                    if dst_path.is_dir() and not dst_path.is_symlink():
                        error_count += 1
                        if log_callback:
                            log_callback(t("error_dst_is_dir", name=dst_path.name), "ERROR")
                        continue
                    if conflict_policy == "Skip":
                        skipped_count += 1
                        if log_callback:
                            log_callback(t("warn_skipped", name=file_path.name), "WARN")
                        continue
                    elif conflict_policy == "Overwrite":
                        overwrote = True
                        if log_callback:
                            log_callback(t("warn_overwrite", name=file_path.name), "WARN")
                    elif conflict_policy == "Auto-Rename":
                        dst_path = self._get_unique_path(target_folder, file_path.name)
                        was_renamed = True
                        if log_callback:
                            log_callback(t("info_auto_renamed", name=dst_path.name), "INFO")

                original_canonical = file_path.parent.resolve() / file_path.name
                dst_canonical = dst_path.parent.resolve() / dst_path.name

                try:
                    if overwrote:
                        self._move_with_overwrite(file_path, dst_path)
                    else:
                        shutil.move(str(file_path), str(dst_path))
                except Exception as e:
                    error_count += 1
                    err_key = "error_overwrite" if overwrote else "error_move"
                    if log_callback:
                        log_callback(t(err_key, name=file_path.name, error=e), "ERROR")
                    continue

                entry = {
                    "batch_id": batch_id,
                    "original": str(original_canonical),
                    "moved_to": str(dst_canonical),
                    "group": folder_name,
                    "extension": file_path.suffix.lower(),
                    "timestamp": datetime.now().isoformat(),
                }
                existing_log.append(entry)
                pending_batch.append((entry, original_canonical, dst_canonical, was_renamed))

                if len(pending_batch) >= flush_interval:
                    m, r, err = self._flush_log_batch(existing_log, pending_batch, t, log_callback)
                    moved_count += m
                    renamed_count += r
                    error_count += err

            if cancelled:
                break

        if pending_batch:
            m, r, err = self._flush_log_batch(existing_log, pending_batch, t, log_callback)
            moved_count += m
            renamed_count += r
            error_count += err

        return moved_count, skipped_count, renamed_count, error_count

    def _is_inside_source(self, folder: Path) -> bool:
        """Return True if ``folder`` is a strict descendant of ``self.source_path``."""
        try:
            src_resolved = str(self.source_path.resolve())
            fld_resolved = str(folder.resolve())
            return fld_resolved != src_resolved and os.path.commonpath([src_resolved, fld_resolved]) == src_resolved
        except (OSError, ValueError):
            return False

    def _is_path_within_source(self, path: Path, allow_source_itself: bool = False) -> bool:
        """Return True if ``path`` (without dereferencing a leaf symlink) lies inside ``self.source_path``."""
        if path.name in ("", ".", ".."):
            return False
        try:
            src_resolved = str(self.source_path.resolve())
            candidate = os.path.normpath(str(path.parent.resolve() / path.name))
            if candidate == src_resolved:
                return allow_source_itself
            return os.path.commonpath([src_resolved, candidate]) == src_resolved
        except (OSError, ValueError):
            return False

    @staticmethod
    def _is_valid_log_entry(entry: object) -> bool:
        return (
            isinstance(entry, dict)
            and isinstance(entry.get("moved_to"), str)
            and bool(entry["moved_to"])
            and isinstance(entry.get("original"), str)
            and bool(entry["original"])
        )

    def get_undo_summary(self) -> Tuple[int, int]:
        """Return ``(batch_count, last_batch_file_count)`` for valid undo log entries."""
        if not self.log_path.exists():
            return 0, 0
        valid_entries = [entry for entry in self._load_log() if self._is_valid_log_entry(entry)]
        if not valid_entries:
            return 0, 0
        batch_ids = {entry.get("batch_id") for entry in valid_entries}
        last_batch_id = valid_entries[-1].get("batch_id")
        last_batch_count = sum(
            1 for entry in valid_entries if last_batch_id is None or entry.get("batch_id") == last_batch_id
        )
        return len(batch_ids), last_batch_count

    def has_undo_history(self) -> bool:
        """Return True if ``move_log.json`` contains at least one valid undo entry."""
        return self.log_path.exists() and self.get_undo_summary()[0] > 0

    def undo_last_move(
        self,
        progress_callback=None,
        log_callback=None,
        translate_func: Optional[Callable[..., str]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[int, int]:
        t = translate_func or _default_translate

        if not self.log_path.exists():
            return 0, 0

        log_data = self._load_log()
        if not log_data:
            return 0, 0

        valid_entries: List[dict] = []
        for entry in log_data:
            if self._is_valid_log_entry(entry):
                valid_entries.append(entry)
            elif log_callback:
                log_callback(t("warn_undo_malformed"), "WARN")

        if not valid_entries:
            try:
                self._save_log([])
            except Exception as e:
                if log_callback:
                    log_callback(t("error_log_save", error=e), "ERROR")
            return 0, 0

        last_batch_id = valid_entries[-1].get("batch_id")
        to_undo: List[dict] = []
        to_keep: List[dict] = []

        for item in valid_entries:
            if last_batch_id is None or item.get("batch_id") == last_batch_id:
                to_undo.append(item)
            else:
                to_keep.append(item)

        undone_count = 0
        total = len(to_undo)
        folders_to_cleanup: Set[Path] = set()
        failed_undo: List[dict] = []
        unprocessed: List[dict] = []
        reversed_to_undo = list(reversed(to_undo))

        for i, item in enumerate(reversed_to_undo):
            if cancel_event is not None and cancel_event.is_set():
                unprocessed = list(reversed(reversed_to_undo[i:]))
                if log_callback:
                    log_callback(t("warn_operation_cancelled"), "WARN")
                break

            dst = Path(item["moved_to"])
            original = Path(item["original"])

            if progress_callback:
                progress_callback(i + 1, total, dst.name)

            if not self._is_path_within_source(dst) or not self._is_path_within_source(original):
                if log_callback:
                    log_callback(t("warn_undo_outside_source", name=dst.name), "WARN")
                continue

            if os.path.lexists(dst):
                if os.path.lexists(original):
                    if log_callback:
                        log_callback(t("warn_undo_conflict", name=original.name), "WARN")
                    failed_undo.append(item)
                    continue
                try:
                    original.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(original))
                    undone_count += 1
                    if self._is_inside_source(dst.parent):
                        folders_to_cleanup.add(dst.parent)
                except Exception as e:
                    if log_callback:
                        log_callback(t("error_undo", name=dst.name, error=e), "ERROR")
                    failed_undo.append(item)
            else:
                if log_callback:
                    log_callback(t("warn_file_missing", name=dst.name), "WARN")
                if self._is_inside_source(dst.parent):
                    folders_to_cleanup.add(dst.parent)

        if unprocessed:
            to_keep.extend(unprocessed)
        if failed_undo:
            to_keep.extend(reversed(failed_undo))

        try:
            self._save_log(to_keep)
        except Exception as e:
            if log_callback:
                log_callback(t("error_log_save", error=e), "ERROR")

        self._cleanup_all_empty_group_folders(folders_to_cleanup, log_callback, t)

        return undone_count, len(to_keep)

    def _cleanup_all_empty_group_folders(
        self,
        known_folders: Set[Path],
        log_callback,
        translate_func: Optional[Callable[..., str]] = None,
    ):
        t = translate_func or _default_translate
        ignored_files = {".ds_store", "thumbs.db", "desktop.ini"}

        for folder in known_folders:
            if not folder.is_dir() or not self._is_inside_source(folder):
                continue

            try:
                is_conceptually_empty = True

                for item in folder.iterdir():
                    if item.is_dir():
                        is_conceptually_empty = False
                        break
                    if (
                        item.name.lower() not in ignored_files
                        and not item.name.startswith("~$")
                        and not item.name.startswith("._")
                    ):
                        is_conceptually_empty = False
                        break

                if is_conceptually_empty:
                    for _ in range(3):
                        shutil.rmtree(folder, ignore_errors=True)
                        if not folder.exists():
                            if log_callback:
                                log_callback(t("warn_cleaned_folder", name=folder.name), "INFO")
                            break
                        time.sleep(0.1)
            except Exception as e:
                if log_callback:
                    log_callback(t("warn_cleanup_failed", name=folder.name, error=e), "WARN")

    def _load_log(self) -> List[dict]:
        try:
            with open(self.log_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return []

    def _save_log(self, data: List[dict]) -> None:
        if data:
            tmp_path = self.source_path / f".{self.LOG_FILENAME}.{uuid.uuid4().hex[:6]}.tmp"
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(str(tmp_path), str(self.log_path))
            except Exception:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        elif self.log_path.exists():
            self.log_path.unlink(missing_ok=True)
