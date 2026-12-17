# SQLite Workbench

A desktop database browser for SQLite, written entirely in Python with
**PySide6** (Qt), the standard library's **sqlite3** module and **matplotlib**.
It is modelled on the well-known *DB Browser for SQLite* and was built as a
team project for a university **Python Programming** course.

You can create, design, browse and edit SQLite database files without writing
SQL, and run your own SQL when you want to.

---

## Features

The table compares SQLite Workbench with the original application.

| Area | Feature | Status |
|---|---|---|
| **Main window** | Menu bar, toolbar, status bar, 4 main tabs, dockable panels | ✅ |
| | Write Changes (Ctrl+S) / Revert Changes: all edits stay in a transaction until written | ✅ |
| | Open read-only, recent files, drag & drop of `.db` / `.csv` / `.sql` files | ✅ |
| | Unsaved-changes prompt when closing or opening another file | ✅ |
| | Project files (database + SQL tabs) | ✅ (own JSON format `.swproj`) |
| **Database Structure** | Tree of tables, indices, views, triggers with columns, types and CREATE statements | ✅ |
| | Context menu: browse, create/modify/delete table, create index, copy CREATE statement, export | ✅ |
| **Browse Data** | Table/view selector, editable grid, NULL display | ✅ |
| | Per-column filter row (`text`, `=x`, `<>x`, `>5`, `1~9`, `NULL`, ...) and click-to-sort | ✅ |
| | Add / delete / duplicate rows, set NULL, copy cells | ✅ |
| | Lazy loading for large tables, "Go to row", record count | ✅ |
| **Edit Pragmas** | foreign_keys, journal_mode, synchronous, auto_vacuum, user_version, page_size and more | ✅ |
| **Execute SQL** | Multiple editor tabs, syntax highlighting, line numbers | ✅ |
| | Autocompletion of keywords, functions, table and column names (Ctrl+Space) | ✅ |
| | Execute all / selection (Ctrl+Return, F5, Ctrl+R), execute current statement (Shift+F5) | ✅ |
| | Results grid, message panel with rows affected and execution time, error highlighting | ✅ |
| | Open / save `.sql` files | ✅ |
| **Create / Modify Table** | Name, type, NN, PK, AI, U, default, check, collation, foreign key, live SQL preview | ✅ |
| | Modify keeps the data (SQLite's safe rebuild procedure, foreign keys checked) | ✅ |
| **Create Index** | Columns with sort order, unique, partial index clause | ✅ |
| **Docks** | Edit Cell: text, hex, image preview, JSON pretty view, import/export file, set NULL | ✅ |
| | DB Schema (drag names into the SQL editor), SQL Log (user vs. application) | ✅ |
| | Plot (matplotlib): X/Y columns, line, scatter or bar, save as PNG/SVG/PDF | ✅ |
| **Import / Export** | Import CSV (preview, separator, quote, encoding, header) and SQL files | ✅ |
| | Export CSV, JSON and SQL dump (whole database or selected tables) | ✅ |
| **Tools** | Compact Database (VACUUM), Integrity Check, Quick Check, Foreign-Key Check, Optimize | ✅ |
| **Extras** | Preferences: light/dark theme, font sizes, NULL text, default directory | ✅ |
| *Not included* | Encrypted databases (SQLCipher), attaching extra databases, remote/cloud features, extensions loading, translations | ❌ |

## Screenshots

> Screenshots will be added here.

| Database Structure | Browse Data |
|---|---|
| *(screenshot placeholder)* | *(screenshot placeholder)* |

| Execute SQL + Plot | Modify Table |
|---|---|
| *(screenshot placeholder)* | *(screenshot placeholder)* |

Put image files in `docs/screenshots/` and link them, e.g.
`![Browse Data](docs/screenshots/browse.png)`.

## Installation

Requires **Python 3.10 or newer**.

### With pip

Once the package is published on PyPI:

```bash
pip install sqlite-workbench-py
sqlite-workbench
```

### From source

```bash
git clone https://github.com/MuhammetBirgecbu/sqlite-workbench-py.git
cd sqlite-workbench-py
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e .[dev]
sqlite-workbench
```

You can also start it with `python -m sqlite_workbench`, and pass a database
file to open it directly: `sqlite-workbench examples/bookstore.db`.

### Standalone executable (no Python needed)

```bash
pip install -e .[dev]
python scripts/build_exe.py
```

The application is written to a new folder such as
`dist/SQLiteWorkbench-0.1.0/SQLiteWorkbench/`. Earlier builds are not
overwritten. The build uses PyInstaller's `--onedir` and `--noupx` options,
which avoid most antivirus false positives.

## Usage

1. **Open** a database with *File > Open Database* (Ctrl+O), or drop a file on the
   window. Try the demo database `examples/bookstore.db`.
2. Look at the tables in **Database Structure**. Double-click a table to browse it.
3. Edit cells in **Browse Data**. Type in the boxes under the column titles to filter.
4. Run queries in **Execute SQL** with Ctrl+Return (all) or Shift+F5 (current statement).
5. Changes are kept in a transaction: **Write Changes** (Ctrl+S) saves them,
   **Revert Changes** throws them away.

To rebuild the demo database: `python examples/create_sample_db.py`.

### Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+Shift+O | New / Open / Open read-only database |
| Ctrl+S | Write Changes |
| Ctrl+W | Close Database |
| Ctrl+Q | Exit |
| Alt+1 … Alt+4 | Switch between the four tabs |
| Ctrl+Return, F5, Ctrl+R | Execute all / selected SQL |
| Shift+F5 | Execute current statement |
| Ctrl+T | New SQL tab |
| Ctrl+Space | Autocompletion in the SQL editor |
| Ctrl+G | Go to row |
| Ctrl+C / Delete | Copy cells / set cells to NULL (Browse Data) |
| Ctrl+, | Preferences |
| Alt+0 | Reset window layout |

## Project structure

```
sqlite-workbench-py/
├── src/sqlite_workbench/
│   ├── app.py                  # QApplication start-up, entry point
│   ├── core/                   # database layer, no Qt imports
│   │   ├── database.py         # connection, read-only mode, transactions (write/revert)
│   │   ├── schema.py           # tables, views, indexes, triggers, columns, foreign keys
│   │   ├── executor.py         # runs user SQL statement by statement, timing
│   │   ├── table_builder.py    # CREATE TABLE/INDEX, parsing, safe table rebuild
│   │   ├── pragmas.py          # PRAGMA definitions, read/write
│   │   ├── filters.py          # filter-row syntax -> SQL WHERE
│   │   ├── importers.py        # CSV and SQL import
│   │   ├── exporters.py        # CSV, JSON and SQL dump export
│   │   ├── tools.py            # VACUUM, integrity checks, optimize
│   │   └── sqlutils.py         # quoting, tokenizer, statement splitter
│   ├── models/                 # Qt table models (lazy loading)
│   ├── ui/                     # main window, tabs/, dialogs/, docks/, widgets
│   ├── utils/                  # settings, highlighter, themes, project files
│   └── resources/              # light.qss, dark.qss
├── tests/                      # pytest tests (core layer + offscreen UI tests)
├── examples/                   # bookstore.db demo database and its generator
├── scripts/build_exe.py        # PyInstaller build
├── pyproject.toml
└── requirements.txt
```

The **core** package knows nothing about Qt. It can be tested on its own and
could be reused by a command-line tool. The **ui** package only talks to the
database through the core package.

## Running the tests

```bash
pip install -e .[dev]
pytest
```

The UI tests use Qt's `offscreen` platform, so they also run without a screen.

## Team members

| Name | Student number | Role |
|---|---|---|
| *Member 1* | *-* | *-* |
| *Member 2* | *-* | *-* |
| *Member 3* | *-* | *-* |
| *Member 4* | *-* | *-* |

## License

Released under the [MIT License](LICENSE).
