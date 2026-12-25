"""ForgePOS application entry point.

Run from the project root with::

    python main.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _report_startup_error(error: BaseException) -> None:
    """Show a friendly startup error instead of a silent crash."""
    traceback.print_exc()
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "ForgePOS — Startup Error",
            "ForgePOS could not start.\n\n"
            f"{type(error).__name__}: {error}",
        )
        root.destroy()
    except Exception:  # pragma: no cover - last-resort reporting only
        pass


def main() -> int:
    try:
        from forgepos.app import ForgePOSApp
    except Exception as error:  # pragma: no cover - import-time failure
        _report_startup_error(error)
        return 1

    try:
        app = ForgePOSApp()
    except Exception as error:
        _report_startup_error(error)
        return 1

    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
