"""Main application window: menus, toolbar, the four tabs and the docks."""

from __future__ import annotations

from sqlite_workbench.utils import i18n
from sqlite_workbench.utils.i18n import label as ui_text

from pathlib import Path

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QDockWidget,
    QPushButton,
    QLineEdit,
    QMenu,
    QMessageBox,
    QStyle,
    QTabWidget,
    QToolButton,
)

from sqlite_workbench import APP_NAME, __version__
from sqlite_workbench.core import tools
from sqlite_workbench.core.database import (
    Database,
    DatabaseError,
    EncryptionRequiredError,
    InvalidPassphraseError,
)
from sqlite_workbench.core.drivers import ConnectParams, Driver
from sqlite_workbench.core.encryption import (
    forget_passphrase,
    get_saved_passphrase,
    save_passphrase,
)
from sqlite_workbench.core.importers import import_sql_file
from sqlite_workbench.core.table_builder import drop_object
from sqlite_workbench.models.formatting import DisplayOptions
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.dialogs.connection_dialog import ConnectionDialog
from sqlite_workbench.ui.dialogs.export_dialog import FORMAT_CSV, FORMAT_JSON, FORMAT_SQL, ExportDialog
from sqlite_workbench.ui.dialogs.import_csv_dialog import ImportCsvDialog
from sqlite_workbench.ui.dialogs.index_dialog import IndexDialog
from sqlite_workbench.ui.dialogs.password_dialog import SetPasswordDialog, UnlockDialog
from sqlite_workbench.ui.dialogs.preferences_dialog import PreferencesDialog
from sqlite_workbench.ui.dialogs.table_dialog import TableDialog
from sqlite_workbench.ui.docks.edit_cell_dock import EditCellDock
from sqlite_workbench.ui.docks.plot_dock import PlotDock
from sqlite_workbench.ui.docks.schema_dock import SchemaDock
from sqlite_workbench.ui.docks.sql_log_dock import SqlLogDock
from sqlite_workbench.ui.tabs.browse_tab import BrowseTab
from sqlite_workbench.ui.tabs.pragmas_tab import PragmasTab
from sqlite_workbench.ui.cloud_panel import CloudPanel
from sqlite_workbench.ui.tabs.sql_tab import SqlTab
from sqlite_workbench.ui.tabs.structure_tab import StructureTab
from sqlite_workbench.utils.connections import ConnectionProfile
from sqlite_workbench.utils.project import PROJECT_SUFFIX, Project, load_project, save_project
from sqlite_workbench.utils.settings import Settings
from sqlite_workbench.utils.themes import apply_theme

DB_FILTER = "SQLite database files (*.db *.sqlite *.sqlite3 *.db3);;All files (*)"
PROJECT_FILTER = f"Project files (*{PROJECT_SUFFIX});;All files (*)"
TAB_STRUCTURE, TAB_BROWSE, TAB_PRAGMAS, TAB_SQL = range(4)


class MainWindow(QMainWindow):
    """The application's main window."""

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__()
        self.ctx = AppContext(settings)
        self.settings = self.ctx.settings
        self.project_path: str | None = None
        icon = QIcon(str(Path(__file__).resolve().parents[1] / "resources" / "workbench.ico"))
        QApplication.setWindowIcon(icon)
        self.setWindowIcon(icon)
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 780)
        self.setAcceptDrops(True)
        DisplayOptions.null_text = self.settings.null_text

        with i18n.source_labels():
            self._create_actions()
            self._create_tabs()
            self._create_docks()
            self._create_menus()
            self._create_toolbar()
            self._create_status_bar()
            self._capture_labels()
        self.cloud = CloudPanel(self)
        self._retranslate()

        self.ctx.state_changed.connect(self._update_state)
        self._default_layout = self.saveState()
        geometry, state = self.settings.window_state()
        if geometry is not None:
            self.restoreGeometry(geometry)
        if state is not None:
            self.restoreState(state)
        self._update_state()

    # ------------------------------------------------------------ actions
    def _action(self, text: str, slot: object, shortcut: str | QKeySequence.StandardKey | None = None,
                icon: QStyle.StandardPixmap | None = None, tip: str | None = None) -> QAction:
        action = QAction(text, self)
        if icon is not None:
            action.setIcon(self.style().standardIcon(icon))
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.triggered.connect(slot)  # type: ignore[arg-type]
        return action

    def _create_actions(self) -> None:
        sp = QStyle.StandardPixmap
        self.actions: dict[str, QAction] = {
            "new_db": self._action(ui_text("&New Database..."), self.new_database, QKeySequence.StandardKey.New,
                                   sp.SP_FileIcon, "Create a new database file"),
            "new_memory_db": self._action(ui_text("New &In-Memory Database"), self.new_memory_database),
            "open_db": self._action(ui_text("&Open Database..."), lambda: self.ask_open_database(False),
                                    QKeySequence.StandardKey.Open, sp.SP_DialogOpenButton,
                                    "Open an existing database file"),
            "open_db_ro": self._action(ui_text("Open Database &Read Only..."), lambda: self.ask_open_database(True),
                                       "Ctrl+Shift+O", sp.SP_DialogOpenButton,
                                       "Open an existing database file in read-only mode"),
            "connect_db": self._action(ui_text("Connect to &Database..."), self.ask_connect_database,
                                       "Ctrl+Shift+N", sp.SP_DriveNetIcon,
                                       "Connect to PostgreSQL, MySQL, MariaDB, or SQLite"),
            "close_db": self._action(ui_text("&Close Database"), self.close_database, "Ctrl+W",
                                     sp.SP_DialogCloseButton, "Close the current database file"),
            "write": self._action(ui_text("&Write Changes"), self.write_changes, QKeySequence.StandardKey.Save,
                                  sp.SP_DialogSaveButton, "Write changes to the database file"),
            "revert": self._action(ui_text("Re&vert Changes"), self.revert_changes, None,
                                   sp.SP_DialogDiscardButton, "Revert database to last saved state"),
            "open_project": self._action(ui_text("Open &Project..."), self.ask_open_project, None,
                                         sp.SP_DirOpenIcon, "Open a project file"),
            "save_project": self._action(ui_text("&Save Project"), self.save_project, None,
                                         sp.SP_DriveFDIcon, "Save the database file and SQL tabs as a project"),
            "import_sql": self._action(ui_text("Database from SQL file..."), self.import_sql),
            "import_csv": self._action(ui_text("Table from CSV file..."), self.import_csv),
            "export_sql": self._action(ui_text("Database to SQL file..."), lambda: self.export(FORMAT_SQL)),
            "export_csv": self._action(ui_text("Table(s) as CSV file..."), lambda: self.export(FORMAT_CSV)),
            "export_json": self._action(ui_text("Table(s) to JSON..."), lambda: self.export(FORMAT_JSON)),
            "exit": self._action(ui_text("E&xit"), self.close, QKeySequence.StandardKey.Quit),
            "create_table": self._action(ui_text("Create &Table..."), self.create_table, None,
                                         sp.SP_FileDialogNewFolder, "Create a new table"),
            "modify_table": self._action(ui_text("&Modify Table..."), self.modify_table, None,
                                         sp.SP_FileDialogDetailedView, "Modify the selected table"),
            "delete_object": self._action(ui_text("&Delete Table..."), self.delete_object, None,
                                          sp.SP_TrashIcon, "Delete the selected object"),
            "create_index": self._action(ui_text("Create &Index..."), self.create_index, None,
                                         sp.SP_FileDialogListView, "Create a new index"),
            "preferences": self._action(ui_text("&Preferences..."), self.show_preferences, "Ctrl+,"),
            "compact": self._action(ui_text("&Compact Database..."), self.compact_database),
            "integrity": self._action(ui_text("&Integrity Check"), lambda: self.run_check("integrity")),
            "quick_check": self._action(ui_text("&Quick Integrity Check"), lambda: self.run_check("quick")),
            "fk_check": self._action(ui_text("&Foreign-Key Check"), lambda: self.run_check("foreign_keys")),
            "optimize": self._action(ui_text("&Optimize"), self.optimize),
            "encrypt_db": self._action(ui_text("Encrypt Database..."), self.encrypt_database),
            "change_password": self._action(ui_text("Change Passphrase..."), self.change_passphrase),
            "decrypt_db": self._action(ui_text("Export Unencrypted Copy..."), self.export_decrypted_copy),
            "forget_password": self._action(ui_text("Forget Saved Passphrase"), self.forget_saved_passphrase),
            "goto_row": self._action(ui_text("&Go to Row..."), self.go_to_row, "Ctrl+G"),
            "reset_layout": self._action(ui_text("Reset Window Layout"), self.reset_layout, "Alt+0"),
            "about": self._action(ui_text("&About"), self.show_about),
        }
        for number in range(4):
            action = QAction(self)
            action.setShortcut(QKeySequence(f"Alt+{number + 1}"))
            action.triggered.connect(lambda _checked=False, n=number: self.tabs.setCurrentIndex(n))
            self.addAction(action)

    # --------------------------------------------------------------- tabs
    def _create_tabs(self) -> None:
        self.structure_tab = StructureTab(self.ctx, self.actions)
        self.browse_tab = BrowseTab(self.ctx)
        self.pragmas_tab = PragmasTab(self.ctx)
        self.sql_tab = SqlTab(self.ctx)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.structure_tab, ui_text("Database Structure"))
        self.tabs.addTab(self.browse_tab, ui_text("Browse Data"))
        self.tabs.addTab(self.pragmas_tab, ui_text("Edit Pragmas"))
        self.tabs.addTab(self.sql_tab, ui_text("Execute SQL"))
        self.setCentralWidget(self.tabs)
        self.structure_tab.browse_requested.connect(self.browse_table)
        self.structure_tab.export_csv_requested.connect(lambda name: self.export(FORMAT_CSV, name))
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def browse_table(self, name: str) -> None:
        """Switch to Browse Data and show ``name``."""
        self.browse_tab.select_table(name)
        self.tabs.setCurrentIndex(TAB_BROWSE)

    def _on_tab_changed(self, index: int) -> None:
        if index == TAB_SQL:
            self.plot_dock.set_model(self.sql_tab.result_model, lazy=True)
            self.edit_cell_dock.show_cell(self.sql_tab.result_model, self.sql_tab.result_view.currentIndex())
        elif index == TAB_BROWSE:
            self.plot_dock.set_model(self.browse_tab.model, lazy=True)
            self.edit_cell_dock.show_cell(self.browse_tab.model, self.browse_tab.view.currentIndex())
        if index == TAB_PRAGMAS:
            self.pragmas_tab.load()

    # -------------------------------------------------------------- docks
    def _create_docks(self) -> None:
        self.edit_cell_dock = EditCellDock(self)
        self.schema_dock = SchemaDock(self.ctx, self)
        self.sql_log_dock = SqlLogDock(self.ctx, self)
        self.plot_dock = PlotDock(self)
        area = Qt.DockWidgetArea.RightDockWidgetArea
        for dock in (self.edit_cell_dock, self.plot_dock, self.schema_dock, self.sql_log_dock):
            self.addDockWidget(area, dock)
        self.tabifyDockWidget(self.edit_cell_dock, self.plot_dock)
        self.tabifyDockWidget(self.plot_dock, self.schema_dock)
        self.tabifyDockWidget(self.schema_dock, self.sql_log_dock)
        self.resizeDocks([self.edit_cell_dock], [380], Qt.Orientation.Horizontal)
        self.edit_cell_dock.raise_()
        self.browse_tab.current_cell_changed.connect(
            lambda index: self._show_cell(self.browse_tab.model, index))
        self.sql_tab.current_cell_changed.connect(
            lambda index: self._show_cell(self.sql_tab.result_model, index))
        self.browse_tab.model.modelReset.connect(
            lambda: self.tabs.currentIndex() == TAB_BROWSE and self.plot_dock.set_model(self.browse_tab.model, lazy=True))
        self.sql_tab.result_model.modelReset.connect(
            lambda: self.tabs.currentIndex() == TAB_SQL and self.plot_dock.set_model(self.sql_tab.result_model, lazy=True))
        self.browse_tab.model.modelReset.connect(
            lambda: self.edit_cell_dock.show_cell(self.browse_tab.model, QModelIndex()))
        self.plot_dock.visibilityChanged.connect(lambda visible: visible and self.plot_dock.draw())

    def _show_cell(self, model: object, index: QModelIndex) -> None:
        self.edit_cell_dock.show_cell(model, index)

    # -------------------------------------------------------------- menus
    def _create_menus(self) -> None:
        a = self.actions
        file_menu = self.menuBar().addMenu(ui_text("&File"))
        for name in ("new_db", "new_memory_db", "open_db", "open_db_ro", "connect_db"):
            file_menu.addAction(a[name])
        file_menu.addAction(a["close_db"])
        self.backup_action = self._action(ui_text("Save database copy..."), self.backup_database)
        file_menu.addAction(self.backup_action)
        file_menu.addSeparator()
        file_menu.addAction(a["write"])
        file_menu.addAction(a["revert"])
        file_menu.addSeparator()
        import_menu = file_menu.addMenu(ui_text("&Import"))
        import_menu.addAction(a["import_sql"])
        import_menu.addAction(a["import_csv"])
        export_menu = file_menu.addMenu(ui_text("&Export"))
        export_menu.addAction(a["export_sql"])
        export_menu.addAction(a["export_csv"])
        export_menu.addAction(a["export_json"])
        file_menu.addSeparator()
        file_menu.addAction(a["open_project"])
        file_menu.addAction(a["save_project"])
        file_menu.addSeparator()
        self.recent_menu = file_menu.addMenu(ui_text("Recent Files"))
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_connections_menu = file_menu.addMenu(ui_text("Recent Connections"))
        self.recent_connections_menu.aboutToShow.connect(self._fill_recent_connections_menu)
        file_menu.addSeparator()
        file_menu.addAction(a["exit"])

        edit_menu = self.menuBar().addMenu(ui_text("&Edit"))
        for name in ("create_table", "modify_table", "delete_object", "create_index"):
            edit_menu.addAction(a[name])
        edit_menu.addSeparator()
        edit_menu.addAction(a["goto_row"])
        edit_menu.addSeparator()
        edit_menu.addAction(a["preferences"])

        view_menu = self.menuBar().addMenu(ui_text("&View"))
        for dock in (self.edit_cell_dock, self.plot_dock, self.schema_dock, self.sql_log_dock):
            view_menu.addAction(dock.toggleViewAction())
        view_menu.addSeparator()
        view_menu.addAction(a["reset_layout"])

        settings_menu = self.menuBar().addMenu(ui_text("Settings"))
        settings_menu.addAction(a["preferences"])
        language_menu = settings_menu.addMenu(ui_text("Language"))
        for code, name in (("tr", "Türkçe"), ("en", "English")):
            language_menu.addAction(name, lambda checked=False, c=code: self.change_language(c))
        for theme, label in [("light", "Light"), ("dark", "Dark")]:
            settings_menu.addAction(ui_text(label), lambda checked=False, t=theme: self.change_theme(t))

        self.diagram_action = self._action(ui_text("ER Diagram"), self.show_diagram, "Ctrl+Shift+D")
        tools_menu = self.menuBar().addMenu(ui_text("&Tools"))
        tools_menu.addAction(self.diagram_action)
        for name in ("compact", "integrity", "quick_check", "fk_check", "optimize"):
            tools_menu.addAction(a[name])
        tools_menu.addSeparator()
        for name in ("encrypt_db", "change_password", "decrypt_db", "forget_password"):
            tools_menu.addAction(a[name])

        help_menu = self.menuBar().addMenu(ui_text("&Help"))
        help_menu.addAction(a["about"])

    def change_theme(self, theme):
        if theme != self.settings.theme:
            self.settings.theme = theme
            self.apply_settings()

    def show_plot(self):
        if self.tabs.currentIndex() not in (TAB_SQL, TAB_BROWSE):
            self.tabs.setCurrentIndex(TAB_BROWSE)
        self.plot_dock.show()
        self.plot_dock.raise_()
        self.plot_dock.draw()

    def show_diagram(self):
        if not self.ctx.schema or not self.ctx.schema.tables:
            QMessageBox.information(self, ui_text("ER Diagram"), ui_text("Create a table first."))
            return
        from sqlite_workbench.ui.dialogs.diagram import Diagram
        Diagram(self.ctx, self).exec()

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        files = self.settings.recent_files
        for number, path in enumerate(files, start=1):
            action = self.recent_menu.addAction(f"&{number} {path}")
            action.triggered.connect(lambda _checked=False, p=path: self.open_database(p))
            action.setEnabled(Path(path).exists())
        if files:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction(ui_text("Clear List"), self.settings.clear_recent_files)
        else:
            self.recent_menu.addAction("(empty)").setEnabled(False)

    def _create_toolbar(self) -> None:
        toolbar = self.addToolBar("Main")
        toolbar.setObjectName("MainToolbar")
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.addAction(self.actions["new_db"])
        open_button = QToolButton()
        open_button.setDefaultAction(self.actions["open_db"])
        open_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        open_menu = QMenu(open_button)
        open_menu.addAction(self.actions["open_db_ro"])
        open_button.setMenu(open_menu)
        open_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        toolbar.addWidget(open_button)
        toolbar.addAction(self.actions["connect_db"])
        toolbar.addAction(self.actions["write"])
        toolbar.addAction(self.actions["revert"])
        toolbar.addSeparator()
        toolbar.addAction(self.diagram_action)
        toolbar.addAction(ui_text("Plot"), self.show_plot)
        toolbar.addWidget(QLabel(ui_text("Theme:")))
        self.theme_combo = QComboBox()
        self.theme_combo.addItem(ui_text("Light"), "light")
        self.theme_combo.addItem(ui_text("Dark"), "dark")
        self.theme_combo.setCurrentIndex(self.theme_combo.findData(self.settings.theme))
        self.theme_combo.currentIndexChanged.connect(
            lambda i: self.change_theme(self.theme_combo.itemData(i)))
        toolbar.addWidget(self.theme_combo)
        self.language_combo = QComboBox()
        self.language_combo.addItem("Türkçe", "tr")
        self.language_combo.addItem("English", "en")
        self.language_combo.setCurrentIndex(self.language_combo.findData(self.settings.language))
        self.language_combo.currentIndexChanged.connect(
            lambda i: self.change_language(self.language_combo.itemData(i)))
        toolbar.addWidget(self.language_combo)
        toolbar.addAction(self.actions["preferences"])
        toolbar.addSeparator()
        toolbar.addAction(self.actions["open_project"])
        toolbar.addAction(self.actions["save_project"])

    def _create_status_bar(self) -> None:
        self.read_only_label = QLabel(ui_text("Read only"))
        self.read_only_label.setToolTip("The database is opened in read-only mode")
        self.encoding_label = QLabel("UTF-8")
        self.statusBar().addPermanentWidget(self.read_only_label)
        self.statusBar().addPermanentWidget(self.encoding_label)

    def _fill_recent_connections_menu(self) -> None:
        self.recent_connections_menu.clear()
        found = False
        for profile_id in self.settings.recent_connections:
            profile = self.ctx.connections.get(profile_id)
            if profile is None:
                continue
            found = True
            action = self.recent_connections_menu.addAction(f"{profile.name} ({profile.kind})")
            action.triggered.connect(lambda _c=False, p=profile: self.connect_profile(p))
        if found:
            self.recent_connections_menu.addSeparator()
            self.recent_connections_menu.addAction(ui_text("Clear List"), self.settings.clear_recent_connections)
        else:
            self.recent_connections_menu.addAction("(empty)").setEnabled(False)

    # -------------------------------------------------------------- state
    def _update_state(self) -> None:
        db = self.ctx.db
        is_open = db.is_open
        caps = db.capabilities
        writable = is_open and not db.read_only
        dirty = db.has_unsaved_changes
        a = self.actions
        self.tabs.setTabVisible(TAB_PRAGMAS, not is_open or caps.pragmas)
        self.diagram_action.setEnabled(is_open)
        self.backup_action.setEnabled(is_open and caps.backup and not dirty)
        can_finish = dirty and caps.transactions and not self.ctx.sql_running
        a["write"].setEnabled(can_finish)
        a["revert"].setEnabled(can_finish)
        a["close_db"].setEnabled(is_open)
        a["save_project"].setEnabled(is_open)
        a["export_csv"].setEnabled(is_open)
        a["export_json"].setEnabled(is_open)
        a["goto_row"].setEnabled(is_open)
        a["export_sql"].setEnabled(is_open and caps.sql_dump)
        for name in ("integrity", "quick_check", "fk_check"):
            a[name].setEnabled(is_open and caps.maintenance)
        for name in ("compact", "optimize"):
            a[name].setEnabled(writable and caps.maintenance)
        for name in ("create_table", "create_index"):
            a[name].setEnabled(writable and caps.alter_table)
        a["import_sql"].setEnabled(writable and caps.sql_dump)
        a["import_csv"].setEnabled(writable and caps.csv_import)
        is_sqlite_file = isinstance(db, Database) and is_open and db.path is not None
        is_enc = is_sqlite_file and db.is_encrypted
        a["encrypt_db"].setEnabled(is_sqlite_file and not is_enc and not dirty)
        a["change_password"].setEnabled(is_enc and writable and not dirty)
        a["decrypt_db"].setEnabled(is_enc and not dirty)
        a["forget_password"].setEnabled(is_sqlite_file and is_enc)
        self.structure_tab._update_actions()
        self.read_only_label.setVisible(is_open and db.read_only)
        if not is_open:
            self.setWindowTitle(APP_NAME)
            self.encoding_label.setText("")
        elif self.ctx.is_remote:
            profile = self.ctx.active_profile
            label = profile.name if profile is not None else db.display_name
            engine = self.ctx.remote_db.dialect.name
            self.setWindowTitle(f"{APP_NAME} - {label} ({engine})[*]")
            self.encoding_label.setText(self.ctx.server_summary)
        else:
            name = db.display_name
            self.setWindowTitle(f"{APP_NAME} - {name}[*]")
            if caps.pragmas and not dirty:
                encoding = db.query_value("PRAGMA encoding")
                text = str(encoding)
                if isinstance(db, Database) and db.is_encrypted:
                    text = f"SQLCipher {db.cipher_compat} · {text}"
                self.encoding_label.setText(text)
        self.setWindowModified(dirty)

    def _error(self, title: str, error: Exception | str) -> None:
        QMessageBox.warning(self, title, str(error))

    def _schema_or_data_changed(self) -> None:
        """Refresh everything after an operation that changed the schema."""
        self.ctx.refresh_schema()

    # ------------------------------------------------------ open / close
    def maybe_save(self, *, on_exit=False) -> bool:
        """Ask what to do with pending changes. Returns False if the user cancelled."""
        if self.sql_tab.is_running or not self.ctx.worker.wait_for_idle():
            self.statusBar().showMessage(self.cloud.t("Önce uzak sorgunun bitmesini bekleyin.",
                                                      "Wait for the remote query to finish."), 5000)
            return False
        if not self.ctx.db.has_unsaved_changes:
            return True
        answer = QMessageBox.question(
            self, APP_NAME,
            ui_text("Do you want to save the changes made to the database file?"),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        try:
            if answer == QMessageBox.StandardButton.Save:
                self.ctx.run(self.ctx.db.commit)
            elif answer == QMessageBox.StandardButton.Discard:
                # Keep the transaction alive if the later mail prompt cancels exit.
                if not on_exit:
                    self.ctx.run(self.ctx.db.rollback)
            else:
                return False
        except DatabaseError as exc:
            self._error(ui_text("Write Changes"), exc)
            return False
        return True

    def backup_database(self):
        path, _ = QFileDialog.getSaveFileName(self, ui_text("Save database copy..."), "backup.db", DB_FILTER)
        if path:
            try:
                self.ctx.db.backup(Path(path))
                self.statusBar().showMessage(ui_text("Backup saved."), 4000)
            except DatabaseError as exc:
                self._error(ui_text("Save database copy..."), exc)

    def new_database(self) -> None:
        """Create a new database file and offer to create the first table."""
        if not self.maybe_save():
            return
        path, _ = QFileDialog.getSaveFileName(self, ui_text("Choose a filename to save under"),
                                              self.settings.default_directory, DB_FILTER)
        if not path:
            return
        if not Path(path).suffix:
            path += ".db"
        try:
            self.ctx.sqlite_db.create(path)
        except DatabaseError as exc:
            self._error(ui_text("New Database"), exc)
            self.ctx.refresh_schema()  # pending changes may have been discarded above
            return
        self.ctx.use_sqlite()
        self._after_open(path)
        self.create_table()

    def new_memory_database(self) -> None:
        """Open a temporary database that only lives in memory."""
        if self.maybe_save():
            self.ctx.use_sqlite().open_memory()
            self._after_open(None)

    def ask_open_database(self, read_only: bool = False) -> None:
        """Show a file dialog and open the chosen database."""
        title = ui_text("Choose a database file") + (" (read-only)" if read_only else "")
        path, _ = QFileDialog.getOpenFileName(self, title, self.settings.default_directory, DB_FILTER)
        if path:
            self.open_database(path, read_only)

    def ask_connect_database(self) -> None:
        """Show the ConnectionDialog for SQLite or remote SQL connections."""
        dialog = ConnectionDialog(self.ctx.connections, parent=self)
        accepted = dialog.exec()
        dialog.deleteLater()  # it holds the typed password
        if not accepted:
            return
        if dialog.result_kind == "sqlite":
            self.ask_open_database(False)
            return
        if dialog.selected_profile is not None and dialog.connect_params is not None:
            self.connect_profile(dialog.selected_profile, params=dialog.connect_params)

    def connect_profile(
        self,
        profile: ConnectionProfile,
        params: ConnectParams | None = None,
        driver: Driver | None = None,
    ) -> bool:
        """Connect to a remote SQL profile (prompting for password if absent)."""
        if not self.maybe_save():
            return False
        if params is None:
            password = self.ctx.connections.get_password(profile.id) if profile.save_password else None
            if password is None:
                entered, ok = QInputDialog.getText(
                    self,
                    ui_text("Connect to Database"),
                    ui_text("Enter password for {}").format(profile.name),
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return False
                password = entered
            params = profile.to_connect_params(password=password)
        try:
            self.ctx.connect_remote(profile, params, driver=driver)
        except DatabaseError as exc:
            self._error(ui_text("Connect to Database"), exc)
            self.ctx.refresh_schema()
            return False
        self.project_path = None
        self.cloud.reset()
        if self.ctx.connections.get(profile.id) is not None:
            self.settings.add_recent_connection(profile.id)
        self.sql_tab.result_model.set_result([], [])
        self.plot_dock.set_model(None)
        self.tabs.setCurrentIndex(TAB_STRUCTURE)
        self.ctx.refresh_schema()
        self.structure_tab._refresh_schemas()
        self.statusBar().showMessage(self.ctx.server_summary, 5000)
        return True

    def open_database(
        self,
        path: str,
        read_only: bool = False,
        *,
        passphrase: str | None = None,
        cipher_compat: int = 4,
    ) -> bool:
        """Open ``path`` (prompting for a SQLCipher passphrase when encrypted)."""
        if path.lower().endswith(PROJECT_SUFFIX):
            return self.open_project(path)
        if not self.maybe_save():
            return False
        try:
            if not self._open_sqlite_file(path, read_only, passphrase, cipher_compat):
                return False
        except DatabaseError as exc:
            self._error(ui_text("Open Database"), exc)
            self.ctx.refresh_schema()
            return False
        self.ctx.use_sqlite()
        self.project_path = None
        self._after_open(path)
        return True

    def _open_sqlite_file(self, path: str, read_only: bool, passphrase: str | None, compat: int) -> bool:
        """Open a plain or encrypted file, asking for the passphrase. False: the user cancelled."""
        db, db_path = self.ctx.sqlite_db, Path(path)
        try:
            db.open(path, read_only=read_only, passphrase=passphrase, cipher_compat=compat)
            return True
        except EncryptionRequiredError:
            saved = get_saved_passphrase(db_path)
        if saved is not None:
            passphrase, compat = saved
            try:
                db.open(path, read_only=read_only, passphrase=passphrase, cipher_compat=compat)
                return True
            except InvalidPassphraseError:
                forget_passphrase(db_path)
        error = None
        while True:
            dialog = UnlockDialog(db_path.name, error=error, compat=compat, parent=self)
            if not dialog.exec():
                return False
            compat = dialog.cipher_compat
            try:
                db.open(path, read_only=read_only, passphrase=dialog.passphrase, cipher_compat=compat)
            except InvalidPassphraseError:
                error = ui_text("Wrong passphrase or SQLCipher version.")
                continue
            if dialog.remember and not save_passphrase(db_path, dialog.passphrase, compat):
                self._error(ui_text("Unlock Encrypted Database"), ui_text(
                    "No system credential vault is available. The password was not saved."))
            return True

    def encrypt_database(self) -> None:
        """Create an encrypted SQLCipher copy of the open plain SQLite database."""
        db = self.ctx.db
        if not isinstance(db, Database) or db.path is None:
            return
        if not self._commit_first(ui_text("Encrypt Database...")):
            return
        suggestion = str(db.path.with_name(f"{db.path.stem}_encrypted{db.path.suffix}"))
        target, _ = QFileDialog.getSaveFileName(self, ui_text("Encrypt Database..."), suggestion, DB_FILTER,
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if not target:
            return
        dialog = SetPasswordDialog(ui_text("Encrypt Database..."), show_compat=True, parent=self)
        if not dialog.exec():
            return
        try:
            self.ctx.worker.call(  # both use their own connection, so the window stays alive
                lambda: db.encrypt_to(target, dialog.passphrase, compat=dialog.cipher_compat))
        except DatabaseError as exc:
            self._error(ui_text("Encrypt Database..."), exc)
            return
        answer = QMessageBox.question(
            self,
            ui_text("Encrypt Database..."),
            ui_text("Encrypted copy created. Open it now?"),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.open_database(target, passphrase=dialog.passphrase, cipher_compat=dialog.cipher_compat)

    def change_passphrase(self) -> None:
        """Change the passphrase of the open encrypted SQLCipher database."""
        db = self.ctx.db
        if not isinstance(db, Database) or not db.is_encrypted or db.path is None:
            return
        if not self._commit_first(ui_text("Change Passphrase...")):
            return
        dialog = SetPasswordDialog(ui_text("Change Passphrase..."), show_compat=False, parent=self)
        if not dialog.exec():
            return
        try:
            db.rekey(dialog.passphrase)
        except DatabaseError as exc:
            self._error(ui_text("Change Passphrase..."), exc)
            return
        if get_saved_passphrase(db.path) is not None:
            save_passphrase(db.path, dialog.passphrase, db.cipher_compat)
        QMessageBox.information(self, ui_text("Change Passphrase..."), ui_text("Passphrase changed."))

    def export_decrypted_copy(self) -> None:
        """Save an unencrypted SQLite copy of the open encrypted database."""
        db = self.ctx.db
        if not isinstance(db, Database) or not db.is_encrypted or db.path is None:
            return
        if not self._commit_first(ui_text("Export Unencrypted Copy...")):
            return
        suggestion = str(db.path.with_name(f"{db.path.stem}_plain{db.path.suffix}"))
        target, _ = QFileDialog.getSaveFileName(self, ui_text("Export Unencrypted Copy..."), suggestion, DB_FILTER,
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if not target:
            return
        try:
            self.ctx.worker.call(lambda: db.decrypt_to(target))
        except DatabaseError as exc:
            self._error(ui_text("Export Unencrypted Copy..."), exc)
            return
        QMessageBox.information(self, ui_text("Export Unencrypted Copy..."), ui_text("Unencrypted copy created."))

    def forget_saved_passphrase(self) -> None:
        """Delete any saved passphrase for the open SQLite file from the system vault."""
        db = self.ctx.db
        if isinstance(db, Database) and db.path is not None:
            forget_passphrase(db.path)
            self.statusBar().showMessage(ui_text("Saved passphrase removed."), 4000)

    def _after_open(self, path: str | None) -> None:
        self.cloud.reset()
        if path:
            self.settings.add_recent_file(path)
        self.sql_tab.result_model.set_result([], [])
        self.plot_dock.set_model(None)
        self.tabs.setCurrentIndex(TAB_STRUCTURE)
        self.ctx.refresh_schema()
        self.pragmas_tab.load()
        self.statusBar().showMessage(str(Path(path).name if path else ":memory:"), 5000)

    def close_database(self) -> bool:
        """Close the open database (asking about pending changes first)."""
        if not self.maybe_save():
            return False
        self.sql_tab.result_model.set_result([], [])
        self.plot_dock.set_model(None)
        self.ctx.db.close()
        self.cloud.reset()
        self.project_path = None
        self.ctx.refresh_schema()
        return True

    def write_changes(self) -> None:
        """Commit the pending transaction (Ctrl+S)."""
        try:
            self.ctx.run(self.ctx.db.commit)
        except DatabaseError as exc:
            self._error(ui_text("Write Changes"), exc)
            return
        self.statusBar().showMessage(ui_text("Changes written to disk."), 4000)

    def revert_changes(self) -> None:
        """Roll back the pending transaction after confirmation."""
        answer = QMessageBox.question(
            self, ui_text("Revert Changes"),
            ui_text("Are you sure you want to undo all changes made to the database file since the last save?"))
        if answer == QMessageBox.StandardButton.Yes:
            self.discard_changes()

    def discard_changes(self) -> bool:
        """Roll back the pending transaction and show the stored data again."""
        try:
            self.ctx.run(self.ctx.db.rollback)
        except DatabaseError as exc:
            self._error(ui_text("Revert Changes"), exc)
            return False
        self.ctx.refresh_schema()
        self.ctx.data_changed.emit()
        return True

    # ----------------------------------------------------------- projects
    def ask_open_project(self) -> None:
        """Choose and open a project file."""
        path, _ = QFileDialog.getOpenFileName(self, ui_text("Choose a project file to open"),
                                              self.settings.default_directory, PROJECT_FILTER)
        if path:
            self.open_project(path)

    def open_project(self, path: str) -> bool:
        """Open the database (or remote connection profile) and SQL tabs stored in a project file."""
        try:
            project = load_project(path)
        except (OSError, ValueError) as exc:
            self._error(ui_text("Open Project"), exc)
            return False
        if not self.sql_tab.confirm_sql():
            return False
        if project.connection is not None:
            profile_id = project.connection["profile_id"]
            profile = self.ctx.connections.get(profile_id)
            if profile is None:
                answer = QMessageBox.question(
                    self,
                    ui_text("Open Project"),
                    ui_text(
                        "This project references a remote connection profile ({}) that is not "
                        "saved on this computer. Open the connection dialog?"
                    ).format(project.connection.get("name") or profile_id),
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.ask_connect_database()
                return False
            if not self.connect_profile(profile):
                return False
        else:
            assert project.database is not None
            if Path(project.database).suffix.lower() == PROJECT_SUFFIX:
                self._error(ui_text("Open Project"), ui_text("Choose a database file"))
                return False
            if not self.open_database(project.database, project.read_only):
                return False
        self.project_path = path
        self.sql_tab.restore_tabs(project.sql_tabs)
        self.sql_tab.editor_tabs.setCurrentIndex(min(project.current_tab, self.sql_tab.editor_tabs.count() - 1))
        if project.browse_table:
            self.browse_tab.select_table(project.browse_table)
        if any((tab.get("text") or "").strip() for tab in project.sql_tabs):
            self.tabs.setCurrentIndex(TAB_SQL)
            if not self.ctx.is_remote:
                self.show_plot()
        self.settings.add_recent_file(path)
        return True

    def save_project(self) -> None:
        """Save the database path (or remote profile reference) and SQL tabs into a project file."""
        db = self.ctx.db
        if self.ctx.is_remote:
            profile = self.ctx.active_profile
            if profile is None:
                self._error(ui_text("Save Project"), "Save the connection profile first before saving a project.")
                return
            path = self.project_path
            if not path:
                suggestion = str(Path(self.settings.default_directory) / f"{profile.name}{PROJECT_SUFFIX}")
                path, _ = QFileDialog.getSaveFileName(self, ui_text("Save project"), suggestion, PROJECT_FILTER)
                if not path:
                    return
            project = Project(
                database=None,
                read_only=db.read_only,
                browse_table=self.browse_tab.current_table(),
                current_tab=self.sql_tab.editor_tabs.currentIndex(),
                sql_tabs=self.sql_tab.tab_contents(),
                connection={"profile_id": profile.id, "name": profile.name, "kind": profile.kind},
            )
        else:
            if not isinstance(db, Database) or not db.is_open or db.path is None:
                self._error(ui_text("Save Project"), "Only databases stored in a file can be saved in a project.")
                return
            path = self.project_path
            if not path:
                suggestion = str(Path(db.path).with_suffix(PROJECT_SUFFIX))
                path, _ = QFileDialog.getSaveFileName(self, ui_text("Save project"), suggestion, PROJECT_FILTER)
                if not path:
                    return
            project = Project(str(db.path), db.read_only, self.browse_tab.current_table(),
                              self.sql_tab.editor_tabs.currentIndex(), self.sql_tab.tab_contents())
        try:
            save_project(project, path)
        except OSError as exc:
            self._error(ui_text("Save Project"), exc)
            return
        self.project_path = path
        self.statusBar().showMessage(f"Project saved to {path}", 4000)

    # ------------------------------------------------------ schema edits
    def create_table(self) -> None:
        """Show the Create Table dialog."""
        if TableDialog(self.ctx, parent=self).exec():
            self._schema_or_data_changed()

    def modify_table(self) -> None:
        """Show the Modify Table dialog for the selected (or browsed) table."""
        selected = self.structure_tab.selected_object()
        table = selected[1] if selected and selected[0] == "table" else self.browse_tab.current_table()
        if not table or table not in [t.name for t in (self.ctx.schema.tables if self.ctx.schema else [])]:
            self._error("Modify Table", "Please select a table first.")
            return
        if TableDialog(self.ctx, table, parent=self).exec():
            self._schema_or_data_changed()

    def create_index(self) -> None:
        """Show the Create Index dialog."""
        selected = self.structure_tab.selected_object()
        table = selected[1] if selected and selected[0] == "table" else None
        if IndexDialog(self.ctx, table, parent=self).exec():
            self._schema_or_data_changed()

    def delete_object(self) -> None:
        """Drop the object selected in the structure tab after confirmation."""
        selected = self.structure_tab.selected_object()
        if not selected:
            self._error("Delete", "Please select a table, view, index or trigger first.")
            return
        obj_type, name = selected
        message = ui_text("Delete {} ({})?").format(name, ui_text(obj_type.title()))
        if obj_type == "table":
            message += "\n" + ui_text("All data associated with the table will be lost.")
        if QMessageBox.question(self, ui_text("Delete"), message) != QMessageBox.StandardButton.Yes:
            return
        try:
            drop_object(self.ctx.db, obj_type, name)
        except (DatabaseError, ValueError) as exc:
            self._error("Delete", exc)
            return
        self._schema_or_data_changed()

    # ----------------------------------------------------- import/export
    def import_sql(self) -> None:
        """Run an SQL file against the open database (or a new one)."""
        path, _ = QFileDialog.getOpenFileName(self, ui_text("Choose a text file"), self.settings.default_directory,
                                              "SQL files (*.sql);;All files (*)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            count = import_sql_file(self.ctx.db, path)
        except (DatabaseError, OSError, UnicodeError) as exc:
            QApplication.restoreOverrideCursor()
            self._error(ui_text("Import SQL"), exc)
            return
        QApplication.restoreOverrideCursor()
        self._schema_or_data_changed()
        QMessageBox.information(self, ui_text("Import SQL"), ui_text("{} statements imported. Save the changes to keep them.").format(count))

    def import_csv(self, path: str | None = None) -> None:
        """Import a CSV file into a table."""
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, ui_text("Choose a text file"), self.settings.default_directory,
                                                  "CSV files (*.csv *.tsv *.txt);;All files (*)")
        if not path:
            return
        dialog = ImportCsvDialog(self.ctx, path, self)
        if dialog.exec():
            self._schema_or_data_changed()
            self.browse_table(dialog.table_edit.text().strip())
            self.statusBar().showMessage(ui_text("{} rows imported.").format(dialog.imported_rows), 5000)

    def export(self, fmt: str, table: str | None = None) -> None:
        """Show the export dialog for CSV, JSON or SQL."""
        ExportDialog(self.ctx, fmt, table, self).exec()

    # -------------------------------------------------------------- tools
    def _commit_first(self, title: str) -> bool:
        if self.sql_tab.is_running or not self.ctx.worker.wait_for_idle():
            self.statusBar().showMessage(self.cloud.t("Önce uzak sorgunun bitmesini bekleyin.",
                                                      "Wait for the remote query to finish."), 5000)
            return False
        if not self.ctx.db.has_unsaved_changes:
            return True
        answer = QMessageBox.question(
            self, title, ui_text("This requires writing all pending changes first. Write them now?"))
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            self.ctx.db.commit()
        except DatabaseError as exc:
            self._error(title, exc)
            return False
        return True

    def compact_database(self) -> None:
        """Run VACUUM (Tools > Compact Database)."""
        if not self._commit_first(ui_text("Compact Database")):
            return
        try:
            before, after = tools.compact_database(self.ctx.db)
        except DatabaseError as exc:
            self._error(ui_text("Compact Database"), exc)
            return
        QMessageBox.information(self, ui_text("Compact Database"),
                                ui_text("Database compacted. {} → {} bytes").format(before, after))

    def run_check(self, kind: str) -> None:
        """Run an integrity or foreign key check and show the result."""
        try:
            if kind == "integrity":
                lines = tools.integrity_check(self.ctx.db)
            elif kind == "quick":
                lines = tools.quick_check(self.ctx.db)
            else:
                rows = tools.foreign_key_check(self.ctx.db)
                lines = [f"Table {t}, rowid {r}: missing row in {p} (foreign key #{i})"
                         for t, r, p, i in rows] or ["ok"]
        except DatabaseError as exc:
            self._error(ui_text("Check"), exc)
            return
        title = {"integrity": ui_text("Integrity Check"), "quick": ui_text("Quick Integrity Check")}.get(kind, ui_text("Foreign-Key Check"))
        text = "\n".join(lines[:200])
        if lines == ["ok"]:
            QMessageBox.information(self, title, ui_text("No problems found (result: ok)."))
        else:
            QMessageBox.warning(self, title, ui_text("{} problems found").format(len(lines)) + "\n\n" + text)

    def optimize(self) -> None:
        """Run PRAGMA optimize."""
        try:
            tools.optimize(self.ctx.db)
        except DatabaseError as exc:
            self._error(ui_text("Optimize"), exc)
            return
        self.statusBar().showMessage(ui_text("Optimize finished."), 4000)

    def go_to_row(self) -> None:
        """Ask for a row number in the Browse Data tab."""
        self.tabs.setCurrentIndex(TAB_BROWSE)
        self.browse_tab.ask_go_to_row()

    # ---------------------------------------------------------- settings
    def _capture_labels(self):
        # Bind static controls once, before a database or SQL file can supply text.
        # Do not translate column names, editor contents, paths or user tab titles.
        self._labels = []
        for action in self.actions.values():
            if action.statusTip():
                self._labels.extend((action, prop, action.statusTip()) for prop in ("toolTip", "statusTip"))
        for widget in self.findChildren(QToolButton) + self.findChildren(QPushButton):
            if widget.toolTip() in i18n.TR:
                self._labels.append((widget, "toolTip", widget.toolTip()))
        for cls, prop in ((QAction, "text"), (QMenu, "title"), (QPushButton, "text"),
                          (QLabel, "text"), (QDockWidget, "windowTitle")):
            for widget in self.findChildren(cls):
                key = widget.property(prop)
                if key in i18n.TR and widget not in (self.structure_tab.hint, self.plot_dock.hint,
                                                     self.edit_cell_dock.info_label):
                    self._labels.append((widget, prop, key))
        self._tab_keys = [self.tabs.tabText(i) for i in range(self.tabs.count())]

    def change_language(self, code):
        self.settings.language = code
        self._retranslate()
        self.plot_dock.draw()

    def _retranslate(self):
        from sqlite_workbench.ui.docks.plot_dock import PLOT_TYPES, ROW_NUMBER
        i18n.configure(QApplication.instance(), self.settings.language)
        self.cloud.refresh()
        for widget, prop, key in self._labels:
            widget.setProperty(prop, ui_text(key))
        for i, key in enumerate(self._tab_keys):
            self.tabs.setTabText(i, ui_text(key))
        for name, button in self.structure_tab.buttons.items():
            button.setText(self.actions[name].text().replace("&", "").rstrip("."))
        self.structure_tab._refresh_start()
        self.structure_tab._update_actions()
        for tree in (self.structure_tab.tree, self.schema_dock.tree):
            tree.retranslate()
        self.browse_tab.search.setPlaceholderText(ui_text("Search all columns"))
        for box in self.browse_tab.findChildren(QLineEdit, "filterEdit"):
            box.setPlaceholderText(ui_text("Filter"))
        for combo, keys in ((self.theme_combo, ("Light", "Dark")),
                            (self.plot_dock.type_combo, PLOT_TYPES),
                            (self.plot_dock.x_combo, (ROW_NUMBER,)),
                            (self.edit_cell_dock.mode_combo, ("Text", "Binary", "Image")),
                            (self.sql_log_dock.source_combo, ("User", "Application"))):
            for i, key in enumerate(keys[:combo.count()]):
                combo.setItemText(i, ui_text(key))
        self.edit_cell_dock._update_info()
        self.plot_dock.draw()
        if not self.plot_dock._column_names():
            self.plot_dock.hint.setText(ui_text("Run a query or open a table to plot data."))
        self.language_combo.blockSignals(True)
        self.language_combo.setCurrentIndex(self.language_combo.findData(self.settings.language))
        self.language_combo.blockSignals(False)

    def show_preferences(self) -> None:
        """Show the Preferences dialog and apply the new settings."""
        if PreferencesDialog(self.settings, self).exec():
            self._retranslate()
            self.apply_settings()

    def apply_settings(self) -> None:
        """Apply theme, fonts and display options from the settings."""
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, self.settings.theme, self.settings.font_size)
        DisplayOptions.null_text = self.settings.null_text
        self.theme_combo.setCurrentIndex(self.theme_combo.findData(self.settings.theme))
        self.sql_tab.apply_settings(self.settings.theme == "dark", self.settings.editor_font_size)
        self.browse_tab.view.viewport().update()
        self.plot_dock.draw()
        self.ctx.settings_changed.emit()

    def reset_layout(self) -> None:
        """Put all docks back to their default places."""
        self.restoreState(self._default_layout)
        for dock in (self.edit_cell_dock, self.plot_dock, self.schema_dock, self.sql_log_dock):
            dock.show()
        self.edit_cell_dock.raise_()

    def show_about(self) -> None:
        """Show the About box."""
        QMessageBox.about(
            self, ui_text("About {}").format(APP_NAME),
            f"<h3>{APP_NAME} {__version__}</h3>" + ui_text(
                "SQLite desktop browser built with Python and PySide6. Python Programming team project. MIT License."))

    # ---------------------------------------------------------- events
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        """Accept files dragged onto the window."""
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        """Open a dropped database/project, import a CSV, or load an SQL file."""
        files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not files:
            return
        path = files[0]
        suffix = Path(path).suffix.lower()
        event.acceptProposedAction()
        if suffix in (".csv", ".tsv") and self.ctx.db.is_open and not self.ctx.db.read_only and self.ctx.db.capabilities.csv_import:
            self.import_csv(path)
        elif suffix == ".sql":
            self.tabs.setCurrentIndex(TAB_SQL)
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            self.sql_tab.new_tab(text, Path(path).name, path)
        else:
            self.open_database(path)

    def _confirm_editors(self):
        buttons = QMessageBox.StandardButton
        dock = self.edit_cell_dock
        for pending, title, apply in (
            (lambda: dock.editable and dock._dirty, ui_text("Edit Cell"), dock.apply),
            (lambda: not self.ctx.is_remote and self.ctx.db.is_open and not self.ctx.db.read_only and self.pragmas_tab.changed_values(),
             ui_text("Edit Pragmas"), self.pragmas_tab.save),
        ):
            if not pending():
                continue
            answer = QMessageBox.question(
                self, title, self.cloud.t("Uygulanmamış düzenlemeler var. Şimdi uygulansın mı?",
                                          "You have unapplied edits. Apply them now?"),
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel)
            if answer == buttons.Save:
                apply()
                if pending():
                    return False
            elif answer != buttons.Discard:
                return False
        return True

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Ask about unsaved changes and remember the window layout."""
        if self.cloud.job or self.sql_tab.is_running or not self.ctx.worker.wait_for_idle():
            event.ignore()
            self.cloud.status(self.cloud.t("İşlem sürüyor. Tamamlanınca tekrar kapatın.",
                                           "Operation in progress. Close again once it finishes."))
            return
        if not self.cloud.exit_ready:
            if not self._confirm_editors() or not self.sql_tab.confirm_sql() or not self.maybe_save(on_exit=True):
                event.ignore()
                return
            if not self.cloud.confirm_exit():
                event.ignore()
                return
        self.cloud.timer.stop()
        self.settings.save_window_state(self.saveGeometry(), self.saveState())
        self.ctx.worker.shutdown()
        self.ctx.db.close()
        event.accept()
