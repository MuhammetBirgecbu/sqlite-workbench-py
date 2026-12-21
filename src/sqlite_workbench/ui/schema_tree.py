"""Tree widget listing tables, indexes, views and triggers with their columns."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QStyle, QTreeWidget, QTreeWidgetItem, QWidget

from sqlite_workbench.core.schema import Column, Schema, SchemaObject

ROLE_TYPE = Qt.ItemDataRole.UserRole  # "table", "view", "index", "trigger", "column" or "group"
ROLE_NAME = Qt.ItemDataRole.UserRole + 1  # object name (for columns: the column name)
ROLE_PARENT = Qt.ItemDataRole.UserRole + 2  # for columns: the table/view they belong to


def one_line(sql: str | None) -> str:
    """Collapse a CREATE statement onto one line for the tree's Schema column."""
    return " ".join((sql or "").split())


class SchemaTree(QTreeWidget):
    """Shows a :class:`Schema`. Columns: Name, Type, Schema (CREATE statement)."""

    GROUPS = (("table", "Tables"), ("index", "Indices"), ("view", "Views"), ("trigger", "Triggers"))

    def __init__(self, show_schema_column: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        headers = [ui_text("Name"), ui_text("Type"), ui_text("Schema")] if show_schema_column else [ui_text("Name"), ui_text("Type")]
        self.setHeaderLabels(headers)
        self.setColumnCount(len(headers))
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setDragEnabled(True)  # names can be dragged into the SQL editor
        header = self.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 260)
        header.resizeSection(1, 140)
        header.setStretchLastSection(True)
        style = self.style()
        self._icons = {
            "group": style.standardIcon(QStyle.StandardPixmap.SP_DirIcon),
            "table": style.standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
            "view": style.standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView),
            "index": style.standardIcon(QStyle.StandardPixmap.SP_FileDialogListView),
            "trigger": style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay),
            "column": style.standardIcon(QStyle.StandardPixmap.SP_FileIcon),
        }

    def retranslate(self):
        headers = [ui_text(k) for k in ("Name", "Type", "Schema")]
        self.setHeaderLabels(headers[:self.columnCount()])
        for i in range(self.topLevelItemCount()):
            group = self.topLevelItem(i)
            title = dict(self.GROUPS)[group.data(0, ROLE_NAME)]
            group.setText(0, f"{ui_text(title)} ({group.childCount()})")

    def load(self, schema: Schema | None) -> None:
        """Rebuild the tree, keeping expanded groups/objects expanded."""
        expanded = self._expanded_keys()
        first_load = self.topLevelItemCount() == 0
        self.clear()
        if schema is None:
            return
        objects = {"table": schema.tables, "index": schema.indexes,
                   "view": schema.views, "trigger": schema.triggers}
        for obj_type, title in self.GROUPS:
            items = objects[obj_type]
            group = QTreeWidgetItem(self, [f"{ui_text(title)} ({len(items)})"])
            group.setIcon(0, self._icons["group"])
            group.setData(0, ROLE_TYPE, "group")
            group.setData(0, ROLE_NAME, obj_type)
            for obj in items:
                self._add_object(group, obj)
            expand_tables = first_load and obj_type == "table"
            group.setExpanded(expand_tables or ("group", obj_type) in expanded)
        self._restore_expanded(expanded)

    def _add_object(self, group: QTreeWidgetItem, obj: SchemaObject) -> None:
        item = QTreeWidgetItem(group, [obj.name, "", one_line(obj.sql)])
        item.setIcon(0, self._icons[obj.type])
        item.setData(0, ROLE_TYPE, obj.type)
        item.setData(0, ROLE_NAME, obj.name)
        item.setToolTip(2, obj.sql or "")
        for col in obj.columns:
            col_item = QTreeWidgetItem(item, [col.name, col.type, self._column_schema(col)])
            col_item.setIcon(0, self._icons["column"])
            col_item.setData(0, ROLE_TYPE, "column")
            col_item.setData(0, ROLE_NAME, col.name)
            col_item.setData(0, ROLE_PARENT, obj.name)

    @staticmethod
    def _column_schema(col: Column) -> str:
        """A short column description like ``"price" REAL NOT NULL DEFAULT 0``."""
        parts = [f'"{col.name}"', col.type]
        if col.not_null:
            parts.append("NOT NULL")
        if col.default is not None:
            parts.append(f"DEFAULT {col.default}")
        return " ".join(p for p in parts if p)

    def _expanded_keys(self) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        for i in range(self.topLevelItemCount()):
            group = self.topLevelItem(i)
            if group.isExpanded():
                keys.add(("group", group.data(0, ROLE_NAME)))
            for j in range(group.childCount()):
                child = group.child(j)
                if child.isExpanded():
                    keys.add((child.data(0, ROLE_TYPE), child.data(0, ROLE_NAME)))
        return keys

    def _restore_expanded(self, keys: set[tuple[str, str]]) -> None:
        for i in range(self.topLevelItemCount()):
            group = self.topLevelItem(i)
            for j in range(group.childCount()):
                child = group.child(j)
                if (child.data(0, ROLE_TYPE), child.data(0, ROLE_NAME)) in keys:
                    child.setExpanded(True)

    def selected_object(self) -> tuple[str, str] | None:
        """``(type, name)`` of the selected schema object; a selected column gives its table."""
        item = self.currentItem()
        if item is None:
            return None
        obj_type = item.data(0, ROLE_TYPE)
        if obj_type == "column":
            parent = item.parent()
            return parent.data(0, ROLE_TYPE), parent.data(0, ROLE_NAME)
        if obj_type == "group":
            return None
        return obj_type, item.data(0, ROLE_NAME)

    def mimeData(self, items: list[QTreeWidgetItem]):  # noqa: N802
        """Dragging an item drops its (quoted) name as plain text."""
        data = super().mimeData(items)
        names = [f'"{item.data(0, ROLE_NAME)}"' for item in items if item.data(0, ROLE_TYPE) != "group"]
        data.setText(", ".join(names))
        return data
