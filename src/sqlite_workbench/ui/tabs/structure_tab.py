"""The "Database Structure" tab: a tree of all schema objects."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QMenu, QToolBar, QVBoxLayout, QWidget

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
        toolbar = QToolBar()
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for name in ("create_table", "create_index", "modify_table", "delete_object"):
            toolbar.addAction(actions[name])
        self.tree = SchemaTree(show_schema_column=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(toolbar)
        layout.addWidget(self.tree)
        self.tree.customContextMenuRequested.connect(self._show_menu)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.currentItemChanged.connect(lambda *_: self._update_actions())
        ctx.schema_changed.connect(lambda: self.tree.load(ctx.schema))

    def selected_object(self) -> tuple[str, str] | None:
        """``(type, name)`` of the selected object, if any."""
        return self.tree.selected_object()

    def _update_actions(self) -> None:
        selected = self.selected_object()
        writable = self.ctx.db.is_open and not self.ctx.db.read_only
        self.actions["modify_table"].setEnabled(writable and bool(selected) and selected[0] == "table")
        kind = selected[0].title() if selected else ui_text("Object")
        self.actions["delete_object"].setText(ui_text("&Delete {}...").format(ui_text(kind)))
        self.actions["delete_object"].setEnabled(writable and bool(selected))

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
        sql = create_statement(self.ctx.db, name) or ""
        QGuiApplication.clipboard().setText(sql.rstrip(";") + ";")
