"""Start the report hook of the board version in use.

The board installer copies this file into the board folder as desk_report_hook.py.
Settings point at that copy, so they stay valid when old versions are removed.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

STATE = Path(__file__).resolve().parent / "board-install.json"


def main() -> int:
    args = sys.argv[1:]
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        tool = Path(state["releases"]) / f"board-{state['current'][:12]}" / "tools" / "desk_report_hook.py"
        if not tool.is_file():
            raise FileNotFoundError(tool.name)
    except (OSError, ValueError, KeyError, TypeError):
        # Without a usable board, the notification that was there before must still run.
        if "--previous-notify" in args:
            at = args.index("--previous-notify")
            try:
                previous = json.loads(args[at + 1])
                if previous:
                    subprocess.run([*previous, *args[at + 2:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, check=False)
            except (OSError, ValueError, IndexError, TypeError):
                pass
        return 0
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.execv(sys.executable, [sys.executable, "-B", str(tool), *args])


if __name__ == "__main__":
    raise SystemExit(main())
