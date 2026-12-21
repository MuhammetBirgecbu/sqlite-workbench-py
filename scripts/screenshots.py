"""Render the real widgets with isolated settings and a disposable demo copy."""
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

os.environ["QT_QPA_PLATFORM"] = "windows" if os.name == "nt" else "offscreen"
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication
from sqlite_workbench.utils import i18n
from sqlite_workbench.utils.settings import Settings
from sqlite_workbench.utils.themes import apply_theme

root = Path(__file__).resolve().parents[1]
out = root / "docs/screenshots"
out.mkdir(parents=True, exist_ok=True)
app = QApplication([])
app.setOrganizationName("WorkbenchPreview")
app.setApplicationName("Preview")
i18n.configure(app)
from sqlite_workbench.ui.main_window import MainWindow
from sqlite_workbench.ui.dialogs.diagram import Diagram
from sqlite_workbench.ui.dialogs.record_dialog import RecordDialog
from sqlite_workbench.ui.dialogs.table_dialog import TableDialog


def capture(widget, name):
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.show()
    app.processEvents()
    app.processEvents()
    shot = widget.grab()
    assert shot.save(str(out / (name + ".png")))
    print(name, shot.size())


with TemporaryDirectory() as tmp:
    prefs = Settings(QSettings(str(Path(tmp) / "settings.ini"), QSettings.Format.IniFormat))
    db = Path(tmp) / "bookstore.db"
    shutil.copyfile(root / "examples/bookstore.db", db)
    apply_theme(app, "light")
    w = MainWindow(prefs)
    assert w.open_database(str(db))
    w.statusBar().clearMessage()
    w.resize(1400, 850)
    w.structure_tab.tree.topLevelItem(0).child(1).setExpanded(True)
    w.schema_dock.raise_()
    capture(w, "structure")
    w.browse_table("books")
    w.edit_cell_dock.raise_()
    w.browse_tab.view.setCurrentIndex(w.browse_tab.model.index(6,1))
    capture(w, "browse")
    f = RecordDialog(w.browse_tab.model)
    f.fields["title"].setText("Sessiz Ev")
    f.fields["author_id"].setCurrentIndex(1)
    f.fields["year"].setText("1983")
    capture(f, "record")
    f.reject()
    design = TableDialog(w.ctx, "books", parent=w)
    capture(design, "design")
    design.reject()
    d = Diagram(w.ctx)
    capture(d, "diagram")
    d.reject()
    prefs.theme = "dark"
    w.apply_settings()
    w.tabs.setCurrentWidget(w.sql_tab)
    w.sql_tab.current_editor().setPlainText("SELECT substr(month, 6, 2) AS Ay,\n       round(revenue, 2) AS Gelir\nFROM sales_by_month\nORDER BY month;")
    w.sql_tab.execute_all()
    w.plot_dock.raise_()
    app.processEvents()
    w.plot_dock.x_combo.setCurrentIndex(1)
    w.plot_dock.type_combo.setCurrentIndex(2)
    w.plot_dock.y_list.item(1).setCheckState(Qt.CheckState.Checked)
    w.plot_dock.draw()
    w.plot_dock.canvas.draw()
    capture(w, "sql")
    w.change_language("en")
    w.plot_dock.canvas.draw()
    capture(w, "english")
    w.ctx.db.close()
