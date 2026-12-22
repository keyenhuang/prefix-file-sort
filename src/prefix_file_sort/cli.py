"""Headless command-line interface for prefix-file-sort."""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from prefix_file_sort import __version__
from prefix_file_sort.core import FileGrouper, SORT_MODE_CODES, format_file_size
from prefix_file_sort.i18n import I18n

_CONFLICT_MAP: Dict[str, str] = {
    "skip": "Skip",
    "overwrite": "Overwrite",
    "auto-rename": "Auto-Rename",
}


def _add_grouping_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("folder", help="Source folder containing files to organize")
    parser.add_argument("--suffix", default="", help="Folder name suffix (e.g. ' - episodes')")
    parser.add_argument("--delimiter", default="-", help="Prefix delimiter (default: '-')")
    parser.add_argument("--filter", dest="filter_text", default="", help="Comma-separated extensions (e.g. '.mp4,.mkv')")
    parser.add_argument("--sort", dest="sort_mode", choices=SORT_MODE_CODES, default="name", help="Group sort order")
    parser.add_argument("-i", "--case-insensitive", action="store_true", help="Group prefixes case-insensitively")
    parser.add_argument("--numbered", action="store_true", help="Enable numbered custom folder naming mode")
    parser.add_argument(
        "--custom-name",
        dest="custom_names",
        action="append",
        default=[],
        help="Custom folder name or 'prefix=Name' mapping (repeatable)",
    )
    parser.add_argument(
        "--custom-names-file",
        dest="custom_names_file",
        default=None,
        help="Path to a UTF-8 text file with custom folder names (one per line)",
    )
    parser.add_argument("--lang", choices=("en", "zh"), default="en", help="Output language (default: en)")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prefix-file-sort",
        description="Organize files into folders based on filename prefixes.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"prefix-file-sort {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_preview = subparsers.add_parser("preview", help="Preview grouping results without moving files")
    _add_grouping_args(p_preview)
    p_preview.add_argument("--json", action="store_true", help="Output preview as JSON")

    p_run = subparsers.add_parser("run", help="Group and move files into folders")
    _add_grouping_args(p_run)
    p_run.add_argument(
        "--conflict",
        choices=tuple(_CONFLICT_MAP.keys()),
        default="skip",
        help="Conflict handling policy (default: skip)",
    )
    p_run.add_argument("-n", "--dry-run", action="store_true", help="Show planned grouping without moving files")
    p_run.add_argument("--json", action="store_true", help="Output summary as JSON")
    p_run.add_argument("-q", "--quiet", action="store_true", help="Suppress per-file log messages")

    p_undo = subparsers.add_parser("undo", help="Undo the last batch of file moves")
    p_undo.add_argument("folder", help="Source folder containing move_log.json")
    p_undo.add_argument("-q", "--quiet", action="store_true", help="Suppress per-file log messages")
    p_undo.add_argument("--lang", choices=("en", "zh"), default="en", help="Output language (default: en)")

    return parser


def _load_custom_names(args: argparse.Namespace) -> List[str]:
    names: List[str] = []
    if args.custom_names_file:
        file_path = Path(args.custom_names_file)
        text = file_path.read_text(encoding="utf-8")
        names.extend(line for line in text.splitlines() if line.strip())
    if args.custom_names:
        names.extend(args.custom_names)
    return names


def _validate_folder(folder_arg: str, i18n: I18n) -> Optional[Path]:
    folder = Path(folder_arg)
    if not folder.exists() or not folder.is_dir():
        print(f"[ERROR] {i18n('error_folder_not_exist')} ({folder_arg})", file=sys.stderr)
        return None
    return folder.resolve()


def _print_preview(
    grouper: FileGrouper,
    groups: Dict[str, List[Path]],
    i18n: I18n,
    as_json: bool,
    conflict_policy: str = "Skip",
) -> None:
    total_files = sum(len(files) for files in groups.values())
    total_size = FileGrouper.calculate_total_size(groups)
    conflicts = grouper.count_conflicts(groups)

    if as_json:
        payload = {
            "groups": {name: [p.name for p in files] for name, files in groups.items()},
            "group_count": len(groups),
            "file_count": total_files,
            "total_size_bytes": total_size,
            "total_size": format_file_size(total_size),
            "conflicts": conflicts,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    print(
        i18n(
            "success_found_with_size",
            groups=len(groups),
            files=total_files,
            size=format_file_size(total_size),
        )
    )
    if conflicts > 0:
        policy_key = {
            "Skip": "conflict_skip",
            "Overwrite": "conflict_overwrite",
            "Auto-Rename": "conflict_auto_rename",
        }.get(conflict_policy, "conflict_skip")
        print(i18n("warn_preview_conflicts", count=conflicts, policy=i18n(policy_key)))

    for folder_name, files in groups.items():
        print(f"\n→ {i18n('target_folder', name=folder_name, count=len(files))}")
        for f in files:
            print(i18n("file_entry", name=f.name))


def main(argv: Optional[List[str]] = None) -> int:
    """Run the headless CLI and return a process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    i18n = I18n(args.lang)

    folder = _validate_folder(args.folder, i18n)
    if folder is None:
        return 1

    grouper = FileGrouper(folder)

    if args.command == "undo":
        log_cb = None if args.quiet else (lambda msg, lvl: print(f"[{lvl}] {msg}"))
        undone, remaining = grouper.undo_last_move(log_callback=log_cb, translate_func=i18n)
        if not args.quiet:
            print(i18n("success_undo_summary", count=undone, remaining=remaining))
        return 0

    try:
        custom_names = _load_custom_names(args)
    except OSError as exc:
        print(f"[ERROR] Failed to read custom names file: {exc}", file=sys.stderr)
        return 1

    case_sensitive = not args.case_insensitive
    groups = grouper.preview_groups(
        args.filter_text,
        args.suffix,
        args.numbered,
        custom_names,
        case_sensitive,
        sort_mode=args.sort_mode,
        delimiter=args.delimiter,
    )

    if args.command == "preview":
        _print_preview(grouper, groups, i18n, as_json=args.json)
        return 0

    # args.command == "run"
    conflict_policy = _CONFLICT_MAP[args.conflict]
    if args.dry_run:
        _print_preview(grouper, groups, i18n, as_json=args.json, conflict_policy=conflict_policy)
        return 0

    log_cb = None if (args.quiet or args.json) else (lambda msg, lvl: print(f"[{lvl}] {msg}"))
    moved, skipped, renamed, errors = grouper.execute_move(
        args.filter_text,
        args.suffix,
        args.numbered,
        custom_names,
        case_sensitive,
        conflict_policy,
        sort_mode=args.sort_mode,
        log_callback=log_cb,
        delimiter=args.delimiter,
        translate_func=i18n,
        groups=groups,
    )

    if args.json:
        print(
            json.dumps(
                {
                    "moved": moved,
                    "skipped": skipped,
                    "renamed": renamed,
                    "errors": errors,
                },
                indent=2,
            )
        )
    elif not args.quiet:
        print(i18n("success_summary", moved=moved, renamed=renamed, skipped=skipped, errors=errors))

    return 1 if errors > 0 else 0


def cli_entry() -> None:
    """Console script entry point for ``prefix-file-sort-cli``."""
    sys.exit(main())


if __name__ == "__main__":
    cli_entry()
