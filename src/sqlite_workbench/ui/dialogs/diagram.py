"""An interactive diagram built from the current SQLite schema."""
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QSize
from PySide6.QtGui import QColor, QBrush, QFont, QImage, QPainter, QPainterPath, QPen, QPdfWriter
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)
from sqlite_workbench.core.schema import foreign_keys, primary_key_columns
from sqlite_workbench.utils.i18n import label as tr


class TableNode(QGraphicsRectItem):
    WIDTH = 254

    def __init__(self, table, references, dark):
        super().__init__(0, 0, self.WIDTH, 50 + 26 * len(table.columns))
        self.edges = []
        self.ports = {}
        self.setBrush(QColor("#192638" if dark else "#ffffff"))
        self.setPen(QPen(QColor("#49627e" if dark else "#b4c7dc"), 1.2))
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        header = QGraphicsRectItem(0, 0, self.WIDTH, 36, self)
        header.setBrush(QColor("#105e68"))
        header.setPen(QPen(Qt.PenStyle.NoPen))
        self.text(table.name, 12, 7, "#ffffff", 11, True, 226)
        for i, col in enumerate(table.columns):
            y = 42 + 26 * i
            self.ports[col.name.lower()] = y + 9
            tags = ("PK" if col.pk else "") + (" FK" if col.name in references else "")
            self.text(tags.strip(), 9, y, "#26c9bb" if dark else "#06746c", 8, True, 44)
            self.text(col.name, 55, y, "#e1edfc" if dark else "#193047", 10, False, 116)
            self.text(col.type, 178, y, "#afc4dc" if dark else "#53657c", 8, False, 72)

    def text(self, value, x, y, color, size, bold, width):
        from PySide6.QtWidgets import QGraphicsSimpleTextItem
        from PySide6.QtGui import QFontMetrics
        font = QFont("Segoe UI", size)
        font.setBold(bold)
        text = QFontMetrics(font).elidedText(value, Qt.TextElideMode.ElideRight, width)
        item = QGraphicsSimpleTextItem(text, self)
        item.setToolTip(value)
        item.setFont(font)
        item.setBrush(QBrush(QColor(color)))
        item.setPos(x, y)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            for edge in self.edges:
                edge.update_path()
        return super().itemChange(change, value)


class Relation(QGraphicsPathItem):
    def __init__(self, child, source, parent, target):
        super().__init__()
        self.child, self.parent_node = child, parent
        self.source, self.target = source, target
        child.edges.append(self)
        parent.edges.append(self)
        self.setZValue(-1)
        self.setPen(QPen(QColor("#299f99"), 2))
        self.update_path()

    def update_path(self):
        a, b = self.child, self.parent_node
        right = b.x() > a.x()
        side = 1 if right else -1
        p = a.pos() + QPointF(a.WIDTH if right else 0, a.ports.get(self.source.lower(), 18))
        q = b.pos() + QPointF(0 if right else b.WIDTH, b.ports.get(self.target.lower(), 18))
        path = QPainterPath(p)
        if abs(a.x()-b.x()) < a.WIDTH:
            q.setX(b.x())
            side = 1
            path.cubicTo(p + QPointF(-85, 0), q + QPointF(-85, 0), q)
        else:
            mid = (p.x()+q.x()) / 2
            path.cubicTo(QPointF(mid, p.y()), QPointF(mid, q.y()), q)
        path.lineTo(q + QPointF(-9*side, -5))
        path.moveTo(q)
        path.lineTo(q + QPointF(-9*side, 5))
        self.setPath(path)


class Diagram(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("ER Diagram"))
        self.resize(1140, 660)
        self.scene = QGraphicsScene(self)
        self.view = QGraphicsView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        dark = ctx.settings.theme == "dark"
        self.scene.setBackgroundBrush(QColor("#101b2a" if dark else "#eef4fa"))
        self.nodes, self.edges = {}, []
        tables = ctx.schema.tables if ctx.schema else []
        links = {t.name.lower(): list(t.foreign_keys) for t in tables}
        levels = {}
        # Leave cycles in one column instead of recursively following them forever.
        for _ in tables:
            for name, keys in links.items():
                parents = [k.table.lower() for k in keys if k.table.lower() != name]
                if all(p in levels for p in parents):
                    levels[name] = max((levels[p] + 1 for p in parents), default=0)
        heights = defaultdict(int)
        # Align parent rows with the order of the child's foreign key fields.
        ranks = {}
        for t in tables:
            for fk in links[t.name.lower()]:
                ranks[fk.table.lower()] = next((c.cid for c in t.columns if c.name in fk.from_columns), 0)
        for t in sorted(tables, key=lambda item: ranks.get(item.name.lower(), 999)):
            name = t.name.lower()
            node = TableNode(t, {c for k in links[name] for c in k.from_columns}, dark)
            self.nodes[name] = node
            self.scene.addItem(node)
            level = levels.get(name, 0)
            node.setPos(level * 360, heights[level])
            heights[level] += node.rect().height() + 38
        for name, keys in links.items():
            for key in keys:
                parent_node = self.nodes.get(key.table.lower())
                if parent_node is None:
                    continue
                if all(key.to_columns):
                    targets = key.to_columns
                else:
                    ref_obj = ctx.schema.find(key.table) if ctx.schema else None
                    targets = (
                        [c.name for c in sorted((c for c in ref_obj.columns if c.pk > 0), key=lambda c: c.pk)]
                        if ref_obj is not None
                        else primary_key_columns(ctx.db, key.table)
                    )
                for source, target in zip(key.from_columns, targets):
                    edge = Relation(self.nodes[name], source, parent_node, target)
                    self.edges.append(edge)
                    self.scene.addItem(edge)
        row = QHBoxLayout()
        hint = tr("Drag tables to rearrange. Arrows point to referenced keys.") if self.edges else tr("No foreign keys. Add REFERENCES to connect tables.")
        row.addWidget(QLabel(f"{len(tables)} {tr('tables')} · {len(self.edges)} FK    {hint}"))
        row.addStretch()
        for title, slot in [("−", lambda: self.view.scale(.85,.85)), ("+", lambda: self.view.scale(1.18,1.18)),
                            (tr("Fit"), self.fit), (tr("Save diagram"), self.save)]:
            button = QPushButton(title)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.view)

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def bounds(self):
        return self.scene.itemsBoundingRect().adjusted(-28,-28,28,28)

    def fit(self):
        self.view.fitInView(self.bounds(), Qt.AspectRatioMode.KeepAspectRatio)

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Save diagram"), "schema.png",
                                               "PNG (*.png);;SVG (*.svg);;PDF (*.pdf)")
        if path:
            try:
                self.export(Path(path))
            except OSError as exc:
                QMessageBox.warning(self, tr("Save diagram"), str(exc))

    def export(self, path):
        rect = self.bounds()
        size = rect.size().toSize()
        size.scale(QSize(3600, 2800), Qt.AspectRatioMode.KeepAspectRatio)
        ext = path.suffix.lower()
        if ext == ".svg":
            device = QSvgGenerator()
            device.setFileName(str(path))
            device.setSize(size)
            device.setViewBox(QRectF(0,0,size.width(),size.height()))
        elif ext == ".pdf":
            device = QPdfWriter(str(path))
        else:
            device = QImage(size, QImage.Format.Format_RGB32)
            device.fill(self.scene.backgroundBrush().color())
        painter = QPainter(device)
        if not painter.isActive():
            raise OSError(str(path))
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.scene.render(painter, QRectF(), rect)
        finally:
            painter.end()
        if isinstance(device, QImage) and not device.save(str(path), "PNG"):
            raise OSError(str(path))
