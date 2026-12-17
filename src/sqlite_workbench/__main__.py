"""Allow running the application with ``python -m sqlite_workbench``."""

from sqlite_workbench.app import main

if __name__ == "__main__":
    raise SystemExit(main())
