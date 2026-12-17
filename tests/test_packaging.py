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
