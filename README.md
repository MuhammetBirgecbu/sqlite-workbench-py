# SQLite Workbench

A desktop database browser for SQLite, written entirely in Python with PySide6.
It is modelled on the well-known *DB Browser for SQLite* and is being built as a
team project for a university Python Programming course.

> Work in progress: the full feature list, screenshots and usage guide are added
> as the milestones are completed.

## Installation (from source)

```bash
git clone https://github.com/MuhammetBirgecbu/sqlite-workbench-py.git
cd sqlite-workbench-py
python -m venv .venv
.venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -e .[dev]
sqlite-workbench
```

## License

MIT, see [LICENSE](LICENSE).
