"""The Preferences dialog."""

from __future__ import annotations

from sqlite_workbench.utils.i18n import label as ui_text

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.utils.settings import Settings


class PreferencesDialog(QDialog):
    """Theme, font sizes, NULL text and the default directory."""

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle(ui_text("Preferences"))
        self.resize(480, 260)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem(ui_text("Light"), "light")
        self.theme_combo.addItem(ui_text("Dark"), "dark")
        self.theme_combo.setCurrentIndex(max(self.theme_combo.findData(settings.theme), 0))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(0, 24)
        self.font_spin.setSpecialValueText(ui_text("System default"))
        self.font_spin.setValue(settings.font_size)
        self.editor_font_spin = QSpinBox()
        self.editor_font_spin.setRange(6, 32)
        self.editor_font_spin.setValue(settings.editor_font_size)
        self.null_edit = QLineEdit(settings.null_text)
        self.dir_edit = QLineEdit(settings.default_directory)
        browse = QPushButton("...")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._choose_directory)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(browse)

        form = QFormLayout()
        self.language = QComboBox()
        self.language.addItem("Türkçe", "tr")
        self.language.addItem("English", "en")
        self.language.setCurrentIndex(self.language.findData(settings.language))
        form.addRow(ui_text("Language (restart):"), self.language)
        form.addRow(ui_text("Theme:"), self.theme_combo)
        form.addRow(ui_text("Application font size:"), self.font_spin)
        form.addRow(ui_text("SQL editor font size:"), self.editor_font_spin)
        form.addRow(ui_text("Text for NULL values:"), self.null_edit)
        form.addRow(ui_text("Default location:"), dir_row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addStretch()
        layout.addWidget(buttons)

    def _choose_directory(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Default location", self.dir_edit.text())
        if folder:
            self.dir_edit.setText(folder)

    def accept(self) -> None:  # noqa: D102 - Qt override
        self.settings.language = self.language.currentData()
        self.settings.theme = self.theme_combo.currentData()
        self.settings.font_size = self.font_spin.value()
        self.settings.editor_font_size = self.editor_font_spin.value()
        self.settings.null_text = self.null_edit.text() or "NULL"
        self.settings.default_directory = self.dir_edit.text()
        super().accept()
