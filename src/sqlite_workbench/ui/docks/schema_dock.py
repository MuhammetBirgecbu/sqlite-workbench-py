"""The "DB Schema" dock: a compact schema tree next to the other tabs."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtWidgets import QDockWidget, QWidget

from sqlite_workbench.ui.context import AppContext
from sqlite_workbench.ui.schema_tree import SchemaTree


class SchemaDock(QDockWidget):
    """Shows tables and columns; names can be dragged into the SQL editor."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(ui_text("DB Schema"), parent)
        self.setObjectName("SchemaDock")
        self.tree = SchemaTree(show_schema_column=False)
        self.setWidget(self.tree)
        ctx.schema_changed.connect(lambda: self.tree.load(ctx.schema))
