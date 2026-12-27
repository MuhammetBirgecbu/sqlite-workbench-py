"""Dialogs for unlocking and setting SQLCipher database passphrases."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from sqlite_workbench.utils.i18n import label as ui_text


class UnlockDialog(QDialog):
    """Prompt for the passphrase and SQLCipher compatibility version of an encrypted file."""

    def __init__(
        self,
        filename: str,
        *,
        error: str | None = None,
        compat: int = 4,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(ui_text("Unlock Encrypted Database"))
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        intro = QLabel(ui_text("Enter the passphrase for {}:").format(filename))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        if error:
            err_label = QLabel(error)
            err_label.setWordWrap(True)
            err_label.setStyleSheet("color: #d9534f;")
            layout.addWidget(err_label)

        form = QFormLayout()
        pw_row = QHBoxLayout()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle_btn = QPushButton(ui_text("Show"))
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.toggled.connect(self._toggle_visibility)
        pw_row.addWidget(self.password_edit, 1)
        pw_row.addWidget(self.toggle_btn)
        form.addRow(ui_text("Password:"), pw_row)

        self.compat_combo = QComboBox()
        self.compat_combo.addItem(ui_text("SQLCipher 4 (default)"), 4)
        self.compat_combo.addItem("SQLCipher 3", 3)
        self.compat_combo.setCurrentIndex(1 if compat == 3 else 0)
        form.addRow(ui_text("Format:"), self.compat_combo)
        layout.addLayout(form)

        self.remember_check = QCheckBox(ui_text("Remember passphrase (system vault)"))
        self.remember_check.setChecked(False)
        layout.addWidget(self.remember_check)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.password_edit.setFocus()

    def _toggle_visibility(self, checked: bool) -> None:
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self.toggle_btn.setText(ui_text("Hide") if checked else ui_text("Show"))

    @property
    def passphrase(self) -> str:
        return self.password_edit.text()

    @property
    def cipher_compat(self) -> int:
        return int(self.compat_combo.currentData())

    @property
    def remember(self) -> bool:
        return self.remember_check.isChecked()


class SetPasswordDialog(QDialog):
    """Prompt for a new passphrase (with confirmation) when encrypting or rekeying a DB."""

    def __init__(
        self,
        title: str,
        *,
        show_compat: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #d9534f;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        form = QFormLayout()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(ui_text("New password:"), self.password_edit)
        form.addRow(ui_text("Confirm password:"), self.confirm_edit)

        self.compat_combo = QComboBox()
        self.compat_combo.addItem(ui_text("SQLCipher 4 (default)"), 4)
        self.compat_combo.addItem("SQLCipher 3", 3)
        if show_compat:
            form.addRow(ui_text("Format:"), self.compat_combo)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.password_edit.setFocus()

    def _validate_and_accept(self) -> None:
        pw = self.password_edit.text()
        if not pw:
            self.error_label.setText(ui_text("Passphrase cannot be empty."))
            self.error_label.setVisible(True)
            return
        if pw != self.confirm_edit.text():
            self.error_label.setText(ui_text("Passphrases do not match."))
            self.error_label.setVisible(True)
            return
        self.accept()

    @property
    def passphrase(self) -> str:
        return self.password_edit.text()

    @property
    def cipher_compat(self) -> int:
        return int(self.compat_combo.currentData())
