"""Entry point for ``python -m prefix_file_sort`` and ``prefix-file-sort``."""

import os
import sys
from typing import List, Optional


def main(argv: Optional[List[str]] = None) -> None:
    """Launch the GUI with no args (or a single folder path), otherwise run the CLI."""
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        from prefix_file_sort.main import main as gui_main

        gui_main()
    elif len(args) == 1 and not args[0].startswith("-") and os.path.isdir(args[0]):
        from prefix_file_sort.main import main as gui_main

        gui_main(initial_folder=args[0])
    else:
        from prefix_file_sort.cli import main as cli_main

        sys.exit(cli_main(args))


if __name__ == "__main__":
    main()
