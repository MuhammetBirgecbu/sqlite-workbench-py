"""Build a standalone desktop version of SQLite Workbench with PyInstaller.

Usage (from the project root, with the dev requirements installed)::

    python scripts/build_exe.py

The build uses ``--onedir`` (a folder with the executable and its libraries)
and ``--noupx`` (no executable compression). Both choices make antivirus
false positives much less likely than a compressed single-file build.

Every build goes into a new folder, e.g. ``dist/SQLiteWorkbench-0.1.0``,
then ``dist/SQLiteWorkbench-0.1.0_2`` and so on: earlier builds are never
overwritten.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
APP_NAME = "SQLiteWorkbench"


def next_output_dir(base: Path) -> Path:
    """Return ``base`` or the first ``base_N`` that does not exist yet."""
    if not base.exists():
        return base
    number = 2
    while base.with_name(f"{base.name}_{number}").exists():
        number += 1
    return base.with_name(f"{base.name}_{number}")


def windows_build_path() -> str:
    """Keep unrelated PATH entries (e.g. Poppler's ICU DLL) out of Qt's bundle."""
    windows = Path(os.environ["SystemRoot"])
    paths = [Path(sys.executable).parent, Path(sys.base_prefix),
             Path(sys.base_prefix) / "DLLs", windows / "System32", windows]
    return os.pathsep.join(map(str, paths))


def pyinstaller_args(output: Path, work: Path) -> list[str]:
    """Return the PyInstaller command-line arguments for building SQLite Workbench."""
    resources = SRC / "sqlite_workbench" / "resources"
    separator = os.pathsep  # ";" on Windows, ":" elsewhere
    return [
        str(SRC / "sqlite_workbench" / "__main__.py"),
        "--name", APP_NAME,
        "--onedir",
        "--noupx",
        "--windowed",
        "--copy-metadata", "keyring",
        "--exclude-module", "keyring.testing",
        "--collect-submodules", "google_auth_oauthlib",
        "--copy-metadata", "google-auth",
        "--copy-metadata", "google-auth-oauthlib",
        *(["--collect-submodules", "win32ctypes"] if os.name == "nt" else []),
        "--icon", str(resources / "workbench.ico"),
        "--noconfirm",
        "--clean",
        "--paths", str(SRC),
        "--add-data", f"{resources}{separator}sqlite_workbench/resources",
        "--distpath", str(output),
        "--workpath", str(work),
        "--specpath", str(work),
        # Remote SQL drivers, SQLCipher, and OS keyring backends.
        "--collect-binaries", "psycopg_binary",
        "--hidden-import", "psycopg_binary",
        "--collect-binaries", "sqlcipher3",
        "--hidden-import", "sqlcipher3.dbapi2",
        "--collect-submodules", "keyring.backends",
        "--hidden-import", "win32ctypes.core",
        # Only the Qt parts we use; keeps the folder smaller.
        "--exclude-module", "tkinter",
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.Qt3DCore",
    ]


def main() -> int:
    """Run PyInstaller and print where the application was written."""
    if os.name == "nt":
        os.environ["PATH"] = windows_build_path()
    try:
        import PyInstaller.__main__ as pyinstaller
    except ImportError:
        print("PyInstaller is not installed. Run: pip install -e .[dev]")
        return 1
    sys.path.insert(0, str(SRC))
    from sqlite_workbench import __version__

    output = next_output_dir(ROOT / "dist" / f"{APP_NAME}-{__version__}")
    work = ROOT / "build" / "pyinstaller"
    pyinstaller.run(pyinstaller_args(output, work))
    executable = output / APP_NAME / (APP_NAME + (".exe" if os.name == "nt" else ""))
    print(f"\nBuild finished: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
