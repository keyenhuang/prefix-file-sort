"""Tests for headless themes module, __main__ routing, and GUI utility helpers."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(root))

from prefix_file_sort import __version__  # noqa: E402
from prefix_file_sort.themes import ThemeManager, get_current_theme_name, set_theme  # noqa: E402


class TestThemesHeadless(unittest.TestCase):
    """Ensure themes.py stays tkinter-free at import time and manages themes."""

    def test_themes_import_does_not_load_tkinter(self):
        env = dict(os.environ, PYTHONPATH=str(root / "src"))
        code = (
            "import sys; import prefix_file_sort.themes; "
            "assert 'tkinter' not in sys.modules, 'tkinter should not be imported'"
        )
        result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_theme_manager_switch_and_colors(self):
        mgr = ThemeManager("light")
        self.assertEqual(mgr.theme_name, "light")
        self.assertEqual(mgr.get_color("bg_primary"), "#FFFFFF")
        self.assertTrue(mgr.set_theme("dark"))
        self.assertEqual(mgr.theme_name, "dark")
        self.assertFalse(mgr.set_theme("nonexistent"))
        self.assertEqual(mgr.theme_name, "dark")

        set_theme("dark")
        self.assertEqual(get_current_theme_name(), "dark")
        set_theme("light")
        self.assertEqual(get_current_theme_name(), "light")


class TestMainEntryRouting(unittest.TestCase):
    """Verify __main__.py routes CLI args without importing GUI dependencies."""

    def test_module_version_runs_without_gui_imports(self):
        env = dict(os.environ, PYTHONPATH=str(root / "src"))
        code = (
            "import sys\n"
            "from prefix_file_sort.__main__ import main\n"
            "try:\n"
            "    main(['--version'])\n"
            "except SystemExit as e:\n"
            "    assert e.code == 0\n"
            "assert 'tkinter' not in sys.modules\n"
            "assert 'customtkinter' not in sys.modules\n"
        )
        result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"prefix-file-sort {__version__}", result.stdout)


class TestGUIHelpers(unittest.TestCase):
    """Test pure helper functions from main.py when customtkinter is installed."""

    def setUp(self):
        try:
            import prefix_file_sort.main as gui_main
        except ImportError as exc:
            self.skipTest(f"GUI dependencies not installed: {exc}")
        self.gui_main = gui_main

    def test_parse_drop_path_variants(self):
        parse = self.gui_main.parse_drop_path
        self.assertEqual(parse("{/tmp/my folder}"), "/tmp/my folder")
        self.assertEqual(parse("  /tmp/plain  "), "/tmp/plain")
        self.assertEqual(parse("file:///tmp/my%20folder"), "/tmp/my folder")
        self.assertEqual(parse("file:///C:/Users/Alice/Files"), "C:/Users/Alice/Files")
        self.assertEqual(parse("file://localhost/tmp/test"), "/tmp/test")
        self.assertEqual(
            parse("{/tmp/first dir} {/tmp/second dir}", splitlist_func=lambda _s: ("/tmp/first dir", "/tmp/second dir")),
            "/tmp/first dir",
        )

    def test_atomic_save_and_load_settings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            primary = os.path.join(tmpdir, "settings.json")
            fallback = os.path.join(tmpdir, "fallback.json")
            with mock.patch.object(self.gui_main, "APP_SETTINGS_FILE", primary), mock.patch.object(
                self.gui_main, "APP_SETTINGS_FILE_LOCAL", fallback
            ):
                payload = {"theme": "light", "language": "zh", "default_suffix": " - test"}
                self.gui_main.save_settings(payload)
                loaded = self.gui_main.load_settings()
                self.assertEqual(loaded, payload)
                # Ensure no leftover temp files
                self.assertEqual(os.listdir(tmpdir), ["settings.json"])


if __name__ == "__main__":
    unittest.main()
