"""The Windows build must not collect DLLs from arbitrary tools on PATH."""

import os
from pathlib import Path
from runpy import run_path
import sys


def test_windows_build_path(monkeypatch, tmp_path):
    build = run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build_exe.py"))
    windows = tmp_path / "Windows"
    foreign = tmp_path / "Poppler" / "bin"
    monkeypatch.setenv("SystemRoot", str(windows))
    monkeypatch.setenv("PATH", str(foreign))
    paths = set(map(Path, build["windows_build_path"]().split(os.pathsep)))
    assert foreign not in paths
    assert {windows / "System32", windows, Path(sys.executable).parent} <= paths


def test_pyinstaller_args_include_remote_drivers_and_keyring(tmp_path):
    build = run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build_exe.py"))
    args = build["pyinstaller_args"](tmp_path / "dist", tmp_path / "work")
    joined = " ".join(args)
    assert "--collect-binaries psycopg_binary" in joined
    assert "--hidden-import psycopg_binary" in joined
    assert "--collect-binaries sqlcipher3" in joined
    assert "--hidden-import sqlcipher3.dbapi2" in joined
    assert "--collect-submodules keyring.backends" in joined
    assert "--hidden-import win32ctypes.core" in joined
    assert "sqlite_workbench/resources" in joined
