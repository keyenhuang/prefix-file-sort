"""
Unit tests for the core FileGrouper business logic.

These tests import the REAL FileGrouper from ``core`` (which is intentionally
tkinter-free), so they run in any environment - including headless CI runners -
without a display server or any GUI dependencies.
"""
import json
import os
import shutil
import string
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

# Ensure the src directory is importable when run directly or via pytest.
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(root))

from prefix_file_sort.core import FileGrouper, _DEFAULT_MESSAGES, format_file_size  # noqa: E402
from prefix_file_sort.i18n import I18n, TRANSLATIONS  # noqa: E402


class TestFileGrouper(unittest.TestCase):
    """Test cases for FileGrouper class."""

    def setUp(self):
        """Set up test fixtures."""
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        """Clean up test fixtures."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_get_allowed_extensions_empty(self):
        """Test empty filter returns None."""
        result = FileGrouper.get_allowed_extensions("")
        self.assertIsNone(result)

    def test_get_allowed_extensions_single(self):
        """Test single extension parsing."""
        result = FileGrouper.get_allowed_extensions(".mp4")
        self.assertEqual(result, [".mp4"])

    def test_get_allowed_extensions_multiple(self):
        """Test multiple extensions parsing."""
        result = FileGrouper.get_allowed_extensions(".mp4, .mkv, .avi")
        self.assertEqual(result, [".mp4", ".mkv", ".avi"])

    def test_get_allowed_extensions_without_dot(self):
        """Test extensions without leading dot are normalized."""
        result = FileGrouper.get_allowed_extensions("mp4, mkv")
        self.assertEqual(result, [".mp4", ".mkv"])

    def test_get_filtered_files_empty(self):
        """Test with empty directory."""
        files = self.grouper.get_filtered_files("")
        self.assertEqual(files, [])

    def test_get_filtered_files_with_prefix(self):
        """Test filtering files with prefix."""
        # Create test files
        (self.source_path / "01-test.mkv").touch()
        (self.source_path / "02-test.mkv").touch()
        (self.source_path / "no-prefix.txt").touch()

        files = self.grouper.get_filtered_files("")
        # Only files with '-' in name are included
        names = [f.name for f in files]
        self.assertIn("01-test.mkv", names)
        self.assertIn("02-test.mkv", names)
        self.assertIn("no-prefix.txt", names)  # "no-prefix" contains "-"

    def test_get_filtered_files_with_extension_filter(self):
        """Test filtering by extension."""
        # Create test files
        (self.source_path / "01-test.mkv").touch()
        (self.source_path / "01-test.mp4").touch()
        (self.source_path / "02-test.avi").touch()

        files = self.grouper.get_filtered_files(".mkv, .mp4")
        self.assertEqual(len(files), 2)

        names = [f.name for f in files]
        self.assertIn("01-test.mkv", names)
        self.assertIn("01-test.mp4", names)
        self.assertNotIn("02-test.avi", names)

    def test_get_filtered_files_excludes_log(self):
        """Test that move_log.json is excluded."""
        # Create test files
        (self.source_path / "01-test.mkv").touch()
        (self.source_path / "move_log.json").touch()

        files = self.grouper.get_filtered_files("")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, "01-test.mkv")

    def test_preview_groups_basic(self):
        """Test basic grouping by prefix."""
        # Create test files
        (self.source_path / "01-S01E01.mkv").touch()
        (self.source_path / "01-S01E02.mkv").touch()
        (self.source_path / "02-S02E01.mkv").touch()

        groups = self.grouper.preview_groups("", " episodes", False, [], True)

        self.assertEqual(len(groups), 2)
        self.assertIn("01 episodes", groups)
        self.assertIn("02 episodes", groups)
        self.assertEqual(len(groups["01 episodes"]), 2)
        self.assertEqual(len(groups["02 episodes"]), 1)

    def test_preview_groups_numbered_mode(self):
        """Test grouping with numbered custom mode."""
        # Create test files with prefixes 0 and 1
        (self.source_path / "0-S01E01.mkv").touch()
        (self.source_path / "1-S02E01.mkv").touch()

        custom_names = [" - First", " - Second"]
        groups = self.grouper.preview_groups("", "", True, custom_names, True)

        self.assertEqual(len(groups), 2)
        self.assertIn("00 - First", groups)
        self.assertIn("01 - Second", groups)

    def test_preview_groups_case_insensitive(self):
        """Test case-insensitive prefix grouping."""
        # Create test files
        (self.source_path / "ABC-file1.txt").touch()
        (self.source_path / "abc-file2.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], False)

        # With case insensitive, they should be in the same group
        self.assertEqual(len(groups), 1)

    def test_preview_groups_case_sensitive(self):
        """Test case-sensitive prefix grouping."""
        # Create test files
        (self.source_path / "ABC-file1.txt").touch()
        (self.source_path / "abc-file2.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True)

        # With case sensitive, they should be in different groups
        self.assertEqual(len(groups), 2)

    def test_preview_groups_no_files(self):
        """Test preview with no matching files."""
        # Create a file without dash in name (no valid prefix)
        (self.source_path / "nopre.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True)
        self.assertEqual(len(groups), 0)


class TestFileGrouperEdgeCases(unittest.TestCase):
    """Edge case tests for FileGrouper."""

    def setUp(self):
        """Set up test fixtures."""
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        """Clean up test fixtures."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_prefix_with_only_numbers(self):
        """Test files with only numeric prefix."""
        (self.source_path / "123-file.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True)
        self.assertEqual(len(groups), 1)
        self.assertIn("123 files", groups)

    def test_prefix_with_special_chars(self):
        """Test files with special characters in prefix."""
        (self.source_path / "S01-E01.mp4").touch()

        groups = self.grouper.preview_groups("", " video", False, [], True)
        self.assertEqual(len(groups), 1)

    def test_empty_prefix_excluded(self):
        """Test that files with empty prefix are excluded."""
        (self.source_path / "-file1.txt").touch()
        (self.source_path / "prefix-file2.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True)
        self.assertEqual(len(groups), 1)

    def test_many_files_per_group(self):
        """Test grouping many files per prefix."""
        for i in range(10):
            (self.source_path / f"01-file{i}.txt").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True)
        self.assertEqual(len(groups["01 files"]), 10)


class TestSortModes(unittest.TestCase):
    """Tests for the sort_mode parameter of preview_groups."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _make(self, name, size=0, mtime=None):
        p = self.source_path / name
        p.touch()
        if size:
            with open(p, "wb") as f:
                f.seek(size - 1)
                f.write(b"\0")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def test_default_name_sort(self):
        """Default sort is alphabetical by prefix."""
        self._make("banana-x.txt")
        self._make("apple-x.txt")
        groups = self.grouper.preview_groups("", " g", False, [], True, "name")
        self.assertEqual(list(groups.keys()), ["apple g", "banana g"])

    def test_natural_sort(self):
        """Natural sort orders 2 before 10."""
        for i in [1, 2, 10]:
            self._make(f"{i}-file.txt")
        groups = self.grouper.preview_groups("", " g", False, [], True, "natural")
        self.assertEqual(list(groups.keys()), ["1 g", "2 g", "10 g"])

    def test_mtime_newest_first(self):
        self._make("old-x.txt", mtime=1000)
        self._make("new-x.txt", mtime=9999)
        groups = self.grouper.preview_groups("", " g", False, [], True, "mtime_newest")
        self.assertEqual(list(groups.keys())[0], "new g")

    def test_mtime_oldest_first(self):
        self._make("old-x.txt", mtime=1000)
        self._make("new-x.txt", mtime=9999)
        groups = self.grouper.preview_groups("", " g", False, [], True, "mtime_oldest")
        self.assertEqual(list(groups.keys())[0], "old g")

    def test_size_largest_first(self):
        self._make("big-x.txt", size=5000)
        self._make("small-x.txt", size=100)
        groups = self.grouper.preview_groups("", " g", False, [], True, "size_largest")
        self.assertEqual(list(groups.keys())[0], "big g")

    def test_size_smallest_first(self):
        self._make("big-x.txt", size=5000)
        self._make("small-x.txt", size=100)
        groups = self.grouper.preview_groups("", " g", False, [], True, "size_smallest")
        self.assertEqual(list(groups.keys())[0], "small g")


class TestExecuteAndUndo(unittest.TestCase):
    """Integration tests for execute_move and undo_last_move."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_execute_move_basic(self):
        """Files are moved into prefix-named folders."""
        (self.source_path / "01-a.mkv").touch()
        (self.source_path / "01-b.mkv").touch()
        (self.source_path / "02-c.mkv").touch()

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " eps", False, [], True, "Skip")

        self.assertEqual(moved, 3)
        self.assertEqual(skipped, 0)
        self.assertTrue((self.source_path / "01 eps" / "01-a.mkv").exists())
        self.assertTrue((self.source_path / "02 eps" / "02-c.mkv").exists())

    def test_execute_move_conflict_skip(self):
        """Skip policy leaves the existing destination intact."""
        (self.source_path / "01-a.mkv").touch()
        target_folder = self.source_path / "01 eps"
        target_folder.mkdir()
        (target_folder / "01-a.mkv").write_text("existing")

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " eps", False, [], True, "Skip")

        self.assertEqual(moved, 0)
        self.assertEqual(skipped, 1)
        self.assertEqual((target_folder / "01-a.mkv").read_text(), "existing")

    def test_execute_move_conflict_auto_rename(self):
        """Auto-Rename creates a uniquely named copy instead of overwriting."""
        (self.source_path / "01-a.mkv").touch()
        target_folder = self.source_path / "01 eps"
        target_folder.mkdir()
        (target_folder / "01-a.mkv").write_text("existing")

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " eps", False, [], True, "Auto-Rename")

        self.assertEqual(moved, 1)
        self.assertEqual(renamed, 1)
        self.assertTrue((target_folder / "01-a.mkv").exists())
        self.assertTrue((target_folder / "01-a (1).mkv").exists())

    def test_undo_last_move_restores_files(self):
        """Undo moves files back and cleans up empty group folders."""
        (self.source_path / "01-a.mkv").touch()
        self.grouper.execute_move("", " eps", False, [], True, "Skip")
        self.assertTrue((self.source_path / "01 eps" / "01-a.mkv").exists())

        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual(undone, 1)
        self.assertEqual(remaining, 0)
        self.assertTrue((self.source_path / "01-a.mkv").exists())
        self.assertFalse((self.source_path / "01 eps").exists())

    def test_undo_with_no_log(self):
        """Undo is a no-op when there is no move log."""
        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual((undone, remaining), (0, 0))

    def test_execute_move_conflict_overwrite(self):
        """Overwrite policy replaces existing destination file with new content."""
        (self.source_path / "01-a.mkv").write_text("new content")
        target_folder = self.source_path / "01 eps"
        target_folder.mkdir()
        (target_folder / "01-a.mkv").write_text("old content")

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " eps", False, [], True, "Overwrite")

        self.assertEqual(moved, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(errors, 0)
        self.assertEqual((target_folder / "01-a.mkv").read_text(), "new content")
        self.assertFalse((self.source_path / "01-a.mkv").exists())

    def test_execute_move_destination_is_directory(self):
        """Move fails gracefully when destination path is an existing directory."""
        (self.source_path / "01-a.mkv").write_text("data")
        target_folder = self.source_path / "01 eps"
        (target_folder / "01-a.mkv").mkdir(parents=True)

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " eps", False, [], True, "Overwrite")

        self.assertEqual(moved, 0)
        self.assertEqual(errors, 1)
        self.assertTrue((self.source_path / "01-a.mkv").exists())

    def test_undo_skips_when_original_already_exists(self):
        """Undo must not silently overwrite a newer file at the original path."""
        (self.source_path / "01-a.mkv").write_text("moved version")
        self.grouper.execute_move("", " eps", False, [], True, "Skip")

        # Create a new file at the original path
        (self.source_path / "01-a.mkv").write_text("newer version")

        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual(undone, 0)
        self.assertEqual(remaining, 1)
        self.assertEqual((self.source_path / "01-a.mkv").read_text(), "newer version")
        self.assertEqual((self.source_path / "01 eps" / "01-a.mkv").read_text(), "moved version")

    def test_undo_does_not_delete_unrelated_numeric_folders(self):
        """Undo only cleans up folders from the undone batch, never unrelated 01* dirs."""
        unrelated = self.source_path / "01_unrelated_empty"
        unrelated.mkdir()
        (self.source_path / "02-a.mkv").touch()
        self.grouper.execute_move("", " eps", False, [], True, "Skip")

        self.grouper.undo_last_move()
        self.assertFalse((self.source_path / "02 eps").exists())
        self.assertTrue(unrelated.exists())

    def test_multi_batch_undo_only_reverts_last_batch(self):
        """Undoing only reverts the most recent batch and preserves earlier batches."""
        (self.source_path / "01-a.mkv").touch()
        self.grouper.execute_move("", " eps", False, [], True, "Skip")

        (self.source_path / "02-b.mkv").touch()
        self.grouper.execute_move("", " eps", False, [], True, "Skip")

        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual(undone, 1)
        self.assertEqual(remaining, 1)
        self.assertTrue((self.source_path / "02-b.mkv").exists())
        self.assertTrue((self.source_path / "01 eps" / "01-a.mkv").exists())

        undone2, remaining2 = self.grouper.undo_last_move()
        self.assertEqual(undone2, 1)
        self.assertEqual(remaining2, 0)
        self.assertTrue((self.source_path / "01-a.mkv").exists())

    def test_batched_log_flush_many_files(self):
        """Moving more files than log_flush_interval persists all entries and undoes cleanly."""
        count = 60
        for i in range(count):
            (self.source_path / f"01-file_{i:03d}.txt").touch()

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "", " batch", False, [], True, "Skip", log_flush_interval=15)

        self.assertEqual((moved, skipped, renamed, errors), (count, 0, 0, 0))
        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual((undone, remaining), (count, 0))


class TestSafetyAndDelimiter(unittest.TestCase):
    """Tests for folder name sanitization, custom delimiter, and localized logging."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_sanitize_folder_name_prevents_traversal_and_reserved_names(self):
        self.assertEqual(FileGrouper.sanitize_folder_name(".."), "_group")
        self.assertEqual(FileGrouper.sanitize_folder_name("."), "_group")
        self.assertEqual(FileGrouper.sanitize_folder_name("CON"), "_CON")
        self.assertEqual(FileGrouper.sanitize_folder_name("a:b/c*d?"), "a_b_c_d_")

    def test_preview_prevents_dotdot_prefix_traversal(self):
        (self.source_path / "..-evil.txt").touch()
        groups = self.grouper.preview_groups("", "", False, [], True)
        self.assertNotIn("..", groups)
        self.assertIn("_group", groups)

    def test_custom_delimiter(self):
        (self.source_path / "ep01_intro.mp4").touch()
        (self.source_path / "ep01_main.mp4").touch()
        (self.source_path / "ep02_intro.mp4").touch()
        (self.source_path / "no-underscore.mp4").touch()

        groups = self.grouper.preview_groups("", " files", False, [], True, delimiter="_")
        self.assertEqual(list(groups.keys()), ["ep01 files", "ep02 files"])
        self.assertEqual(len(groups["ep01 files"]), 2)

        moved, _, _, errors = self.grouper.execute_move(
            "", " files", False, [], True, "Skip", delimiter="_")
        self.assertEqual((moved, errors), (3, 0))
        self.assertTrue((self.source_path / "ep01 files" / "ep01_intro.mp4").exists())
        self.assertTrue((self.source_path / "no-underscore.mp4").exists())

    def test_localized_log_callback(self):
        (self.source_path / "01-a.mkv").touch()
        target = self.source_path / "01 eps"
        target.mkdir()
        (target / "01-a.mkv").touch()

        logs = []
        i18n_zh = I18n("zh")
        self.grouper.execute_move(
            "", " eps", False, [], True, "Skip",
            log_callback=lambda msg, lvl: logs.append((lvl, msg)),
            translate_func=i18n_zh,
        )
        self.assertTrue(any("已跳过" in msg for _, msg in logs))


class TestI18n(unittest.TestCase):
    """Verify translation completeness and placeholder consistency."""

    def test_en_and_zh_keys_match(self):
        en_keys = set(TRANSLATIONS["en"].keys())
        zh_keys = set(TRANSLATIONS["zh"].keys())
        self.assertEqual(en_keys, zh_keys)

    def test_placeholders_match_across_languages(self):
        fmt = string.Formatter()
        for key in TRANSLATIONS["en"]:
            en_fields = {name for _, name, _, _ in fmt.parse(TRANSLATIONS["en"][key]) if name}
            zh_fields = {name for _, name, _, _ in fmt.parse(TRANSLATIONS["zh"][key]) if name}
            self.assertEqual(en_fields, zh_fields, f"Placeholder mismatch for key: {key}")

    def test_core_default_messages_exist_in_i18n(self):
        fmt = string.Formatter()
        for key, default_msg in _DEFAULT_MESSAGES.items():
            self.assertIn(key, TRANSLATIONS["en"], f"Missing EN key for core message: {key}")
            self.assertIn(key, TRANSLATIONS["zh"], f"Missing ZH key for core message: {key}")
            default_fields = {name for _, name, _, _ in fmt.parse(default_msg) if name}
            en_fields = {name for _, name, _, _ in fmt.parse(TRANSLATIONS["en"][key]) if name}
            zh_fields = {name for _, name, _, _ in fmt.parse(TRANSLATIONS["zh"][key]) if name}
            self.assertEqual(default_fields, en_fields, f"Core/EN placeholder mismatch for key: {key}")
            self.assertEqual(default_fields, zh_fields, f"Core/ZH placeholder mismatch for key: {key}")


class TestV2OptimizationsAndSafety(unittest.TestCase):
    """Tests for v2.0.0 optimizations, helpers, cancellation, symlinks, and security checks."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)
        self.grouper = FileGrouper(self.source_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_extended_allowed_extensions_parsing(self):
        result = FileGrouper.get_allowed_extensions("*.JPG， .png; mkv、mp4, ., jpg")
        self.assertEqual(result, [".jpg", ".png", ".mkv", ".mp4"])
        self.assertIsNone(FileGrouper.get_allowed_extensions(" , ; * . "))

    def test_name_sort_case_insensitive_and_tie_breaking(self):
        for name in ("banana-1.txt", "Apple-1.txt", "cherry-1.txt"):
            (self.source_path / name).touch()
        groups = self.grouper.preview_groups("", " g", False, [], True, sort_mode="name")
        self.assertEqual(list(groups.keys()), ["Apple g", "banana g", "cherry g"])

    def test_mtime_oldest_uses_minimum_file_mtime(self):
        p_a_old = self.source_path / "a-old.txt"
        p_a_new = self.source_path / "a-new.txt"
        p_b_mid = self.source_path / "b-mid.txt"
        for p, ts in ((p_a_old, 100), (p_a_new, 9000), (p_b_mid, 500)):
            p.touch()
            os.utime(p, (ts, ts))

        groups = self.grouper.preview_groups("", " g", False, [], True, sort_mode="mtime_oldest")
        self.assertEqual(list(groups.keys()), ["a g", "b g"])

        groups_newest = self.grouper.preview_groups("", " g", False, [], True, sort_mode="mtime_newest")
        self.assertEqual(list(groups_newest.keys()), ["a g", "b g"])

    def test_mtime_tie_breaking_is_alphabetical(self):
        for name in ("zeta-1.txt", "alpha-1.txt"):
            p = self.source_path / name
            p.touch()
            os.utime(p, (2000, 2000))
        self.assertEqual(
            list(self.grouper.preview_groups("", " g", False, [], True, "mtime_newest").keys()),
            ["alpha g", "zeta g"],
        )
        self.assertEqual(
            list(self.grouper.preview_groups("", " g", False, [], True, "mtime_oldest").keys()),
            ["alpha g", "zeta g"],
        )

    def test_numbered_custom_mode_mappings_and_spacing(self):
        (self.source_path / "00-intro.mkv").touch()
        (self.source_path / "01-ep1.mkv").touch()
        (self.source_path / "02-ep2.mkv").touch()
        (self.source_path / "OP-theme.mkv").touch()

        custom_names = ["Season 00", "Ignored Slot", "- Dashed", "01=Season 01", "OP=Opening"]
        groups = self.grouper.preview_groups("", "", True, custom_names, True)
        self.assertIn("00 - Season 00", groups)
        self.assertIn("01 - Season 01", groups)
        self.assertIn("02 - Dashed", groups)
        # Non-numeric OP gets positional index 3
        self.assertIn("03 - Opening", groups)

        # Verify pre-spaced legacy custom entry still yields "00 - First"
        groups_legacy = self.grouper.preview_groups("", "", True, [" - First"], True)
        self.assertIn("00 - First", groups_legacy)

    def test_helpers_conflicts_size_and_undo_summary(self):
        self.assertEqual(format_file_size(0), "0 B")
        self.assertEqual(format_file_size(512), "512 B")
        self.assertEqual(format_file_size(2048), "2.0 KB")
        self.assertEqual(format_file_size(5 * 1024 * 1024), "5.00 MB")

        (self.source_path / "01-a.txt").write_bytes(b"12345")
        (self.source_path / "01-b.txt").write_bytes(b"67890")
        target = self.source_path / "01 g"
        target.mkdir()
        (target / "01-a.txt").write_bytes(b"old")

        groups = self.grouper.preview_groups("", " g", False, [], True)
        self.assertEqual(self.grouper.count_conflicts(groups), 1)
        self.assertEqual(FileGrouper.calculate_total_size(groups), 10)
        self.assertFalse(self.grouper.has_undo_history())
        self.assertEqual(self.grouper.get_undo_summary(), (0, 0))

        moved, skipped, _, errors = self.grouper.execute_move(
            "", " g", False, [], True, "Skip", groups=groups
        )
        self.assertEqual((moved, skipped, errors), (1, 1, 0))
        self.assertTrue(self.grouper.has_undo_history())
        self.assertEqual(self.grouper.get_undo_summary(), (1, 1))

    def test_execute_move_cancellation_flushes_partial_batch(self):
        for i in range(5):
            (self.source_path / f"01-file_{i}.txt").write_text(f"data-{i}")

        cancel_event = threading.Event()
        logs = []

        def progress_cb(current, _total, _name):
            if current == 1:
                cancel_event.set()

        moved, skipped, renamed, errors = self.grouper.execute_move(
            "",
            " g",
            False,
            [],
            True,
            "Skip",
            progress_callback=progress_cb,
            log_callback=lambda msg, lvl: logs.append((lvl, msg)),
            cancel_event=cancel_event,
        )
        self.assertEqual((moved, skipped, renamed, errors), (1, 0, 0, 0))
        self.assertTrue(any("cancelled" in msg.lower() for _, msg in logs))

        undone, remaining = self.grouper.undo_last_move()
        self.assertEqual((undone, remaining), (1, 0))

    def test_execute_move_rollback_on_save_log_failure(self):
        (self.source_path / "01-a.txt").write_text("alpha")
        (self.source_path / "01-b.txt").write_text("beta")
        logs = []

        with mock.patch.object(self.grouper, "_save_log", side_effect=OSError("disk full")):
            moved, skipped, renamed, errors = self.grouper.execute_move(
                "",
                " g",
                False,
                [],
                True,
                "Skip",
                log_callback=lambda msg, lvl: logs.append((lvl, msg)),
            )

        self.assertEqual((moved, skipped, renamed, errors), (0, 0, 0, 2))
        self.assertTrue((self.source_path / "01-a.txt").exists())
        self.assertTrue((self.source_path / "01-b.txt").exists())
        self.assertTrue(any(lvl == "ERROR" for lvl, _ in logs))

    def test_symlink_move_and_undo_preserve_external_target(self):
        with tempfile.TemporaryDirectory() as ext_dir:
            ext_file = Path(ext_dir) / "target.txt"
            ext_file.write_text("external")
            link_path = self.source_path / "01-link.txt"
            try:
                os.symlink(ext_file, link_path)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Symlinks not supported: {exc}")

            moved, _, _, errors = self.grouper.execute_move("", " g", False, [], True, "Skip")
            self.assertEqual((moved, errors), (1, 0))
            moved_link = self.source_path / "01 g" / "01-link.txt"
            self.assertTrue(moved_link.is_symlink())
            self.assertTrue(ext_file.exists())

            log_entries = json.loads(self.grouper.log_path.read_text(encoding="utf-8"))
            self.assertEqual(Path(log_entries[0]["original"]).name, "01-link.txt")
            self.assertEqual(Path(log_entries[0]["moved_to"]).name, "01-link.txt")

            undone, remaining = self.grouper.undo_last_move()
            self.assertEqual((undone, remaining), (1, 0))
            self.assertTrue(link_path.is_symlink())
            self.assertTrue(ext_file.exists())

            # Broken symlink at destination counts as conflict with lexists
            target_dir = self.source_path / "01 g"
            target_dir.mkdir(exist_ok=True)
            broken_dst = target_dir / "01-link.txt"
            os.symlink(Path(ext_dir) / "missing.txt", broken_dst)
            groups = self.grouper.preview_groups("", " g", False, [], True)
            self.assertEqual(self.grouper.count_conflicts(groups), 1)
            moved2, skipped2, _, _ = self.grouper.execute_move("", " g", False, [], True, "Skip")
            self.assertEqual((moved2, skipped2), (0, 1))

    def test_undo_blocks_paths_outside_source_and_skips_malformed(self):
        with tempfile.TemporaryDirectory() as ext_dir:
            ext_file = Path(ext_dir) / "secret.txt"
            ext_file.write_text("keep-me")
            victim_dst = Path(ext_dir) / "moved_secret.txt"

            log_payload = [
                "not-a-dict",
                {"batch_id": "b1", "original": "", "moved_to": ""},
                {
                    "batch_id": "b1",
                    "original": str(ext_file),
                    "moved_to": str(victim_dst),
                },
            ]
            self.grouper.log_path.write_text(json.dumps(log_payload), encoding="utf-8")

            logs = []
            undone, remaining = self.grouper.undo_last_move(
                log_callback=lambda msg, lvl: logs.append((lvl, msg))
            )
            self.assertEqual((undone, remaining), (0, 0))
            self.assertTrue(ext_file.exists())
            self.assertFalse(victim_dst.exists())
            self.assertTrue(any("outside source folder" in msg for _, msg in logs))
            self.assertTrue(any("malformed" in msg for _, msg in logs))

    def test_undo_mid_batch_cancellation_preserves_order(self):
        for i in range(4):
            (self.source_path / f"01-item_{i}.txt").write_text(str(i))
        self.grouper.execute_move("", " g", False, [], True, "Skip")

        cancel_event = threading.Event()

        def progress_cb(current, _total, _name):
            if current == 2:
                cancel_event.set()

        undone, remaining = self.grouper.undo_last_move(
            progress_callback=progress_cb,
            cancel_event=cancel_event,
        )
        self.assertEqual(undone, 2)
        self.assertEqual(remaining, 2)

        kept = json.loads(self.grouper.log_path.read_text(encoding="utf-8"))
        kept_names = [Path(e["original"]).name for e in kept]
        self.assertEqual(kept_names, ["01-item_0.txt", "01-item_1.txt"])


if __name__ == '__main__':
    unittest.main()
