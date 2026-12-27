"""The "Database Structure" tab: a tree of all schema objects."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.core.database import Database, DatabaseError
from sqlite_workbench.core.remote import RemoteDatabase
from sqlite_workbench.core.schema import create_statement
from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.schema_tree import ROLE_NAME, ROLE_PARENT, ROLE_TYPE, SchemaTree


class StructureTab(QWidget):
    """Shows the schema and offers create/modify/delete actions."""

    browse_requested = Signal(str)
    """The user wants to see the data of a table or view."""
    export_csv_requested = Signal(str)
    """The user wants to export one table as CSV."""

    def __init__(self, ctx: AppContext, actions: dict[str, QAction], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.actions = actions
        self.toolbar = QToolBar()
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.ddl_actions: list[QAction] = []
        for name in ("create_table", "create_index", "modify_table", "delete_object"):
            self.ddl_actions.append(actions[name])
            self.toolbar.addAction(actions[name])
        self.schema_label = QLabel(ui_text("Schema:"))
        self.schema_combo = QComboBox()
        self.schema_combo.setMinimumWidth(140)
        self.schema_combo.currentTextChanged.connect(self._on_schema_selected)
        self.schema_label_action = self.toolbar.addWidget(self.schema_label)
        self.schema_combo_action = self.toolbar.addWidget(self.schema_combo)
        self.schema_label_action.setVisible(False)
        self.schema_combo_action.setVisible(False)

        self.tree = SchemaTree(show_schema_column=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.toolbar)
        self.start = QWidget()
        intro = QVBoxLayout(self.start)
        intro.addStretch()
        self.logo = QLabel()
        self.logo.setPixmap(QGuiApplication.windowIcon().pixmap(96, 96))
        self.logo.setAccessibleName("SQLite Workbench")
        intro.addWidget(self.logo, alignment=Qt.AlignmentFlag.AlignHCenter)
        intro.addWidget(QLabel("<h2>SQLite Workbench</h2>"), alignment=Qt.AlignmentFlag.AlignHCenter)
        self.hint = QLabel()
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)
        intro.addWidget(self.hint)
        row = QHBoxLayout()
        row.addStretch()
        self.buttons = {}
        for name in ("new_db", "open_db", "connect_db", "create_table", "import_sql"):
            if name not in actions:
                continue
            button = QPushButton(actions[name].text().replace("&", "").rstrip("."))
            button.clicked.connect(lambda checked=False, key=name: actions[key].trigger())
            self.buttons[name] = button
            row.addWidget(button)
        self.buttons["new_db"].setObjectName("primary")
        row.addStretch()
        intro.addLayout(row)
        intro.addStretch()
        layout.addWidget(self.start)
        layout.addWidget(self.tree)
        self._refresh_start()
        ctx.schema_changed.connect(self._refresh_start)
        ctx.connection_changed.connect(self._refresh_schemas)
        self.tree.customContextMenuRequested.connect(self._show_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.currentItemChanged.connect(lambda *_: self._update_actions())
        ctx.schema_changed.connect(lambda: self.tree.load(ctx.schema))

    def _refresh_schemas(self) -> None:
        show = self.ctx.db.is_open and self.ctx.db.capabilities.schemas
        self.schema_label_action.setVisible(show)
        self.schema_combo_action.setVisible(show)
        if not show or not isinstance(self.ctx.db, RemoteDatabase):
            self.schema_combo.blockSignals(True)
            self.schema_combo.clear()
            self.schema_combo.blockSignals(False)
            return
        try:
            names = self.ctx.run(self.ctx.db.list_schemas)
        except DatabaseError:
            names = []
        current = self.ctx.db.current_schema or ""
        if current and current not in names:
            names = [current, *names]
        self.schema_combo.blockSignals(True)
        self.schema_combo.clear()
        self.schema_combo.addItems(names)
        if current:
            self.schema_combo.setCurrentText(current)
        self.schema_combo.blockSignals(False)

    def _on_schema_selected(self, schema: str) -> None:
        if not schema or not isinstance(self.ctx.db, RemoteDatabase):
            return
        if schema == self.ctx.db.current_schema:
            return
        try:
            self.ctx.run(lambda: self.ctx.db.set_schema(schema))
        except DatabaseError as exc:
            QMessageBox.warning(self, ui_text("Schema"), str(exc))
            self._refresh_schemas()
            return
        self.ctx.refresh_schema()

    def _refresh_start(self):
        opened = self.ctx.db.is_open
        empty = not opened or (self.ctx.schema is not None and not self.ctx.table_and_view_names())
        self.start.setVisible(empty)
        self.tree.setVisible(not empty)
        if opened and self.ctx.db.read_only:
            message = "This database is empty and read-only."
        elif opened:
            message = "Database ready. Create a table or run CREATE TABLE in the SQL tab."
        else:
            message = "Create a .db file or open an existing SQLite database."
        self.hint.setText(ui_text(message))
        for name, button in self.buttons.items():
            if name in ("new_db", "open_db", "connect_db"):
                button.setVisible(not opened or self.ctx.db.read_only)
            else:
                button.setVisible(opened and not self.ctx.db.read_only and self.ctx.db.capabilities.alter_table)

    def selected_object(self) -> tuple[str, str] | None:
        """``(type, name)`` of the selected object, if any."""
        return self.tree.selected_object()

    def _update_actions(self) -> None:
        selected = self.selected_object()
        self.schema_combo.setEnabled(not self.ctx.sql_running)
        can_alter = self.ctx.db.is_open and not self.ctx.db.read_only and self.ctx.db.capabilities.alter_table
        for act in self.ddl_actions:
            act.setVisible(not self.ctx.db.is_open or self.ctx.db.capabilities.alter_table)
        self.actions["modify_table"].setEnabled(can_alter and bool(selected) and selected[0] == "table")
        kind = selected[0].title() if selected else ui_text("Object")
        self.actions["delete_object"].setText(ui_text("&Delete {}...").format(ui_text(kind)))
        self.actions["delete_object"].setEnabled(can_alter and bool(selected))

    def _on_double_click(self) -> None:
        selected = self.selected_object()
        if selected and selected[0] in ("table", "view"):
            self.browse_requested.emit(selected[1])

    def _show_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        obj_type = item.data(0, ROLE_TYPE)
        name = item.data(0, ROLE_NAME)
        if obj_type == "column":
            obj_type, name = item.parent().data(0, ROLE_TYPE), item.data(0, ROLE_PARENT)
        menu = QMenu(self)
        if obj_type in ("table", "view"):
            menu.addAction(ui_text("Browse Table"), lambda: self.browse_requested.emit(name))
        if obj_type != "group":
            menu.addAction(ui_text("Copy Name"), lambda: QGuiApplication.clipboard().setText(name))
            menu.addAction(ui_text("Copy Create statement"), lambda: self._copy_create(name))
        if self.ctx.db.capabilities.alter_table:
            if obj_type != "group":
                menu.addSeparator()
            menu.addAction(self.actions["create_table"])
            menu.addAction(self.actions["create_index"])
            if obj_type == "table":
                menu.addAction(self.actions["modify_table"])
            if obj_type != "group":
                menu.addAction(self.actions["delete_object"])
        if obj_type in ("table", "view"):
            menu.addSeparator()
            menu.addAction(ui_text("Export as CSV file..."), lambda: self.export_csv_requested.emit(name))
        self._update_actions()
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _copy_create(self, name: str) -> None:
        sql = ""
        if self.ctx.schema is not None:
            for group in (self.ctx.schema.tables, self.ctx.schema.views,
                          self.ctx.schema.indexes, self.ctx.schema.triggers):
                for obj in group:
                    if obj.name.lower() == name.lower() and obj.sql:
                        sql = obj.sql
                        break
        if not sql and isinstance(self.ctx.db, Database):
            sql = create_statement(self.ctx.db, name) or ""
        QGuiApplication.clipboard().setText((sql.rstrip(";") + ";") if sql else "")
