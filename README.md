# prefix-file-sort

![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)
![License](https://img.shields.io/badge/License-MIT-green.svg)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-purple.svg)
![CI](https://github.com/keyenhuang/prefix-file-sort/actions/workflows/test.yml/badge.svg)

A smart file grouping tool that automatically organizes files into folders based on their filename prefixes. Perfect for sorting TV series episodes, numbered documents, or any files with consistent naming patterns.

> **📥 Download Standalone Executable (Windows)**:  
> Download the latest ready-to-run binary from [GitHub Releases](https://github.com/keyenhuang/prefix-file-sort/releases) (`prefix-file-sort-windows.zip`). No Python installation required!

## ✨ Features

- **🔍 Smart Prefix Detection**: Automatically extracts and groups files by their filename prefix (text before the first `-` or a custom delimiter)
- **👁️ Real-time Preview**: Background preview with total file size and target conflict warnings before moving any files
- **↩️ Safe Undo**: One-click undo of the last batch with conflict detection, path containment checks, and accurate batch/file counts
- **💻 Headless CLI**: Full-featured command-line interface (`preview`, `run`, `--dry-run`, `undo`, `--json`) with zero GUI dependencies
- **⚡ Multi-threaded & Cancellable**: Non-blocking UI with queued/coalesced progress updates, Cancel button, and safe window close during operations
- **🎯 Flexible Filtering**: Filter files by extension (supports `,`, `;`, `，`, `、`, and `*.ext` syntax)
- **🔀 Multiple Sort Modes**: Order groups by name, natural order, modification time (newest/oldest file), or total file size
- **🔄 Conflict Handling**: Choose how to handle naming conflicts (Skip, Overwrite, Auto-Rename)
- **📁 Drag & Drop & Quick Open**: Drag folders (or `file://` URIs) directly into the app, pass a folder path on startup, and jump straight to it with **Open Folder**
- **🎨 Themes & Languages**: Built-in light/dark/system themes, persisted preferences & window size, and English / 中文 interface
- **📋 Activity Log**: Color-coded, capped-display, lossless-exportable activity log with Save-As dialog

## 📸 Screenshots

<p align="center">
  <img src="docs/images/app_screenshot.png" alt="File Grouper GUI" width="900">
</p>

## 🚀 Quick Start

### Prerequisites
- Python 3.8 or higher
- tkinter (usually included with Python, required only for the GUI)

### Installation

1. Clone the repository:
```bash
git clone https://github.com/keyenhuang/prefix-file-sort.git
cd prefix-file-sort
```

2. Install the package and dependencies:
```bash
pip install -e .
# Optional: install drag & drop support
pip install -r requirements.txt
```

3. Run the application:
```bash
prefix-file-sort
# Open a specific folder directly in the GUI:
prefix-file-sort /path/to/folder
# Or run directly from source:
PYTHONPATH=src python -m prefix_file_sort
```

## 📖 Usage

### GUI Usage

1. Click **Browse** (or press `Ctrl+O`, drag & drop, or paste a path and press Enter) to select a folder
2. Set the **Default Suffix** for created folders (e.g., ` - series`, ` - episodes`; leading spaces are preserved) and optionally a custom **Delimiter** (default: `-`)
3. Optionally, set a **File Filter** to only process specific file types
4. Click **Preview Groups** (`F5` or `Ctrl+P`) to inspect planned folders, total size, and any conflicts
5. Click **Execute Move** to perform the file grouping (click **Cancel** anytime to stop safely after flushing logs)
6. Use **Open Folder** to open the source folder in your system file manager, or **Export Log** to choose where to save the full audit log

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+O` | Browse for source folder |
| `F5` / `Ctrl+P` | Preview groups |
| `Ctrl+,` | Open Settings |
| `Esc` | Close Settings dialog |

### CLI Usage

The CLI is completely headless (no `tkinter` or `customtkinter` required) and works via `prefix-file-sort`, `prefix-file-sort-cli`, or `python -m prefix_file_sort`:

```bash
# Show version
prefix-file-sort --version

# Preview grouping (text or JSON)
prefix-file-sort preview /path/to/folder --suffix " - episodes"
prefix-file-sort preview /path/to/folder --suffix " - episodes" --json

# Dry run without moving files
prefix-file-sort run /path/to/folder --suffix " - episodes" --dry-run

# Move files with custom delimiter, filter, sort mode, conflict policy, and Chinese output
prefix-file-sort run /path/to/folder \
  --delimiter "_" \
  --filter ".mp4, .mkv" \
  --sort natural \
  --conflict auto-rename \
  --lang zh

# Use numbered custom mappings
prefix-file-sort run /path/to/folder --numbered \
  --custom-name "01=Season 01" \
  --custom-name "OP=Opening"

# Undo the last batch
prefix-file-sort undo /path/to/folder
```

### Example

Given files in a folder:
```
01-S01E01.mkv
01-S01E02.mkv
02-S02E01.mkv
02-S02E02.mkv
03-S03E01.mkv
```

After running with suffix ` - episodes`:
```
├── 01 - episodes/
│   ├── 01-S01E01.mkv
│   └── 01-S01E02.mkv
├── 02 - episodes/
│   ├── 02-S02E01.mkv
│   └── 02-S02E02.mkv
└── 03 - episodes/
    └── 03-S03E01.mkv
```

### Numbered Custom Mode

Enable **Numbered Custom Mode** and provide either explicit `prefix=Name` mappings or one folder name per line (0-indexed):
```
01=Season 01
02=Season 02
OP=Opening
```

Plain lines without `=` automatically receive a clean separator (e.g., line 0 `"First Season"` → `00 - First Season`). Pre-spaced entries (e.g., `" - First"`) are kept as-is.

### Conflict Policies

| Policy | Behavior |
|--------|----------|
| **Skip** | Skip files that would cause conflicts (default) |
| **Overwrite** | Replace existing files with the same name |
| **Auto-Rename** | Rename new files to avoid conflicts (e.g., `file (1).txt`) |

### Sort Modes

Choose how groups are ordered via the **Sort by** dropdown (in Robustness Settings) or `--sort`:

| Mode | Behavior |
|------|----------|
| **Name (A-Z)** | Case-insensitive alphabetical by prefix (default) |
| **Natural order** | Numeric-aware ordering: `2` before `10` |
| **Newest first** / **Oldest first** | By the newest/oldest file's modification time in each group |
| **Largest first** / **Smallest first** | By total file size of each group |

## 🔧 Configuration

### File Filter Syntax

Separate multiple extensions with `,`, `;`, `，`, or `、`. Leading dots and `*` are optional:
- `.mp4` / `*.mp4` - Only process MP4 files
- `.jpg, .png, .gif` - Process image files
- `docx; pdf` - Process document files
- Leave empty - Process all files

### Case Sensitivity

Enable **Prefix Case Sensitive** to treat `Episode` and `episode` as different prefixes.

## 🛠️ Development

### Running from Source

```bash
# Install dependencies
pip install -r requirements.txt

# Run the GUI application
PYTHONPATH=src python -m prefix_file_sort

# Run the headless CLI
PYTHONPATH=src python -m prefix_file_sort preview /path/to/folder
```

### Testing & Linting

```bash
# Run the test suite (headless, no GUI required)
python run_tests.py

# Lint with ruff
pip install ruff
ruff check .
```

### Project Structure

```
prefix-file-sort/
├── src/prefix_file_sort/
│   ├── __init__.py        # Package metadata & version (2.0.0)
│   ├── __main__.py        # Unified GUI/CLI entry point
│   ├── cli.py             # Headless CLI (stdlib-only)
│   ├── main.py            # GUI application (CustomTkinter)
│   ├── core.py            # Core grouping/move/undo logic (tkinter-free, unit-tested)
│   ├── i18n.py            # Internationalization (English / 中文)
│   └── themes.py          # Light / dark theme color definitions (headless-safe)
├── tests/                 # Unit & integration tests (core, i18n, CLI, themes)
├── run_tests.py           # Test runner
├── prefix_file_sort.spec  # PyInstaller spec for building a Windows .exe
├── build.bat              # Windows build helper
├── requirements.txt       # Python dependencies
├── pyproject.toml         # Project metadata & ruff lint config
├── .github/               # CI workflows & issue/PR templates
├── README.md              # This file
├── LICENSE                # MIT License
├── CONTRIBUTING.md        # Contribution guidelines
├── CODE_OF_CONDUCT.md     # Community code of conduct
├── SECURITY.md            # Vulnerability reporting policy
└── CHANGELOG.md           # Version history
```

## 📝 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🤝 Contributing

Contributions are welcome! Please read our [Contributing Guide](CONTRIBUTING.md) for details on how to submit pull requests. By participating, you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md).

## 🔒 Security

Found a vulnerability? Please see [SECURITY.md](SECURITY.md) for private reporting instructions — do not open a public issue.

## 📜 Changelog

See [CHANGELOG.md](CHANGELOG.md) for version history.

## 👤 Author

**Keyen Huang**  
- GitHub: [@keyenhuang](https://github.com/keyenhuang)

## 🙏 Acknowledgments

- Built with [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) and Python's tkinter library
- Drag & drop support via [tkinterdnd2](https://pypi.org/project/tkinterdnd2/)
