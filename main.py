"""Entry point for BUFF Lens — CS2 Vanilla Series Monitor & 3-Month Floor Forecast."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import traceback


def _ensure_project_on_path() -> None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base_dir = Path(getattr(sys, "_MEIPASS"))
    else:
        base_dir = Path(__file__).resolve().parent
    base_str = str(base_dir)
    if base_str not in sys.path:
        sys.path.insert(0, base_str)


def main(argv: list[str] | None = None) -> int:
    _ensure_project_on_path()
    args = list(sys.argv[1:] if argv is None else argv)
    use_classic_tk = "--classic-tk" in args

    try:
        if use_classic_tk:
            from src.app import run_app

            run_app(auto_start_refresh=True)
        else:
            from src.webview_app import run_webview_app

            run_webview_app(debug=("--debug" in args))
        return 0
    except Exception:
        err_text = traceback.format_exc()
        try:
            import tkinter as tk
            from tkinter import messagebox

            tmp_root = tk.Tk()
            tmp_root.withdraw()
            messagebox.showerror("启动失败 - BUFF Lens", f"程序启动时发生异常：\n\n{err_text}")
            tmp_root.destroy()
        except Exception:
            if sys.stderr is not None:
                sys.stderr.write(err_text + os.linesep)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
