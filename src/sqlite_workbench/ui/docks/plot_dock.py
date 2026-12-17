"""The "Plot" dock: draw columns of the current table or query with matplotlib."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from typing import Any

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

PLOT_TYPES = ("Line", "Scatter", "Bar")
ROW_NUMBER = ui_text("<row number>")


def to_number(value: Any) -> float | None:
    """Convert a cell value to a float for plotting (None if it is not numeric)."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


class PlotDock(QDockWidget):
    """Choose an X column and one or more Y columns, then draw a chart."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(ui_text("Plot"), parent)
        self.setObjectName("PlotDock")
        self._model: Any = None
        self._selection = {}
        self._source = None

        self.x_combo = QComboBox()
        self.y_list = QListWidget()
        self.y_list.setMaximumHeight(110)
        self.type_combo = QComboBox()
        self.type_combo.addItems([ui_text(kind) for kind in PLOT_TYPES])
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
        splitter.setSizes([180, 320])
        self.setWidget(splitter)

    def set_model(self, model: Any) -> None:
        """Use the columns of a TableModel or ResultModel as the data source."""
        if self._source is not None:
            self._selection[self._source] = (self.x_combo.currentIndex(), self._checked_y())
        self._model = model
        names = self._column_names()
        self._source = (getattr(model, "table", None), tuple(names))
        x, checked = self._selection.get(self._source, (0, []))
        self.x_combo.blockSignals(True)
        self.y_list.blockSignals(True)
        self.x_combo.clear()
        self.x_combo.addItem(ROW_NUMBER)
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
        self.draw()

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
        self.figure.clear()
        dark = self.palette().window().color().lightness() < 128
        ink = "#dce6f8" if dark else "#263550"
        background = "#192536" if dark else "#ffffff"
        self.figure.set_facecolor(background)
        y_columns = self._checked_y()
        if self._model is None or not y_columns or not self.isVisible():
            self.canvas.draw_idle()
            return
        axes = self.figure.add_subplot(111)
        axes.set_facecolor(background)
        axes.tick_params(colors=ink, labelsize=8)
        axes.xaxis.label.set_color(ink)
        axes.yaxis.label.set_color(ink)
        for spine in axes.spines.values():
            spine.set_visible(False)
        axes.set_prop_cycle(color=["#29b8ab", "#638bf8", "#ff9f55", "#bd82ef"])
        x_index = self.x_combo.currentIndex() - 1  # -1 = row number
        x_raw = self._model.column_values(x_index) if x_index >= 0 else None
        names = self._column_names()
        kind = PLOT_TYPES[self.type_combo.currentIndex()]
        numeric_x = True
        for position, column in enumerate(y_columns):
            y_values = [to_number(v) for v in self._model.column_values(column)]
            xs = list(range(1, len(y_values) + 1)) if x_raw is None else x_raw
            points = [(x, y) for x, y in zip(xs, y_values) if y is not None and x is not None]
            if not points:
                continue
            x_data = [p[0] for p in points]
            y_data = [p[1] for p in points]
            numeric_x = all(to_number(x) is not None for x in x_data)
            if numeric_x:
                x_data = [to_number(x) for x in x_data]
            label = names[column]
            if kind == "Scatter":
                axes.scatter(x_data, y_data, label=label, s=12)
            elif kind == "Bar":
                width = 0.8 / len(y_columns)
                positions = list(range(len(x_data)))
                axes.bar([p + position * width for p in positions], y_data, width=width, label=label)
                step = max(1, len(x_data) // 20)
                axes.set_xticks(positions[::step])
                axes.set_xticklabels([f"{x:g}" if numeric_x else str(x) for x in x_data][::step], rotation=45, ha="right")
            else:
                axes.plot(x_data, y_data, label=label, marker="." if len(x_data) < 100 else None)
        axes.set_xlabel(self.x_combo.currentText())
        if len(y_columns) > 1:
            axes.legend()
        else:
            axes.set_ylabel(names[y_columns[0]])
        if kind != "Bar" and not numeric_x:
            axes.tick_params(axis="x", labelrotation=45)
        axes.set_axisbelow(True)
        axes.grid(True, axis="y", color=ink, alpha=0.16)
        self.canvas.draw_idle()

    def save_image(self) -> None:
        """Save the chart as PNG, SVG or PDF."""
        path, _ = QFileDialog.getSaveFileName(self, "Save plot", "plot.png",
                                              "PNG image (*.png);;SVG image (*.svg);;PDF file (*.pdf)")
        if path:
            self.figure.savefig(path, dpi=150)
