"""PyInstaller build script for packaging CS2 BUFF Vanilla Monitor into a standalone Windows .exe."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

EXE_NAME = "CS2_BUFF_Predictor"


def build() -> int:
    project_root = Path(__file__).resolve().parent
    entry_script = project_root / "main.py"
    dist_dir = project_root / "dist"
    build_dir = project_root / "build"
    knives_json = project_root / "src" / "data" / "knives_cn.json"
    if not knives_json.exists():
        raise FileNotFoundError(f"Required catalog data missing: {knives_json}")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        EXE_NAME,
        "--paths",
        str(project_root),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        "--specpath",
        str(project_root),
        "--add-data",
        f"{knives_json}{os.pathsep}src/data",
        "--hidden-import",
        "matplotlib.backends.backend_tkagg",
        "--hidden-import",
        "tkinter",
        "--hidden-import",
        "tkinter.ttk",
        "--hidden-import",
        "sqlite3",
        "--hidden-import",
        "src.app",
        "--hidden-import",
        "src.charts",
        "--hidden-import",
        "src.buff_client",
        "--hidden-import",
        "src.predictor",
        "--hidden-import",
        "src.rental_analyzer",
        "--hidden-import",
        "src.storage",
        "--hidden-import",
        "src.vanilla_catalog",
        "--hidden-import",
        "src.models",
        "--exclude-module",
        "scipy",
        "--exclude-module",
        "pandas",
        "--exclude-module",
        "statsmodels",
        "--exclude-module",
        "sklearn",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "IPython",
        str(entry_script),
    ]

    print("Running PyInstaller:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(project_root))
    if proc.returncode == 0:
        exe_path = dist_dir / f"{EXE_NAME}.exe"
        print(f"Build succeeded: {exe_path}")
    else:
        print(f"Build failed with exit code {proc.returncode}", file=sys.stderr)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(build())
