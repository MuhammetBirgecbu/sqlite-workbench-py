"""The "Plot" dock: draw columns of the current table or query with matplotlib."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from decimal import Decimal
from typing import Any
from math import isfinite
from sqlite_workbench.core.database import DatabaseError

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.collections import PolyCollection
from matplotlib.figure import Figure
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

PLOT_TYPES = ("Line", "Scatter", "Bar")
ROW_NUMBER = "<row number>"
# axes.bar() creates one object per bar, which takes seconds for thousands of them.
MAX_BAR_PATCHES = 300
# Charts of more rows are drawn after a short pause, so that typing in the search box
# or switching tables does not wait for a chart that is replaced a moment later.
INSTANT_ROWS = 300
DRAW_DELAY_MS = 250


def to_number(value: Any) -> float | None:
    """Convert a cell value to a float for plotting (None if it is not numeric)."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, Decimal):  # NUMERIC/DECIMAL, SUM() and AVG() of remote engines
        return float(value) if value.is_finite() else None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value)
            return number if isfinite(number) else None
        except ValueError:
            return None
    return None


class SeriesList(QListWidget):
    """A click anywhere on the series toggles it, including the indicator."""

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and event.button() == Qt.MouseButton.LeftButton:
            self.setCurrentItem(item)
            item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked
                               else Qt.CheckState.Checked)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PlotDock(QDockWidget):
    """Choose an X column and one or more Y columns, then draw a chart."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(ui_text("Plot"), parent)
        self.setObjectName("PlotDock")
        self._model: Any = None
        self._selection = {}
        self._source = None
        self._draw_timer = QTimer(self)
        self._draw_timer.setSingleShot(True)
        self._draw_timer.setInterval(DRAW_DELAY_MS)
        self._draw_timer.timeout.connect(self.draw)

        self.x_combo = QComboBox()
        self.y_list = SeriesList()
        self.y_list.setMaximumHeight(110)
        self.type_combo = QComboBox()
        self.type_combo.addItems([ui_text(kind) for kind in PLOT_TYPES])
        self.type_combo.setCurrentIndex(PLOT_TYPES.index("Bar"))
        draw_button = QPushButton(ui_text("Draw"))
        draw_button.clicked.connect(self.draw)
        save_button = QPushButton(ui_text("Save image..."))
        save_button.clicked.connect(self.save_image)
        for widget in (self.x_combo, self.type_combo):
            widget.currentIndexChanged.connect(lambda _i: self.draw())
        self.y_list.itemChanged.connect(lambda _item: self.draw())

        options = QWidget()
        form = QFormLayout(options)
        form.addRow(ui_text("X axis:"), self.x_combo)
        form.addRow(ui_text("Y axis:"), self.y_list)
        form.addRow(ui_text("Type:"), self.type_combo)
        buttons = QHBoxLayout()
        buttons.addWidget(draw_button)
        buttons.addWidget(save_button)
        form.addRow(buttons)
        self.save_button = save_button
        self.hint = QLabel(ui_text("Run a query or open a table to plot data."))
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        self.save_button.setEnabled(False)

        self.figure = Figure(figsize=(5, 3), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        plot_area = QWidget()
        plot_layout = QVBoxLayout(plot_area)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.addWidget(NavigationToolbar2QT(self.canvas, plot_area))
        plot_layout.addWidget(self.canvas)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(options)
        splitter.addWidget(plot_area)
        splitter.setSizes([238, 320])
        self.setWidget(splitter)

    def set_model(self, model: Any, lazy: bool = False) -> None:
        """Use the columns of a TableModel or ResultModel as the data source.

        With ``lazy`` a chart of many rows is drawn a moment later.
        """
        if self._source is not None:
            if self._checked_y():
                self._selection[self._source] = (self.x_combo.currentIndex(), self._checked_y())
            else:
                self._selection.pop(self._source, None)
        self._model = model
        names = self._column_names()
        self._source = (getattr(model, "table", None), tuple(names))
        if self._source in self._selection:
            x, checked = self._selection[self._source]
        else:
            x, checked = self.suggest_axes(names)
        self.x_combo.blockSignals(True)
        self.y_list.blockSignals(True)
        self.x_combo.clear()
        self.x_combo.addItem(ui_text(ROW_NUMBER))
        self.x_combo.addItems(names)
        self.x_combo.setCurrentIndex(x)
        self.y_list.clear()
        for i, name in enumerate(names):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if i in checked else Qt.CheckState.Unchecked)
            self.y_list.addItem(item)
        self.x_combo.blockSignals(False)
        self.y_list.blockSignals(False)
        if lazy and names and model.rowCount() > INSTANT_ROWS:
            self._draw_timer.start()
        else:
            self.draw()

    @property
    def is_shown(self) -> bool:
        """False while hidden *or behind another dock tab*, where isVisible() is still True."""
        return self.isVisible() and not self.visibleRegion().isEmpty()

    def suggest_axes(self, names):
        if not names or not self._model.rowCount():
            return 0, []
        sample = range(min(self._model.rowCount(), 100))
        numeric = [i for i in range(len(names)) if any(
            to_number(self._model.raw_value(r, i)) is not None for r in sample)]
        if not numeric:
            return 0, []
        values = [i for i in numeric if names[i].lower() in
                  ("gelir", "revenue", "price", "fiyat", "amount", "tutar", "total", "toplam")]
        y = next(iter(values), next((i for i in numeric if i != 0), numeric[0]))
        options = [i for i in range(len(names)) if i != y]
        x = next((i for i in options if names[i].lower() in
                  ("ay", "month", "year", "yıl", "date", "tarih", "title", "name")),
                 next(iter(options), -1))
        return x + 1, [y]

    def _column_names(self) -> list[str]:
        if self._model is None:
            return []
        columns = getattr(self._model, "columns", [])
        return [c if isinstance(c, str) else c.name for c in columns]

    def _checked_y(self) -> list[int]:
        return [i for i in range(self.y_list.count())
                if self.y_list.item(i).checkState() == Qt.CheckState.Checked]

    def draw(self) -> None:
        """Redraw the chart from the current selection."""
        self._draw_timer.stop()
        if not self.is_shown and self._column_names():
            return  # drawn by visibilityChanged as soon as somebody looks at it
        self.figure.clear()
        dark = self.palette().window().color().lightness() < 128
        ink = "#dce6f8" if dark else "#263550"
        background = "#192536" if dark else "#ffffff"
        self.figure.set_facecolor(background)
        y_columns = self._checked_y()
        self.save_button.setEnabled(False)
        if not self._column_names() or not self._model.rowCount():
            self.hint.setText(ui_text("Run a query or open a table to plot data."))
            self.canvas.draw_idle()
            return
        if not y_columns:
            self.hint.setText(ui_text("Click a numeric Y column, e.g. Revenue."))
            self.canvas.draw_idle()
            return
        x_index = self.x_combo.currentIndex() - 1
        names = self._column_names()
        indices = ([x_index] if x_index >= 0 else []) + y_columns
        if hasattr(self._model, "plot_rows"):
            try:
                rows = self._model.plot_rows(indices)
            except DatabaseError as exc:
                self.hint.setText(str(exc))
                self.canvas.draw_idle()
                return
        else:
            rows = list(zip(*(self._model.column_values(i) for i in indices)))
        truncated = len(rows) > 10000
        rows = rows[:10000]
        x_raw = [r[0] for r in rows] if x_index >= 0 else list(range(1, len(rows)+1))
        kind = PLOT_TYPES[self.type_combo.currentIndex()]
        valid_x = [x for x in x_raw if x is not None]
        numeric_x = all(to_number(x) is not None for x in valid_x)
        series = []
        skipped = []
        for k, col in enumerate(y_columns):
            points = []
            for i, (x, row) in enumerate(zip(x_raw, rows)):
                y = to_number(row[k + int(x_index >= 0)])
                if x is not None and y is not None and isfinite(y):
                    points.append((i, to_number(x) if numeric_x else str(x), y))
            if points:
                series.append((names[col], points))
            else:
                skipped.append(names[col])
        if not series:
            self.hint.setText(ui_text("No numeric Y values. Use a date or label for X and a number for Y."))
            self.canvas.draw_idle()
            return
        self.figure.clear()  # a remote query lets other events in, which may have drawn already
        self.save_button.setEnabled(True)
        info = ui_text("First 10,000 rows") if truncated else ui_text("{} rows").format(len(rows))
        self.hint.setText(info + " · Y = " + ", ".join(name for name, _ in series)
                          + (ui_text(" · Skipped: ") + ", ".join(skipped) if skipped else ""))
        axes = self.figure.add_subplot(111)
        axes.set_facecolor(background)
        axes.tick_params(colors=ink, labelsize=8)
        axes.xaxis.label.set_color(ink)
        axes.yaxis.label.set_color(ink)
        for spine in axes.spines.values():
            spine.set_visible(False)
        axes.set_prop_cycle(color=["#29b8ab", "#638bf8", "#ff9f55", "#bd82ef"])
        for position, (label, points) in enumerate(series):
            indices_x, x_data, y_data = zip(*points)
            if kind == "Scatter":
                axes.scatter(x_data, y_data, label=label, s=12)
            elif kind == "Bar":
                width = 0.8 / len(series)
                offset = (position - (len(series)-1)/2) * width
                self._draw_bars(axes, [i + offset for i in indices_x], y_data, width, label)
                ticks = list(range(0, len(rows), max(1, (len(rows)+11)//12)))
                axes.set_xticks(ticks)
                axes.set_xticklabels([str(x_raw[i])[:24] for i in ticks], rotation=45, ha="right")
            else:
                axes.plot(x_data, y_data, label=label, marker="." if len(x_data) < 100 else None)
        axes.set_xlabel(self.x_combo.currentText())
        if len(series) > 1:
            axes.legend(facecolor=background, labelcolor=ink)
        else:
            axes.set_ylabel(series[0][0])
        if kind != "Bar" and not numeric_x:
            axes.tick_params(axis="x", labelrotation=45)
            axes.set_xticks(axes.get_xticks()[::max(1, (len(valid_x)+9)//10)])
        axes.set_axisbelow(True)
        axes.grid(True, axis="y", color=ink, alpha=0.16)
        self.canvas.draw_idle()

    @staticmethod
    def _draw_bars(axes, centers, heights, width, label) -> None:
        if len(centers) <= MAX_BAR_PATCHES:
            axes.bar(centers, heights, width=width, label=label)
            return
        # The same rectangles as one object
        corners = np.zeros((len(centers), 4, 2))
        corners[:, :2, 0] = np.asarray(centers)[:, None] - width / 2
        corners[:, 2:, 0] = np.asarray(centers)[:, None] + width / 2
        corners[:, 1:3, 1] = np.asarray(heights)[:, None]
        color = axes._get_patches_for_fill.get_next_color()
        bars = PolyCollection(corners, facecolors=color, linewidths=0, label=label)
        bars.sticky_edges.y.append(0)
        axes.add_collection(bars)
        axes.autoscale_view()

    def save_image(self) -> None:
        """Save the chart as PNG, SVG or PDF."""
        path, _ = QFileDialog.getSaveFileName(self, ui_text("Save plot"), "plot.png",
                                              "PNG image (*.png);;SVG image (*.svg);;PDF file (*.pdf)")
        if path:
            self.figure.savefig(path, dpi=150)
