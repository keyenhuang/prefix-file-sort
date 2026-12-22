"""Headless unit and integration tests for prefix_file_sort.cli."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(root))

from prefix_file_sort import __version__  # noqa: E402
from prefix_file_sort.cli import main as cli_main  # noqa: E402


class TestCLI(unittest.TestCase):
    """Test cases for the headless CLI."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.source_path = Path(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _run_cli(self, argv):
        stdout = io.StringIO()
        stderr = io.StringIO()
        exit_code = 0
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                exit_code = cli_main(argv)
            except SystemExit as exc:
                exit_code = int(exc.code) if isinstance(exc.code, int) else 1
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_version_flag(self):
        code, out, _ = self._run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn(f"prefix-file-sort {__version__}", out)

    def test_invalid_folder_returns_nonzero(self):
        missing = str(self.source_path / "does_not_exist")
        code, _, err = self._run_cli(["preview", missing])
        self.assertEqual(code, 1)
        self.assertIn("ERROR", err)

    def test_preview_text_and_json(self):
        (self.source_path / "01-ep1.mkv").write_bytes(b"abcd")
        (self.source_path / "02-ep2.mkv").write_bytes(b"efghij")

        code, out, _ = self._run_cli(["preview", str(self.source_path), "--suffix", " - eps"])
        self.assertEqual(code, 0)
        self.assertIn("01 - eps", out)
        self.assertIn("02 - eps", out)

        code, out_json, _ = self._run_cli(["preview", str(self.source_path), "--suffix", " - eps", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out_json)
        self.assertEqual(data["group_count"], 2)
        self.assertEqual(data["file_count"], 2)
        self.assertEqual(data["total_size_bytes"], 10)
        self.assertEqual(data["conflicts"], 0)
        self.assertEqual(data["groups"]["01 - eps"], ["01-ep1.mkv"])

    def test_run_dry_run_does_not_move_files(self):
        (self.source_path / "01-a.txt").write_text("hi")
        code, out, _ = self._run_cli(
            ["run", str(self.source_path), "--suffix", " - grp", "--dry-run", "--json"]
        )
        self.assertEqual(code, 0)
        self.assertTrue((self.source_path / "01-a.txt").exists())
        data = json.loads(out)
        self.assertEqual(data["file_count"], 1)

    def test_run_options_and_undo(self):
        (self.source_path / "ep1_a.mp4").write_text("1")
        (self.source_path / "EP1_b.mp4").write_text("2")
        (self.source_path / "ep2_c.mkv").write_text("3")

        code, out, _ = self._run_cli(
            [
                "run",
                str(self.source_path),
                "--delimiter",
                "_",
                "--filter",
                "*.mp4",
                "--sort",
                "natural",
                "-i",
                "--suffix",
                " videos",
                "--conflict",
                "auto-rename",
                "--lang",
                "zh",
            ]
        )
        self.assertEqual(code, 0)
        self.assertIn("摘要", out)
        self.assertTrue((self.source_path / "ep1 videos" / "ep1_a.mp4").exists())
        self.assertTrue((self.source_path / "ep1 videos" / "EP1_b.mp4").exists())
        self.assertTrue((self.source_path / "ep2_c.mkv").exists())

        code, out_undo, _ = self._run_cli(["undo", str(self.source_path), "--lang", "zh"])
        self.assertEqual(code, 0)
        self.assertIn("已恢复 2", out_undo)
        self.assertTrue((self.source_path / "ep1_a.mp4").exists())
        self.assertTrue((self.source_path / "EP1_b.mp4").exists())
        self.assertFalse((self.source_path / "ep1 videos").exists())

    def test_run_conflict_auto_rename_and_json_summary(self):
        (self.source_path / "01-dup.txt").write_text("new")
        target = self.source_path / "01 grp"
        target.mkdir()
        (target / "01-dup.txt").write_text("old")

        code, out, _ = self._run_cli(
            [
                "run",
                str(self.source_path),
                "--suffix",
                " grp",
                "--conflict",
                "auto-rename",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        summary = json.loads(out)
        self.assertEqual(summary, {"moved": 1, "skipped": 0, "renamed": 1, "errors": 0})
        self.assertTrue((target / "01-dup (1).txt").exists())

    def test_numbered_custom_name_and_file(self):
        (self.source_path / "01-a.mkv").touch()
        (self.source_path / "OP-theme.mkv").touch()
        mapping_file = self.source_path / "names.txt"
        mapping_file.write_text("01=Season 01\n", encoding="utf-8")

        code, out, _ = self._run_cli(
            [
                "preview",
                str(self.source_path),
                "--numbered",
                "--custom-names-file",
                str(mapping_file),
                "--custom-name",
                "OP=Opening",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        groups = json.loads(out)["groups"]
        self.assertIn("01 - Season 01", groups)
        self.assertIn("01 - Opening", groups)

    def test_missing_custom_names_file_returns_nonzero(self):
        (self.source_path / "01-a.mkv").touch()
        code, _, err = self._run_cli(
            [
                "preview",
                str(self.source_path),
                "--numbered",
                "--custom-names-file",
                str(self.source_path / "missing.txt"),
            ]
        )
        self.assertEqual(code, 1)
        self.assertIn("Failed to read custom names file", err)


if __name__ == "__main__":
    unittest.main()
