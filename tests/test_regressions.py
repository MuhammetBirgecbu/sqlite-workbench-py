"""Data integrity cases reproduced during the demo review."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox
from PySide6.QtCore import QSettings, Qt
from sqlite_workbench.core.database import DatabaseError
from sqlite_workbench.core.executor import execute_script, execute_statement
from sqlite_workbench.core.exporters import export_sql, iter_sql_dump
from sqlite_workbench.core.importers import CsvOptions, import_csv, import_sql_file
from sqlite_workbench.core.pragmas import write_pragma
from sqlite_workbench.core.sqlutils import split_statements
from sqlite_workbench.core.table_builder import alter_table, load_table_def, ColumnDef
from sqlite_workbench.models.table_model import TableModel
from sqlite_workbench.ui.dialogs.record_dialog import RecordDialog
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.utils.settings import Settings


def test_reordered_csv(db, tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text("age,id,name\n28,4,Deniz\n")
    import_csv(db, path, "people", CsvOptions())
    assert db.query("SELECT * FROM people WHERE id=4") == [(4, "Deniz", 28)]


def test_unmatched_csv(db, tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text("age,id,city\n28,4,Izmir\n")
    with pytest.raises(DatabaseError):
        import_csv(db, path, "people", CsvOptions())
    assert not db.has_unsaved_changes


def test_composite_key(db):
    db.execute("CREATE TABLE t(a,b,v,PRIMARY KEY(a,b)) WITHOUT ROWID")
    db.execute("INSERT INTO t VALUES(1,2,3),(5,3,2)")
    model = TableModel(db)
    model.set_table("t")
    assert model.set_value(1, 0, 1)
    assert model.set_value(1, 2, 99)
    assert db.query("SELECT * FROM t ORDER BY b") == [(1,2,3),(1,3,99)]
    assert model.delete_rows([1])
    assert db.query("SELECT b FROM t") == [(2,)]


@pytest.mark.parametrize("end", ["COMMIT", "END", "ROLLBACK"])
def test_restore_after_sql(db, end):
    db.disable_foreign_keys_until_commit()
    db.execute("INSERT INTO people(name) VALUES('test')")
    db.execute(end)
    assert db.query_value("PRAGMA foreign_keys") == 1


@pytest.mark.parametrize("raw", [False, True])
def test_recheck_before_commit(file_db, raw):
    table = load_table_def(file_db, "authors")
    table.columns.append(ColumnDef("notes", "TEXT"))
    alter_table(file_db, "authors", table)
    file_db.execute("INSERT INTO books(title,author_id) VALUES('test',9999)")
    with pytest.raises(DatabaseError):
        file_db.execute("COMMIT") if raw else file_db.commit()
    file_db.rollback()
    assert file_db.query_value("PRAGMA foreign_keys") == 1


def test_failed_rebuild(db):
    table = load_table_def(db, "people")
    table.column("age").not_null = True
    with pytest.raises(DatabaseError):
        alter_table(db, "people", table)
    assert not db.has_unsaved_changes
    assert db.query_value("PRAGMA foreign_keys") == 1


def test_rename_parent(file_db):
    table = load_table_def(file_db, "authors")
    table.name = "writers"
    alter_table(file_db, "authors", table)
    assert file_db.query_value("SELECT count(*) FROM book_details") == 14
    assert file_db.query("PRAGMA foreign_key_list(books)")[0][2] == "writers"


def test_keyword_dependents(db):
    db.execute('CREATE TABLE t(id, "index", "end")')
    db.execute("CREATE INDEX ix ON t(id)")
    db.execute("CREATE TRIGGER tg AFTER INSERT ON t BEGIN SELECT 1; END")
    db.commit()
    table = load_table_def(db, "t")
    table.columns.append(ColumnDef("note", "TEXT"))
    alter_table(db, "t", table)
    assert db.query_value("SELECT count(*) FROM sqlite_master WHERE name IN ('ix','tg')") == 2


def test_failed_dependency_is_atomic(db):
    db.execute("CREATE INDEX ix ON people(age)")
    db.commit()
    table = load_table_def(db, "people")
    table.columns.pop()
    with pytest.raises(DatabaseError):
        alter_table(db, "people", table)
    assert db.query_value("SELECT age FROM people INDEXED BY ix WHERE age=54") == 54


def test_dump_preamble(db, tmp_path):
    path = tmp_path / "pre.sql"
    path.write_text("PRAGMA foreign_keys=OFF; BEGIN; CREATE TABLE t(n); COMMIT;")
    assert import_sql_file(db, path) == 1
    db.rollback()
    assert db.query_value("PRAGMA foreign_keys") == 1


@pytest.mark.parametrize("via_editor", [True, False])
def test_restore_existing(file_db, tmp_path, via_editor):
    path = tmp_path / "backup.sql"
    export_sql(file_db, path)
    before = file_db.query("SELECT * FROM orders")
    if via_editor:
        assert all(r.ok for r in execute_script(file_db, path.read_text(encoding="utf-8")))
    else:
        import_sql_file(file_db, path)
        file_db.commit()
    assert file_db.query("SELECT * FROM orders") == before
    assert file_db.query_value("SELECT count(*) FROM book_details") == 14
    assert not file_db.query("PRAGMA foreign_key_check")


def test_keep_schema(file_db):
    script = "\n".join(iter_sql_dump(file_db, include_data=False, keep_old_schema=True))
    assert all(r.ok for r in execute_script(file_db, script))


def test_open_file_not_replaced(file_db):
    with pytest.raises(DatabaseError):
        file_db.create(file_db.path)
    assert file_db.query_value("SELECT count(*) FROM books") == 14


def test_fetch_error(db):
    assert "overflow" in next(execute_script(db, "SELECT 1 UNION ALL SELECT abs(-9223372036854775808)")).error


def test_result_cap(db):
    result = execute_statement(db, next(iter(split_statements("SELECT * FROM people"))), max_rows=2)
    assert result.truncated and len(result.rows) == 2


def test_sync(db):
    write_pragma(db, "synchronous", "NORMAL")
    assert db.query_value("PRAGMA synchronous") == 1
    assert not db.has_unsaved_changes


def test_no_phantom(db):
    with pytest.raises(DatabaseError):
        db.execute("INSERT INTO people DEFAULT VALUES")
    assert not db.has_unsaved_changes


def test_paged_writes(db):
    db.executemany("INSERT INTO people(name) VALUES(?)", [("x",)] * 3000)
    m = TableModel(db)
    m.set_table("people")
    m.insert_record({"name":"abc"})
    m.duplicate_row(0)
    assert m.rowCount() == m.CHUNK_SIZE and m.total_rows == 3005


@pytest.fixture
def win(file_db, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = file_db.path
    file_db.close()
    settings = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    settings.language = "en"  # Existing menu/SQL tests assert English text.
    w = MainWindow(settings)
    assert w.open_database(str(path))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2])))
    yield w
    w.ctx.db.close()
    w.deleteLater()
    app.processEvents()


def test_required_form(win):
    win.browse_table("books")
    form = RecordDialog(win.browse_tab.model)
    with pytest.raises(ValueError):
        form.values()
    form.fields["title"].setText("Demo")
    form.fields["author_id"].setCurrentIndex(1)
    form.accept()
    assert win.ctx.db.query("SELECT author_id,price FROM books WHERE title='Demo'") == [(1,0)]


def test_blob_import(win, tmp_path, monkeypatch):
    db = win.ctx.db
    db.execute("CREATE TABLE strictfile(data BLOB) STRICT")
    db.execute("INSERT INTO strictfile VALUES(NULL)")
    model = TableModel(db)
    model.set_table("strictfile")
    dock = win.edit_cell_dock
    dock.show_cell(model, model.index(0,0))
    path = tmp_path / "a.svg"
    path.write_bytes(b"<svg/>")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    dock.import_file()
    assert db.query_value("SELECT data FROM strictfile") == b"<svg/>"


def test_sql_errors(win):
    t = win.sql_tab
    ed = t.current_editor()
    ed.setPlainText("SELECT 1; SELECT * FROM missing; SELECT 3;")
    for _ in range(2):
        t.execute_all()
        assert "Total: 2 statement" in t.messages.toPlainText()
        assert len(ed.extraSelections()) == 2
    assert t.save_as_action.shortcuts()


def test_plot_and_export(win, tmp_path, monkeypatch):
    t = win.sql_tab
    win.tabs.setCurrentWidget(t)
    t.current_editor().setPlainText("SELECT month, revenue FROM sales_by_month")
    t.execute_all()
    p = win.plot_dock
    p.x_combo.setCurrentIndex(1)
    p.y_list.item(1).setCheckState(Qt.CheckState.Checked)
    win.tabs.setCurrentWidget(win.browse_tab)
    win.tabs.setCurrentWidget(t)
    assert p.x_combo.currentIndex() == 1 and p._checked_y() == [1]
    out = tmp_path / "r.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(out), "CSV"))
    t.export_results()
    assert len(out.read_text(encoding="utf-8-sig").splitlines()) == 13


def test_search(win):
    win.browse_table("books")
    win.browse_tab.search.setText("Animal Farm")
    assert win.browse_tab.model.total_rows == 1
    win.browse_tab.clear_filters()
    assert win.browse_tab.model.total_rows == 14


def test_diagram(win, tmp_path):
    from sqlite_workbench.ui.dialogs.diagram import Diagram
    d = Diagram(win.ctx)
    assert len(d.nodes) == 6 and len(d.edges) == 4
    edge = d.edges[0]
    original = edge.path()
    edge.child.moveBy(10, 15)
    assert edge.path() != original
    for ext in ("png", "svg", "pdf"):
        p = tmp_path / ("schema." + ext)
        d.export(p)
        assert p.stat().st_size > 500


def test_themes(win):
    for theme in ("light", "dark"):
        win.settings.theme = theme
        win.apply_settings()
        palette = win.palette()
        assert abs(palette.text().color().lightness() - palette.base().color().lightness()) > 130


def test_language(win, monkeypatch):
    from sqlite_workbench.utils import i18n
    monkeypatch.setattr(i18n, "_language", "tr")
    assert i18n.label("Browse Data") == "Verilere göz at"
    assert i18n.label("SELECT 1") == "SELECT 1"
    win.settings.language = "en"
    assert win.settings.language == "en"


def test_backup(db, tmp_path):
    from sqlite_workbench.core.database import Database
    target = tmp_path / "snapshot.db"
    db.backup(target)
    other = Database()
    other.open(target, read_only=True)
    assert other.query_value("SELECT count(*) FROM people") == 3
    other.close()
    with pytest.raises(DatabaseError):
        db.backup(target)
    db.execute("DELETE FROM people")
    with pytest.raises(DatabaseError):
        db.backup(tmp_path / "pending.db")


def test_bad_fk_dump(file_db, tmp_path):
    src = tmp_path / "orphan.sql"
    src.write_text("PRAGMA foreign_keys=OFF; INSERT INTO books(title,author_id) VALUES('oops',999);")
    with pytest.raises(DatabaseError):
        import_sql_file(file_db, src)
    assert not file_db.has_unsaved_changes


def test_storage(win, monkeypatch):
    tab = win.pragmas_tab
    tab.load()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    tab._editors["auto_vacuum"].setCurrentText("FULL")
    tab._editors["page_size"].setCurrentText("8192")
    tab.save()
    assert win.ctx.db.query_value("PRAGMA auto_vacuum") == 1
    assert win.ctx.db.query_value("PRAGMA page_size") == 8192


def test_index_menu(win, monkeypatch):
    from sqlite_workbench.ui.tabs import structure_tab
    tab = win.structure_tab
    tree = tab.tree
    item = tree.topLevelItem(1).child(0).child(0)
    tree.setCurrentItem(item)
    actions = []

    class Menu(QMenu):
        def exec(self, *args):
            actions.extend(a.text() for a in self.actions())

    monkeypatch.setattr(tree, "itemAt", lambda pos: item)
    monkeypatch.setattr(structure_tab, "QMenu", Menu)
    tab._show_menu(tree.visualItemRect(item).center())
    assert "Browse Table" not in actions and "&Delete Index..." in actions


def test_empty_filter_and_refresh(win, monkeypatch):
    from sqlite_workbench.ui.tabs import browse_tab
    from PySide6.QtGui import QAction
    tab = win.browse_tab
    win.browse_table("books")
    model = tab.model
    assert model.set_value(0,1,"")
    idx = model.index(0,1)

    class Menu(QMenu):
        def exec(self, *args):
            next(a for a in self.actions() if a.text()=="Use as Filter").trigger()

    monkeypatch.setattr(tab.view,"indexAt",lambda pos:idx)
    monkeypatch.setattr(browse_tab,"QMenu",Menu)
    tab._show_menu(tab.view.visualRect(idx).center())
    assert model.total_rows == 1 and model.raw_value(0,1) == ""
    assert any(a.shortcut().toString()=="F5" for a in tab.findChildren(QAction))


def test_csv_encoding(win):
    from sqlite_workbench.ui.dialogs.export_dialog import ExportDialog, FORMAT_CSV
    dialog = ExportDialog(win.ctx, FORMAT_CSV)
    for encoding in ("utf-8-sig","utf-8","cp1254"):
        dialog.encoding_combo.setCurrentText(encoding)
        assert dialog._csv_options().encoding == encoding


def test_plot_automatic_and_click(win):
    from PySide6.QtTest import QTest
    win.show()
    win.tabs.setCurrentWidget(win.sql_tab)
    win.show_plot()
    win.sql_tab.current_editor().setPlainText(
        "SELECT substr(month,6,2) AS Ay, revenue AS Gelir FROM sales_by_month ORDER BY month")
    win.sql_tab.execute_all()
    QApplication.processEvents()
    p = win.plot_dock
    assert p.x_combo.currentText() == "Ay" and p._checked_y() == [1]
    assert len(p.figure.axes[0].patches) == 12
    item = p.y_list.item(1)
    for expected in ([], [1]):
        QTest.mouseClick(p.y_list.viewport(), Qt.MouseButton.LeftButton,
                         pos=p.y_list.visualItemRect(item).center())
        assert p._checked_y() == expected
        assert bool(p.figure.axes) == bool(expected)
        assert p.hint.text()
    win.hide()


def test_plot_null_alignment_and_text(win):
    win.show()
    win.tabs.setCurrentWidget(win.sql_tab)
    win.show_plot()
    p = win.plot_dock
    win.sql_tab.result_model.set_result(["month","a","b"], [("Jan",2,None),("Feb",None,4)])
    p.y_list.item(2).setCheckState(Qt.CheckState.Checked)
    bars = p.figure.axes[0].patches
    assert len(bars) == 2 and bars[1].get_x() > 0.5
    win.sql_tab.result_model.set_result(["name","text"], [("Jan","missing")])
    p.y_list.item(1).setCheckState(Qt.CheckState.Checked)
    assert not p.figure.axes and not p.save_button.isEnabled() and p.hint.text()
    win.hide()


def test_theme_and_start_screen(win, tmp_path, monkeypatch):
    win.theme_combo.setCurrentIndex(1)
    assert win.settings.theme == "dark"
    win.change_theme("light")
    assert win.theme_combo.currentData() == "light" and win.settings.theme == "light"
    assert win.close_database()
    assert not win.structure_tab.start.isHidden()
    path = tmp_path / "new"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr(win, "create_table", lambda: None)
    win.structure_tab.buttons["new_db"].click()
    assert path.with_suffix(".db").exists()
    assert not win.structure_tab.buttons["create_table"].isHidden()
    win.ctx.db.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY)")
    win.ctx.refresh_schema()
    assert win.structure_tab.start.isHidden()
    win.ctx.db.commit()
    assert win.open_database(str(path.with_suffix(".db")))
    assert win.ctx.table_and_view_names() == ["demo"]


def test_plot_filtered_table(win):
    win.show()
    win.browse_table("sales_by_month")
    win.show_plot()
    p = win.plot_dock
    assert len(p.figure.axes[0].patches) == 12
    win.browse_tab.model.set_filter(0, win.browse_tab.model.raw_value(0, 0))
    assert len(p.figure.axes[0].patches) == 1
    win.hide()


def test_live_language_save_and_cancel(win, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox
    from sqlite_workbench.ui.dialogs.preferences_dialog import PreferencesDialog

    win.change_language("tr")
    win.tabs.setCurrentWidget(win.sql_tab)
    editor = win.sql_tab.current_editor()
    editor.setPlainText("SELECT 'Ayarlar' AS Tema")
    win.sql_tab.execute_all()
    win.ctx.db.execute("INSERT INTO authors(name) VALUES ('Koyu')")
    before = win.ctx.db.query_value("SELECT count(*) FROM authors")
    assert win.tabs.tabText(3) == "SQL çalıştır"

    def select(code, button):
        def choose():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, PreferencesDialog):
                return
            dialog.language.setCurrentIndex(dialog.language.findData(code))
            dialog.findChild(QDialogButtonBox).button(button).click()
        QTimer.singleShot(0, choose)
        win.show_preferences()

    select("en", QDialogButtonBox.StandardButton.Save)
    reloaded = Settings(QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat))
    assert reloaded.language == "en"
    assert win.language_combo.currentData() == "en"
    assert win.tabs.tabText(3) == "Execute SQL"
    assert win.structure_tab.tree.topLevelItem(0).text(0).startswith("Tables")
    assert win.theme_combo.itemText(1) == "Dark"
    assert win.actions["preferences"].text() == "&Preferences..."
    assert win.menuBar().actions()[0].text() == "&File"
    assert win.plot_dock.windowTitle() == "Plot"
    assert win.plot_dock.y_list.item(0).text() == "Tema"
    assert win.sql_tab.result_model.raw_value(0,0) == "Ayarlar"
    assert win.sql_tab.current_editor() is editor
    assert editor.toPlainText() == "SELECT 'Ayarlar' AS Tema"
    assert win.ctx.db.query_value("SELECT count(*) FROM authors") == before
    assert win.ctx.db.has_unsaved_changes
    select("tr", QDialogButtonBox.StandardButton.Cancel)
    assert win.settings.language == "en"
    assert win.tabs.tabText(3) == "Execute SQL"
    win.language_combo.setCurrentIndex(0)
    assert win.tabs.tabText(3) == "SQL çalıştır"
    assert win.menuBar().actions()[0].text() == "&Dosya"
    assert win.plot_dock.windowTitle() == "Grafik"
    assert win.settings.language == "tr"


@pytest.mark.parametrize("code, expected, header", [("tr", "Ayarlar", "Ad"), ("en", "Settings", "Name")])
def test_saved_language_on_startup(tmp_path, code, expected, header):
    from sqlite_workbench.ui.dialogs.table_dialog import TableDialog
    app = QApplication.instance() or QApplication([])
    path = str(tmp_path / "fresh.ini")
    prefs = Settings(QSettings(path, QSettings.Format.IniFormat))
    prefs.language = code
    w = MainWindow(Settings(QSettings(path, QSettings.Format.IniFormat)))
    assert w.language_combo.currentData() == code
    assert expected in [a.text() for a in w.menuBar().actions()]
    w.new_memory_database()
    dialog = TableDialog(w.ctx, parent=w)
    assert dialog.grid.horizontalHeaderItem(0).text() == header
    dialog.reject()
    w.ctx.db.close()
    w.deleteLater()
    app.processEvents()


def test_unchanged_schema_keeps_fk(file_db):
    alter_table(file_db, "authors", load_table_def(file_db, "authors"))
    assert not file_db.connection.in_transaction
    assert file_db.query_value("PRAGMA foreign_keys") == 1
    with pytest.raises(DatabaseError):
        file_db.execute("INSERT INTO books(title,author_id) VALUES('bad',9999)")


def test_grid_editor_round_trip(win):
    from sqlite_workbench.ui.tabs.browse_tab import CellDelegate
    db = win.ctx.db
    db.execute("CREATE TABLE precise(a REAL,b INTEGER,c TEXT)")
    db.execute("INSERT INTO precise VALUES(3.14159265359,5000000000,NULL)")
    db.commit()
    model = TableModel(db)
    model.set_table("precise")
    delegate = CellDelegate(win)
    for col, text in enumerate(["3.14159265359", "5000000000", ""]):
        index = model.index(0, col)
        editor = delegate.createEditor(win, None, index)
        delegate.setEditorData(editor, index)
        assert editor.text() == text
        delegate.setModelData(editor, model, index)
    assert not db.connection.in_transaction
    for col, text in enumerate(["0.123456789", "9223372036854775807"]):
        index = model.index(0, col)
        delegate.setEditorData(editor, index)
        editor.selectAll()
        editor.insert(text)
        delegate.setModelData(editor, model, index)
    assert db.query("SELECT * FROM precise") == [(0.123456789, 2**63-1, None)]


def test_keyset_after_moving_last_key(db):
    db.execute("CREATE TABLE nums(id INTEGER PRIMARY KEY)")
    db.executemany("INSERT INTO nums VALUES(?)", [(i*2,) for i in range(1, 1011)])
    model = TableModel(db)
    model.set_table("nums")
    assert model.set_value(999, 0, 2030)
    model.fetchMore()
    assert [model.raw_value(i, 0) for i in range(1010)] == [
        r[0] for r in db.query("SELECT id FROM nums ORDER BY id")]


def test_recount_after_write_from_another_connection(file_db):
    import sqlite3
    model = TableModel(file_db)
    model.set_table("books")
    before = model.total_rows
    con = sqlite3.connect(file_db.path)
    try:
        con.execute("INSERT INTO books(title,author_id) VALUES('test',1)")
        con.commit()
    finally:
        con.close()
    model.sort(0)
    assert model.total_rows == before + 1


def test_excel_csv(db, tmp_path):
    from sqlite_workbench.core.importers import sniff_separator
    path = tmp_path / "Excel.csv"
    path.write_text('Ad;Şehir\n"İlknur; A.";İzmir\n', encoding="utf-8-sig")
    assert sniff_separator(path) == ";"
    import_csv(db, path, "adres", CsvOptions(separator=";"))
    assert db.query("SELECT Ad, Şehir FROM adres") == [("İlknur; A.", "İzmir")]


def test_atomic_json_failure(db, tmp_path):
    from sqlite_workbench.core.exporters import export_json
    path = tmp_path / "old.json"
    path.write_text("[]")
    with pytest.raises(DatabaseError):
        export_json(db, ["people", "missing_table"], path)
    assert path.read_text() == "[]"


def test_hex_round_trip():
    from sqlite_workbench.ui.docks.edit_cell_dock import hex_dump, parse_hex
    data = bytes(range(256)) + b"ab"
    assert parse_hex(hex_dump(data)) == data
    assert parse_hex("ff 00") == b"\xff\x00"
    with pytest.raises(ValueError):
        parse_hex("ffZZ00")


def test_protect_unsaved_sql(win, monkeypatch, tmp_path):
    from pathlib import Path
    from PySide6.QtGui import QCloseEvent
    t = win.sql_tab
    editor = t.current_editor()
    editor.insertPlainText("SELECT 'İzmir'")
    buttons = QMessageBox.StandardButton
    monkeypatch.setattr(QMessageBox, "question", lambda *a: buttons.Cancel)
    t.close_tab(t.editor_tabs.currentIndex())
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted()
    assert not win.open_project(str(Path(__file__).resolve().parents[1]/"examples/Kitapci.swproj"))
    assert t.current_editor() is editor
    monkeypatch.setattr(QMessageBox, "question", lambda *a: buttons.Save)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: ("", ""))
    assert not t.confirm_sql()
    path = tmp_path/"query.sql"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    assert t.confirm_sql()
    assert path.read_text(encoding="utf-8") == "SELECT 'İzmir'"
    assert not editor.document().isModified()


def test_result_exports(win, tmp_path, monkeypatch):
    import json
    t = win.sql_tab
    t.result_model.set_result(["a", "b"], [(None, b"\xff\x00")])
    path = tmp_path/"out.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    t.export_results()
    assert path.read_text(encoding="utf-8-sig").splitlines() == ["a,b", ",ff00"]
    path = tmp_path/"out.json"
    t.export_results()
    assert json.loads(path.read_text()) == [{"a": None, "b": "/wA="}]


def test_bookstore_plot_and_diagram(win, tmp_path):
    from PySide6.QtGui import QImage
    from PySide6.QtPdf import QPdfDocument
    from sqlite_workbench.ui.dialogs.diagram import Diagram
    win.show()
    t = win.sql_tab
    win.tabs.setCurrentWidget(t)
    win.show_plot()
    t.current_editor().setPlainText("SELECT month AS Ay, revenue AS Gelir FROM sales_by_month ORDER BY month")
    t.execute_all()
    QApplication.processEvents()
    plot = win.plot_dock
    plot.draw()
    ax = plot.figure.axes[0]
    assert ax.lines or ax.patches
    path = tmp_path/"plot.png"
    plot.figure.savefig(path)
    assert not QImage(str(path)).isNull()
    diagram = Diagram(win.ctx)
    diagram.export(tmp_path/"er.png")
    assert not QImage(str(tmp_path/"er.png")).isNull()
    diagram.export(tmp_path/"er.pdf")
    pdf = QPdfDocument()
    pdf.load(str(tmp_path/"er.pdf"))
    assert pdf.pageCount() == 1
    assert not pdf.render(0, pdf.pagePointSize(0).toSize()).isNull()
    pdf.close()
    diagram.deleteLater()
    win.hide()


def test_translated_cell_and_result(win):
    t = win.sql_tab
    win.tabs.setCurrentWidget(t)
    t.current_editor().setPlainText("SELECT x'00ff' AS veri")
    for language, word, unit in [("tr", "Toplam", "bayt"), ("en", "Total", "bytes")]:
        win.change_language(language)
        t.execute_all()
        assert word in t.messages.toPlainText()
        win.edit_cell_dock.show_cell(t.result_model, t.result_model.index(0, 0))
        assert unit in win.edit_cell_dock.info_label.text()


def test_keyset_with_named_rowid(db):
    db.execute('CREATE TABLE names("_rowid_" TEXT PRIMARY KEY) WITHOUT ROWID')
    db.executemany("INSERT INTO names VALUES(?)", [(str(i),) for i in range(1003)])
    model = TableModel(db)
    model.set_table("names")
    assert not model._uses_keyset()
    assert model.key_columns == ["_rowid_"]
    model.fetchMore()
    assert len({model.raw_value(i, 0) for i in range(model.rowCount())}) == 1003


def test_accept_unchanged_books_dialog(win):
    from sqlite_workbench.ui.dialogs.table_dialog import TableDialog
    dialog = TableDialog(win.ctx, "books", win)
    dialog.accept()
    assert dialog.result() == 1
    assert not win.ctx.db.connection.in_transaction
    assert win.ctx.db.query_value("PRAGMA foreign_keys") == 1


def test_application_icon(win):
    sizes = {s.width() for s in win.windowIcon().availableSizes()}
    assert {16, 32, 48, 256} <= sizes
    assert not win.structure_tab.logo.pixmap().isNull()
    assert win.windowIcon().cacheKey() == QApplication.windowIcon().cacheKey()
